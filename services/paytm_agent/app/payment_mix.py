"""Payment-mix analysis: where a merchant's fees come from, and what would change them.

Read from the acquiring ledger (data/paytm/acquiring_ledger.csv) and the rate card
(data/paytm/mdr_rate_card.json). Both are ILLUSTRATIVE synthetic data, and every result
carries that disclaimer.

Pure Python arithmetic, like the rest of this service: no language model touches a number.
The recommendations are rules with their assumptions written next to them, so an employee
(or an interviewer) can see exactly why each rupee figure is what it is.
"""
from __future__ import annotations

import csv
import json
import logging
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from .dataset import PAYTM_DATA
from .templates import rupees

log = logging.getLogger("paytm_agent.payment_mix")

LEDGER_FILE = PAYTM_DATA / "acquiring_ledger.csv"
RATE_CARD_FILE = PAYTM_DATA / "mdr_rate_card.json"

DISCLAIMER = "ILLUSTRATIVE: synthetic demo data and pricing, not actual Paytm pricing or policy"
WINDOW_DAYS = 90
DAYS_PER_MONTH = 30
SOUNDBOX_RENT_INR = 149

# Display order and labels. Keys match the rate card.
INSTRUMENTS: dict[str, str] = {
    "upi_p2m": "UPI",
    "rupay_debit": "RuPay debit card",
    "other_debit_card": "Other debit card",
    "credit_card": "Credit card",
    "paytm_postpaid": "Paytm Postpaid",
    "wallet_on_upi_upto_2000": "Wallet up to ₹2,000",
    "wallet_on_upi_above_2000": "Wallet above ₹2,000",
    "emi_card": "Card EMI",
}

TICKET_BUCKETS = (("<₹500", 0, 500), ("₹500–2k", 500, 2000), ("₹2k–5k", 2000, 5000), ("₹5k+", 5000, None))

# Recommendation assumptions. Stated, not hidden: these are the levers to argue about.
EMI_UPLIFT = 0.10            # EMI at checkout lifts big-ticket (₹5k+) sales by 10%
LOW_TICKET_CARD_SHIFT = 0.50  # half of sub-₹500 credit-card payers will pay by UPI if asked
FAILED_RECOVERABLE = 0.50     # half of failed payments are recovered with a retry link / working Soundbox
WALLET_SHIFT = 1.0            # all wallet payments above ₹2k could be taken on UPI instead


def rate_card() -> dict[str, Any]:
    with RATE_CARD_FILE.open(encoding="utf-8") as fh:
        return json.load(fh)


def instrument_of(method: str, card_type: str, network: str, amount: float) -> str:
    """Map a ledger row to a rate-card key."""
    method = (method or "").strip().lower()
    if method == "upi":
        return "upi_p2m"
    if method == "wallet":
        return "wallet_on_upi_above_2000" if amount > 2000 else "wallet_on_upi_upto_2000"
    if method == "postpaid":
        return "paytm_postpaid"
    if method == "emi":
        return "emi_card"
    if method == "card":
        if (card_type or "").strip().lower() == "debit":
            return "rupay_debit" if (network or "").strip().upper() == "RUPAY" else "other_debit_card"
        return "credit_card"
    return "upi_p2m"


@lru_cache(maxsize=4)
def _ledger_rows(mid: str) -> tuple[dict[str, Any], ...]:
    if not LEDGER_FILE.exists():
        log.info("No acquiring ledger at %s", LEDGER_FILE)
        return ()
    rows = []
    with LEDGER_FILE.open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r.get("mid") != mid:
                continue
            try:
                amount = float(r["amount"])
                ts = datetime.fromisoformat(r["timestamp"][:19])
            except (KeyError, ValueError):
                continue
            rows.append({
                "ts": ts,
                "amount": amount,
                "status": (r.get("status") or "").upper(),
                "instrument": instrument_of(r.get("method"), r.get("card_type"), r.get("network"), amount),
            })
    return tuple(rows)


def available(mid: str) -> bool:
    return bool(_ledger_rows(mid)) and RATE_CARD_FILE.exists()


