"""Stage 12: the payment-mix analyser and the portfolio (segmentation) view.

What would embarrass us: instrument shares that do not add up, fees that disagree with
the rate card, a recommendation without a computed rupee impact, a portfolio that changes
between runs, and risk or quadrant logic that misbehaves at its thresholds.
"""
from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

import pytest

from app import payment_mix, portfolio
from app.templates import BANNED_WORDS

MID = "PAYTM_MERCH_8821"
ROOT = Path(__file__).resolve().parents[3]

needs_ledger = pytest.mark.skipif(not payment_mix.available(MID), reason="acquiring ledger not present")
needs_portfolio = pytest.mark.skipif(not portfolio.available(), reason="merchant_portfolio.csv not present")


def body(**over) -> dict:
    base = {"request_id": "r-mix", "session_id": "s", "mid": MID, "intent": "PAYMENT_MIX_ANALYSE",
            "language_code": "hi-IN", "merchant_said": "mera fees kitna jaa raha hai", "payload": {},
            "consent_token": "ct"}
    base.update(over)
    return base


# --- instrument mapping -------------------------------------------------------------------

@pytest.mark.parametrize("method,card,network,amount,key", [
    ("UPI", "", "UPI", 500, "upi_p2m"),
    ("card", "debit", "RUPAY", 900, "rupay_debit"),
    ("card", "debit", "VISA", 900, "other_debit_card"),
    ("card", "credit", "VISA", 900, "credit_card"),
    ("postpaid", "", "PAYTM_POSTPAID", 900, "paytm_postpaid"),
    ("wallet", "", "PPI_ON_UPI", 2000, "wallet_on_upi_upto_2000"),
    ("wallet", "", "PPI_ON_UPI", 2001, "wallet_on_upi_above_2000"),
])
def test_instrument_mapping_follows_the_rate_card(method, card, network, amount, key):
    assert payment_mix.instrument_of(method, card, network, amount) == key


# --- the analysis -------------------------------------------------------------------------

@needs_ledger
def test_instrument_totals_add_up():
    d = payment_mix.analyse(MID)
    assert sum(i["count"] for i in d["instruments"]) == d["totals"]["payments"]
    assert abs(sum(i["value_inr"] for i in d["instruments"]) - d["totals"]["value_inr"]) <= len(d["instruments"])
    assert sum(i["share_of_value_pct"] for i in d["instruments"]) == pytest.approx(100, abs=0.5)
    assert sum(b["count"] for b in d["ticket_buckets"]) == d["totals"]["payments"]


@needs_ledger
def test_mdr_matches_the_rate_card():
    d = payment_mix.analyse(MID)
    rates = payment_mix.rate_card()["rates_percent"]["SMALL"]
    for i in d["instruments"]:
        assert i["mdr_rate_pct"] == rates[i["key"]]
        assert i["mdr_inr"] == pytest.approx(i["value_inr"] * i["mdr_rate_pct"] / 100, abs=1)
    assert next(i for i in d["instruments"] if i["key"] == "upi_p2m")["mdr_inr"] == 0
    f = d["fees"]
    assert f["gst_monthly_inr"] == pytest.approx(f["mdr_monthly_inr"] * 0.18, abs=1)
    assert f["monthly_fee_bill_inr"] == pytest.approx(f["mdr_monthly_inr"] + f["gst_monthly_inr"], abs=1)
    assert f["effective_mdr_pct"] == pytest.approx(100 * f["mdr_window_inr"] / d["totals"]["value_inr"], abs=0.01)


@needs_ledger
def test_window_is_ninety_days_ending_on_the_settlement_date():
    d = payment_mix.analyse(MID)
    assert d["window"] == {"from": "2026-08-21", "to": "2026-11-18", "days": 90}


@needs_ledger
def test_recommendations_have_computed_impacts():
    d = payment_mix.analyse(MID)
    recs = d["recommendations"]
    assert 2 <= len(recs) <= 4
    assert [r["merchant_impact_inr"] for r in recs] == sorted((r["merchant_impact_inr"] for r in recs), reverse=True)
    for r in recs:
        assert isinstance(r["merchant_impact_inr"], int) and r["merchant_impact_inr"] > 0
        assert r["assumption"]
    wallet = next(r for r in recs if r["id"] == "WALLET_ABOVE_2K_TO_UPI")
    wallet_mdr = next(i for i in d["instruments"] if i["key"] == "wallet_on_upi_above_2000")["mdr_monthly_inr"]
    assert wallet["merchant_impact_inr"] == pytest.approx(wallet_mdr, abs=1)
    assert wallet["paytm_mdr_change_inr"] == -wallet["merchant_impact_inr"]


@needs_ledger
def test_paytm_revenue_adds_up():
    rev = payment_mix.analyse(MID, loan=payment_mix.load_loan_book())["paytm_revenue_monthly"]
    assert rev["total_inr"] == rev["mdr_inr"] + rev["soundbox_rent_inr"] + rev["lending_margin_est_inr"]
    assert rev["lending_margin_est_inr"] > 0


def test_unknown_merchant_has_no_analysis():
    assert not payment_mix.available("NOPE")
    with pytest.raises(LookupError):
        payment_mix.analyse("NOPE")


# --- through the mesh ---------------------------------------------------------------------

@needs_ledger
def test_dispatch_runs_the_four_agents_and_changes_nothing(client):
    out = client.post("/a2a/dispatch", json=body()).json()
    assert out["status"] == "RESOLVED"
    assert out["data"]["disclaimer"].startswith("ILLUSTRATIVE")
    trace = {e["agent"]: e for e in out["agent_trace"]}
    assert set(trace) == {"IntelligenceAgent", "RiskPolicyAgent", "ResolutionAgent", "LedgerOpsAgent"}
    assert trace["LedgerOpsAgent"]["acted"] is False
    text = out["template_text"]
    assert "₹" in text and str(out["data"]["fees"]["effective_mdr_pct"]) in text
    assert not any(w in text.lower() for w in BANNED_WORDS)


