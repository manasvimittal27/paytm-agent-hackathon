"""Portfolio view: which merchant segments and payment flows Paytm can capture and hold.

Reads data/paytm/merchant_portfolio.csv (300 synthetic merchants from
data/generate_portfolio.py) and the illustrative MDR rate card. Everything is plain
arithmetic with the assumptions listed in ASSUMPTIONS, which the API returns alongside
the numbers so nobody mistakes an estimate for a fact.

Per merchant:
  mdr_potential   = monthly GMV × blended MDR rate of its instrument mix (all providers)
  mdr_current     = mdr_potential × Paytm's share of the merchant's acceptance
  capture_gap     = mdr_potential − mdr_current
  switch_risk     = 0–100 from six weighted signals (RISK_WEIGHTS), with the top reasons
  credit_eligible = stable GMV, not shrinking, no existing loan, big enough to lend to
  quadrant        = revenue potential (vs portfolio median) × switch risk (≥ RISK_HIGH)
"""
from __future__ import annotations

import csv
import statistics
from functools import lru_cache
from typing import Any

from .dataset import PAYTM_DATA
from .payment_mix import DISCLAIMER, rate_card

PORTFOLIO_FILE = PAYTM_DATA / "merchant_portfolio.csv"

MEDIUM_TIER_GMV = 2_000_000  # rate card: SMALL below ₹20 lakh a month
RISK_HIGH = 50

# Mix column -> rate-card key. Wallet below ₹2k is 0% and already folded into UPI here.
MIX_TO_RATE = {
    "upi": "upi_p2m",
    "rupay_debit": "rupay_debit",
    "credit_card": "credit_card",
    "postpaid": "paytm_postpaid",
    "wallet_above_2k": "wallet_on_upi_above_2000",
    "emi": "emi_card",
}

# signal -> (weight, value at which it counts in full, label). Weights sum to 100.
RISK_WEIGHTS = {
    "volume_decline": (25, 30.0, "Sales volume falling"),
    "share_decline":  (25, 15.0, "Paytm's share of payments falling"),
    "failed_rate":    (15, 5.0, "High failed-payment rate"),
    "tickets":        (15, 6.0, "Many support tickets"),
    "soundbox":       (10, 5.0, "Soundbox faults"),
    "chargebacks":    (10, 4.0, "Frequent chargebacks"),
}

# Which flow to capture and which buddy feature holds it, per segment.
PLAYBOOK = {
    "kirana": ("UPI volume + working-capital credit and Soundbox",
               "Settlement transparency, EDI pause, failed-payment recovery"),
    "electronics": ("Credit card and card EMI on big tickets",
                    "Chargeback shield (PoD), payment-mix advice (EMI), fake-screenshot check"),
    "pharmacy": ("Card acceptance at the counter + Postpaid",
                 "Settlement transparency, GST ITC logging"),
    "restaurant_qsr": ("Wallet and card at peak hours, Soundbox uptime",
                       "Failed-payment recovery, duplicate-payment refunds, Soundbox fault handling"),
    "apparel": ("Credit card, Postpaid and EMI in festive seasons",
                "Payment-mix advice, cash-flow alerts before season stock-up"),
    "d2c_online": ("Online card, EMI and Postpaid checkout",
                   "Chargeback shield with Shiprocket PoD, refund management"),
    "services": ("UPI + cards for higher-value services",
                 "Settlement transparency, GST ITC logging"),
}

ASSUMPTIONS = {
    "grow_win_rate": 0.20,
    "defend_save_rate": 0.30,
    "notes": [
        "Grow: Paytm wins 20% of the capture gap of high-potential, low-risk merchants within a year.",
        "Defend: the buddy saves 30% of the MDR revenue of high-potential, high-risk merchants "
        "that would otherwise drift to another provider.",
        "MDR potential uses the illustrative rate card on the merchant's whole acceptance, all providers.",
        "UPI P2M and RuPay debit are 0% MDR, so UPI-heavy segments earn through credit and devices instead.",
    ],
}


@lru_cache(maxsize=1)
def _raw() -> tuple[dict[str, Any], ...]:
    if not PORTFOLIO_FILE.exists():
        return ()
    with PORTFOLIO_FILE.open(newline="", encoding="utf-8") as fh:
        return tuple(csv.DictReader(fh))