def _bucket(amount: float) -> str:
    for label, lo, hi in TICKET_BUCKETS:
        if amount >= lo and (hi is None or amount < hi):
            return label
    return TICKET_BUCKETS[-1][0]


def _r(x: float) -> int:
    return int(round(x))


def analyse(mid: str, tier: str = "SMALL", as_of: date | None = None,
            window_days: int = WINDOW_DAYS, loan: dict[str, Any] | None = None) -> dict[str, Any]:
    """The full payment-mix picture for one merchant over the last `window_days`."""
    rows = _ledger_rows(mid)
    if not rows:
        raise LookupError(f"No transactions for {mid}")
    card = rate_card()
    rates = card["rates_percent"][tier]
    gst_pct = float(card.get("gst_on_mdr_percent", 18))

    end = as_of or max(r["ts"] for r in rows).date()
    start = end - timedelta(days=window_days - 1)
    window = [r for r in rows if start <= r["ts"].date() <= end]
    ok = [r for r in window if r["status"] == "SUCCESS"]
    failed = [r for r in window if r["status"] == "FAILED"]
    months = window_days / DAYS_PER_MONTH

    total_value = sum(r["amount"] for r in ok)
    total_count = len(ok)

    by_inst: dict[str, dict[str, float]] = {k: {"count": 0, "value": 0.0} for k in INSTRUMENTS}
    buckets = {label: {"count": 0, "value": 0.0} for label, _, _ in TICKET_BUCKETS}
    for r in ok:
        by_inst[r["instrument"]]["count"] += 1
        by_inst[r["instrument"]]["value"] += r["amount"]
        b = buckets[_bucket(r["amount"])]
        b["count"] += 1
        b["value"] += r["amount"]

    instruments = []
    mdr_window = 0.0
    for key, label in INSTRUMENTS.items():
        s = by_inst[key]
        rate = float(rates.get(key, 0.0))
        mdr = s["value"] * rate / 100
        mdr_window += mdr
        if not s["count"]:
            continue
        instruments.append({
            "key": key,
            "label": label,
            "count": int(s["count"]),
            "value_inr": _r(s["value"]),
            "share_of_count_pct": round(100 * s["count"] / total_count, 1),
            "share_of_value_pct": round(100 * s["value"] / total_value, 1),
            "avg_ticket_inr": _r(s["value"] / s["count"]),
            "mdr_rate_pct": rate,
            "mdr_inr": _r(mdr),
            "mdr_monthly_inr": _r(mdr / months),
        })

    mdr_monthly = mdr_window / months
    gst_monthly = mdr_monthly * gst_pct / 100

    # Paytm's revenue from this merchant per month: MDR, device rent, and (approximately) the
    # lender's interest margin that Paytm services. The loan line is labelled as an estimate.
    lending_monthly = 0
    if loan and loan.get("tenure_edis"):
        interest_total = float(loan.get("total_repayable", 0)) - float(loan.get("net_disbursed", 0))
        lending_monthly = _r(interest_total / float(loan["tenure_edis"]) * DAYS_PER_MONTH)

    def monthly(v: float) -> int:
        return _r(v / months)

    big_value = sum(r["amount"] for r in ok if r["amount"] >= 5000)
    low_cc_value = sum(r["amount"] for r in ok if r["instrument"] == "credit_card" and r["amount"] < 500)
    wallet_hi_value = by_inst["wallet_on_upi_above_2000"]["value"]
    failed_value = sum(r["amount"] for r in failed)

    recs = []
    if big_value:
        extra_sales = monthly(big_value * EMI_UPLIFT)
        recs.append({
            "id": "EMI_ON_BIG_TICKETS",
            "title": "Offer card EMI on bills above ₹5,000",
            "why": f"{rupees(monthly(big_value))} a month of your sales are bills of ₹5,000 or more",
            "merchant_impact_inr": extra_sales,
            "impact_kind": "extra sales per month",
            "paytm_mdr_change_inr": _r(extra_sales * float(rates.get("emi_card", 0)) / 100),
            "assumption": f"EMI lifts ₹5k+ sales by {EMI_UPLIFT:.0%}",
        })
    if failed_value:
        recovered = monthly(failed_value * FAILED_RECOVERABLE)
        recs.append({
            "id": "RECOVER_FAILED_PAYMENTS",
            "title": "Recover failed payments (retry link, fix the Soundbox)",
            "why": f"{len(failed)} payments failed in {window_days} days",
            "merchant_impact_inr": recovered,
            "impact_kind": "sales recovered per month",
            "paytm_mdr_change_inr": 0,
            "assumption": f"{FAILED_RECOVERABLE:.0%} of failed payments are recoverable (they were UPI, 0% MDR)",
        })
    if wallet_hi_value:
        rate = float(rates.get("wallet_on_upi_above_2000", 0))
        saving = monthly(wallet_hi_value * WALLET_SHIFT * rate / 100)
        recs.append({
            "id": "WALLET_ABOVE_2K_TO_UPI",
            "title": "Ask wallet payers above ₹2,000 to pay by UPI",
            "why": f"Wallet payments above ₹2,000 cost {rate}%",
            "merchant_impact_inr": saving,
            "impact_kind": "fees saved per month",
            "paytm_mdr_change_inr": -saving,
            "assumption": "Every such payer switches to bank UPI (0%)",
        })
    if low_cc_value:
        rate = float(rates.get("credit_card", 0))
        saving = monthly(low_cc_value * LOW_TICKET_CARD_SHIFT * rate / 100)
        recs.append({
            "id": "SMALL_CARD_BILLS_TO_UPI",
            "title": "Nudge small credit-card bills (under ₹500) to UPI",
            "why": f"Credit cards cost {rate}% even on small bills",
            "merchant_impact_inr": saving,
            "impact_kind": "fees saved per month",
            "paytm_mdr_change_inr": -saving,
            "assumption": f"{LOW_TICKET_CARD_SHIFT:.0%} of sub-₹500 card payers switch to UPI",
        })
    recs = [r for r in recs if r["merchant_impact_inr"] > 0]
    recs.sort(key=lambda r: r["merchant_impact_inr"], reverse=True)
    recs = recs[:4]

    zero_mdr_value = sum(by_inst[k]["value"] for k in INSTRUMENTS if float(rates.get(k, 0)) == 0)

    return {
        "mid": mid,
        "disclaimer": DISCLAIMER,
        "tier": tier,
        "window": {"from": start.isoformat(), "to": end.isoformat(), "days": window_days},
        "totals": {
            "payments": total_count,
            "value_inr": _r(total_value),
            "monthly_value_inr": monthly(total_value),
            "avg_ticket_inr": _r(total_value / total_count) if total_count else 0,
            "zero_mdr_share_of_value_pct": round(100 * zero_mdr_value / total_value, 1) if total_value else 0,
        },
        "fees": {
            "mdr_window_inr": _r(mdr_window),
            "mdr_monthly_inr": _r(mdr_monthly),
            "gst_on_mdr_pct": gst_pct,
            "gst_monthly_inr": _r(gst_monthly),
            "gst_itc_eligible": True,
            "monthly_fee_bill_inr": _r(mdr_monthly + gst_monthly),
            "effective_mdr_pct": round(100 * mdr_window / total_value, 3) if total_value else 0,
        },
        "instruments": instruments,
        "ticket_buckets": [
            {"bucket": k, "count": int(v["count"]), "value_inr": _r(v["value"]),
             "share_of_value_pct": round(100 * v["value"] / total_value, 1) if total_value else 0}
            for k, v in buckets.items()
        ],
        "failed": {"count": len(failed), "value_inr": _r(failed_value)},
        "paytm_revenue_monthly": {
            "mdr_inr": _r(mdr_monthly),
            "soundbox_rent_inr": SOUNDBOX_RENT_INR,
            "lending_margin_est_inr": lending_monthly,
            "total_inr": _r(mdr_monthly) + SOUNDBOX_RENT_INR + lending_monthly,
        },
        "recommendations": recs,
    }


def load_loan_book() -> dict[str, Any] | None:
    path = PAYTM_DATA / "lending" / "loan_book.json"
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None