@needs_ledger
def test_alias_and_view_endpoint(client):
    out = client.post("/a2a/dispatch", json=body(intent="PAYMENT_MIX", request_id="r-alias")).json()
    assert out.get("intent_canonical") == "PAYMENT_MIX_ANALYSE"
    view = client.get(f"/payment-mix/{MID}").json()
    assert view["fees"] == out["data"]["fees"]
    assert client.get("/payment-mix/NOPE").status_code == 404


# --- portfolio: generation ------------------------------------------------------------------

def _generator():
    spec = importlib.util.spec_from_file_location("generate_portfolio", ROOT / "data" / "generate_portfolio.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["generate_portfolio"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_portfolio_generation_is_deterministic():
    gen = _generator()
    a, b = gen.generate(), gen.generate()
    assert a == b
    assert len(a) == 300
    assert gen.generate(seed=7) != a
    for r in a:
        assert sum(r[f"mix_{k}_pct"] for k in gen.MIX_KEYS) == pytest.approx(100, abs=0.2)
    assert {r["segment"] for r in a} == set(gen.SEGMENTS)


@needs_portfolio
def test_committed_csv_matches_the_generator():
    gen = _generator()
    with portfolio.PORTFOLIO_FILE.open(newline="", encoding="utf-8") as fh:
        on_disk = list(csv.DictReader(fh))
    fresh = gen.generate()
    assert len(on_disk) == len(fresh)
    assert [r["mid"] for r in on_disk] == [r["mid"] for r in fresh]
    assert [int(r["monthly_gmv_inr"]) for r in on_disk] == [r["monthly_gmv_inr"] for r in fresh]


# --- portfolio: the logic at its edges ------------------------------------------------------

def test_switch_risk_edges():
    assert portfolio.switch_risk({}) == (0, [])
    everything = {"volume_decline": 99, "share_decline": 99, "failed_rate": 99, "tickets": 99,
                  "soundbox": 99, "chargebacks": 99}
    score, reasons = portfolio.switch_risk(everything)
    assert score == 100 and len(reasons) == 3
    # Growth and gaining share are not risk.
    assert portfolio.switch_risk({"volume_decline": -20, "share_decline": -5})[0] == 0
    # Half of the volume signal = half its weight.
    assert portfolio.switch_risk({"volume_decline": 15})[0] in (12, 13)
    assert sum(w for w, _, _ in portfolio.RISK_WEIGHTS.values()) == 100


@pytest.mark.parametrize("potential,risk,expected", [
    (100, 50, "Defend"), (100, 49, "Grow"), (99, 50, "Deprioritise"), (99, 49, "Maintain"),
])
def test_quadrant_thresholds(potential, risk, expected):
    assert portfolio.quadrant(potential, 100, risk) == expected


def test_blended_rate_uses_the_tier():
    rates = payment_mix.rate_card()["rates_percent"]
    mix = {"upi": 0, "rupay_debit": 0, "credit_card": 100, "postpaid": 0, "wallet_above_2k": 0, "emi": 0}
    assert portfolio.blended_rate_pct(mix, 100_000, rates) == pytest.approx(2.0)
    assert portfolio.blended_rate_pct(mix, 5_000_000, rates) == pytest.approx(1.9)
    all_upi = {**mix, "credit_card": 0, "upi": 100}
    assert portfolio.blended_rate_pct(all_upi, 100_000, rates) == 0


@needs_portfolio
def test_segments_add_up_to_the_summary(client):
    s = client.get("/portfolio/segments").json()
    assert s["disclaimer"].startswith("ILLUSTRATIVE")
    assert sum(g["merchants"] for g in s["segments"]) == s["summary"]["merchants"] == 300
    for k in ("mdr_current_inr", "mdr_potential_inr", "capture_gap_inr"):
        assert sum(g[k] for g in s["segments"]) == pytest.approx(s["summary"][k], abs=len(s["segments"]))
    assert sum(s["quadrants"].values()) == 300
    for g in s["segments"]:
        assert g["capture_gap_inr"] == pytest.approx(g["mdr_potential_inr"] - g["mdr_current_inr"], abs=g["merchants"])
        assert g["playbook"]["capture"] and g["playbook"]["hold_with"]
    impacts = [g["playbook"]["impact_inr"] for g in s["segments"]]
    assert impacts == sorted(impacts, reverse=True)


@needs_portfolio
def test_merchant_filters(client):
    hi = client.get("/portfolio/merchants", params={"risk": "high", "limit": 300}).json()
    assert hi["count"] == client.get("/portfolio/segments").json()["summary"]["high_risk_merchants"]
    assert all(m["switch_risk"] >= portfolio.RISK_HIGH for m in hi["merchants"])
    risks = [m["switch_risk"] for m in hi["merchants"]]
    assert risks == sorted(risks, reverse=True)
    elec = client.get("/portfolio/merchants", params={"segment": "electronics", "tier": 1}).json()
    assert all(m["segment"] == "electronics" and m["city_tier"] == 1 for m in elec["merchants"])
    grow = client.get("/portfolio/merchants", params={"quadrant": "grow", "limit": 300}).json()
    assert all(m["quadrant"] == "Grow" for m in grow["merchants"])
    assert client.get("/portfolio/merchants", params={"risk": "medium"}).status_code == 400