def available() -> bool:
    return bool(_raw())


def blended_rate_pct(mix_pct: dict[str, float], gmv: float, rates: dict[str, dict]) -> float:
    tier = "MEDIUM" if gmv >= MEDIUM_TIER_GMV else "SMALL"
    card = rates[tier]
    return sum(mix_pct[k] / 100 * float(card.get(MIX_TO_RATE[k], 0)) for k in MIX_TO_RATE)


def switch_risk(signals: dict[str, float]) -> tuple[int, list[str]]:
    """0–100 score and the reasons that contributed, biggest first."""
    parts = []
    for key, (weight, full, label) in RISK_WEIGHTS.items():
        x = max(0.0, float(signals.get(key, 0)))
        contrib = weight * min(1.0, x / full)
        if contrib > 0:
            parts.append((contrib, label))
    parts.sort(reverse=True)
    score = int(round(sum(c for c, _ in parts)))
    return score, [label for c, label in parts if c >= 3][:3]


def quadrant(potential: float, median_potential: float, risk: int) -> str:
    high_value = potential >= median_potential
    high_risk = risk >= RISK_HIGH
    if high_value and high_risk:
        return "Defend"
    if high_value:
        return "Grow"
    if high_risk:
        return "Deprioritise"
    return "Maintain"


def _merchant(r: dict[str, Any], rates: dict) -> dict[str, Any]:
    gmv = float(r["monthly_gmv_inr"])
    mix = {k: float(r[f"mix_{k}_pct"]) for k in MIX_TO_RATE}
    rate = blended_rate_pct(mix, gmv, rates)
    potential = gmv * rate / 100
    share = float(r["paytm_share_pct"]) / 100
    current = potential * share
    signals = {
        "volume_decline": -float(r["volume_trend_90d_pct"]),
        "share_decline": -float(r["paytm_share_change_90d_pp"]),
        "failed_rate": float(r["failed_payment_rate_pct"]),
        "tickets": float(r["support_tickets_90d"]),
        "soundbox": float(r["soundbox_faults_90d"]),
        "chargebacks": float(r["chargebacks_90d"]),
    }
    risk, reasons = switch_risk(signals)
    credit = (float(r["gmv_monthly_cv"]) < 0.25 and float(r["volume_trend_90d_pct"]) > -10
              and gmv >= 150_000 and r["has_loan"] == "0")
    return {
        "mid": r["mid"],
        "name": r["name"],
        "segment": r["segment"],
        "city": r["city"],
        "city_tier": int(r["city_tier"]),
        "monthly_gmv_inr": int(gmv),
        "avg_ticket_inr": int(r["avg_ticket_inr"]),
        "mix_pct": mix,
        "blended_mdr_pct": round(rate, 3),
        "paytm_share_pct": float(r["paytm_share_pct"]),
        "mdr_potential_inr": int(round(potential)),
        "mdr_current_inr": int(round(current)),
        "capture_gap_inr": int(round(potential - current)),
        "switch_risk": risk,
        "risk_reasons": reasons,
        "credit_eligible": credit,
        "has_soundbox": r["has_soundbox"] == "1",
        "has_loan": r["has_loan"] == "1",
    }


@lru_cache(maxsize=1)
def _merchants() -> tuple[dict[str, Any], ...]:
    rates = rate_card()["rates_percent"]
    out = [_merchant(r, rates) for r in _raw()]
    if out:
        med = statistics.median(m["mdr_potential_inr"] for m in out)
        for m in out:
            m["quadrant"] = quadrant(m["mdr_potential_inr"], med, m["switch_risk"])
    return tuple(out)


def merchants(segment: str | None = None, tier: int | None = None, risk: str | None = None,
              quadrant_name: str | None = None, sort: str = "switch_risk",
              limit: int = 50) -> dict[str, Any]:
    rows = list(_merchants())
    if segment:
        rows = [m for m in rows if m["segment"] == segment]
    if tier:
        rows = [m for m in rows if m["city_tier"] == tier]
    if risk == "high":
        rows = [m for m in rows if m["switch_risk"] >= RISK_HIGH]
    elif risk == "low":
        rows = [m for m in rows if m["switch_risk"] < RISK_HIGH]
    if quadrant_name:
        rows = [m for m in rows if m["quadrant"].lower() == quadrant_name.lower()]
    key = sort if rows and sort in rows[0] else "switch_risk"
    rows.sort(key=lambda m: m[key], reverse=True)
    return {"disclaimer": DISCLAIMER, "count": len(rows), "merchants": rows[: max(1, limit)]}


def _sum(rows, k):
    return int(sum(m[k] for m in rows))


def segments() -> dict[str, Any]:
    rows = list(_merchants())
    grow, save = ASSUMPTIONS["grow_win_rate"], ASSUMPTIONS["defend_save_rate"]
    segs = []
    for name in sorted({m["segment"] for m in rows}):
        ms = [m for m in rows if m["segment"] == name]
        q = {k: sum(1 for m in ms if m["quadrant"] == k) for k in ("Defend", "Grow", "Maintain", "Deprioritise")}
        grow_gap = sum(m["capture_gap_inr"] for m in ms if m["quadrant"] == "Grow")
        defend_rev = sum(m["mdr_current_inr"] for m in ms if m["quadrant"] == "Defend")
        gmv = _sum(ms, "monthly_gmv_inr")
        mix_value = {k: sum(m["monthly_gmv_inr"] * m["mix_pct"][k] / 100 for m in ms) for k in MIX_TO_RATE}
        capture, hold = PLAYBOOK.get(name, ("", ""))
        segs.append({
            "segment": name,
            "merchants": len(ms),
            "monthly_gmv_inr": gmv,
            "avg_ticket_inr": int(statistics.mean(m["avg_ticket_inr"] for m in ms)),
            "card_emi_postpaid_share_pct": round(
                100 * (mix_value["credit_card"] + mix_value["emi"] + mix_value["postpaid"]) / gmv, 1),
            "blended_mdr_pct": round(100 * _sum(ms, "mdr_potential_inr") / gmv, 3),
            "mdr_current_inr": _sum(ms, "mdr_current_inr"),
            "mdr_potential_inr": _sum(ms, "mdr_potential_inr"),
            "capture_gap_inr": _sum(ms, "capture_gap_inr"),
            "avg_paytm_share_pct": round(statistics.mean(m["paytm_share_pct"] for m in ms), 1),
            "avg_switch_risk": round(statistics.mean(m["switch_risk"] for m in ms), 1),
            "high_risk_merchants": sum(1 for m in ms if m["switch_risk"] >= RISK_HIGH),
            "credit_eligible": sum(1 for m in ms if m["credit_eligible"]),
            "quadrants": q,
            "playbook": {
                "capture": capture,
                "hold_with": hold,
                "grow_upside_inr": int(round(grow_gap * grow)),
                "defend_retained_inr": int(round(defend_rev * save)),
                "impact_inr": int(round(grow_gap * grow + defend_rev * save)),
            },
        })
    segs.sort(key=lambda s: s["playbook"]["impact_inr"], reverse=True)
    quadrants = {k: sum(1 for m in rows if m["quadrant"] == k) for k in ("Defend", "Grow", "Maintain", "Deprioritise")}
    return {
        "disclaimer": DISCLAIMER,
        "assumptions": ASSUMPTIONS,
        "risk_weights": {k: {"weight": w, "full_at": f, "label": l} for k, (w, f, l) in RISK_WEIGHTS.items()},
        "summary": {
            "merchants": len(rows),
            "monthly_gmv_inr": _sum(rows, "monthly_gmv_inr"),
            "mdr_current_inr": _sum(rows, "mdr_current_inr"),
            "mdr_potential_inr": _sum(rows, "mdr_potential_inr"),
            "capture_gap_inr": _sum(rows, "capture_gap_inr"),
            "high_risk_merchants": sum(1 for m in rows if m["switch_risk"] >= RISK_HIGH),
            "credit_eligible": sum(1 for m in rows if m["credit_eligible"]),
            "median_mdr_potential_inr": int(statistics.median(m["mdr_potential_inr"] for m in rows)) if rows else 0,
        },
        "quadrants": quadrants,
        "segments": segs,
    }
