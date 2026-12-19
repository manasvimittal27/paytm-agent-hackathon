#!/usr/bin/env python3
"""Generate a synthetic portfolio of 300 Paytm merchants for the segmentation view.

    python data/generate_portfolio.py        # writes data/paytm/merchant_portfolio.csv

ILLUSTRATIVE: synthetic data, not real Paytm merchants or numbers. Deterministic: the same
seed always produces the same file, so tests and the strategy write-up stay in step.

Segment profiles (the assumptions that drive everything downstream):

    segment         ticket   card/EMI   notes
    kirana          low      very low   UPI-heavy, high volume, thin margins
    electronics     high     high       credit card + EMI heavy, chargebacks on big tickets
    pharmacy        medium   low-mid    steady, some cards, repeat customers
    restaurant_qsr  low-mid  mid        wallet and card at dinner, many small tickets
    apparel         mid-high mid-high   cards and Postpaid, seasonal
    d2c_online      mid      high       online card/EMI/Postpaid, most chargebacks
    services        mid      low-mid    salons, clinics, repairs; UPI with some cards

All columns are per month unless named otherwise. "monthly_gmv_inr" is the merchant's total
digital acceptance across every provider; "paytm_share_pct" is the part that runs on Paytm.
"""
from __future__ import annotations

import csv
import math
import random
from pathlib import Path

SEED = 2026
N_MERCHANTS = 300
OUT = Path(__file__).resolve().parent / "paytm" / "merchant_portfolio.csv"

MIX_KEYS = ("upi", "rupay_debit", "credit_card", "postpaid", "wallet_above_2k", "emi")

# share of portfolio, median monthly GMV (₹), median ticket (₹), instrument mix weights (by value),
# P(soundbox), P(loan), chargebacks per 90 days (mean), GMV volatility
SEGMENTS: dict[str, dict] = {
    "kirana":         dict(share=0.26, gmv=260_000, ticket=260,  mix=(84, 8, 4, 2, 2, 0),
                           soundbox=0.85, loan=0.30, cb=0.1, vol=0.12),
    "electronics":    dict(share=0.13, gmv=950_000, ticket=4200, mix=(50, 8, 24, 4, 2, 12),
                           soundbox=0.70, loan=0.35, cb=1.6, vol=0.22),
    "pharmacy":       dict(share=0.14, gmv=420_000, ticket=650,  mix=(72, 10, 12, 3, 3, 0),
                           soundbox=0.80, loan=0.25, cb=0.2, vol=0.10),
    "restaurant_qsr": dict(share=0.15, gmv=380_000, ticket=480,  mix=(68, 7, 15, 4, 6, 0),
                           soundbox=0.75, loan=0.30, cb=0.4, vol=0.18),
    "apparel":        dict(share=0.12, gmv=560_000, ticket=1800, mix=(55, 8, 22, 6, 3, 6),
                           soundbox=0.60, loan=0.30, cb=0.9, vol=0.28),
    "d2c_online":     dict(share=0.10, gmv=720_000, ticket=1400, mix=(45, 6, 28, 8, 3, 10),
                           soundbox=0.05, loan=0.25, cb=2.8, vol=0.25),
    "services":       dict(share=0.10, gmv=300_000, ticket=900,  mix=(74, 8, 12, 3, 2, 1),
                           soundbox=0.55, loan=0.20, cb=0.3, vol=0.15),
}

CITIES = {
    1: ["Mumbai", "Delhi", "Bengaluru", "Hyderabad", "Chennai", "Pune", "Gurugram"],
    2: ["Jaipur", "Lucknow", "Indore", "Coimbatore", "Nagpur", "Surat", "Chandigarh"],
    3: ["Agra", "Udaipur", "Mysuru", "Nashik", "Dehradun", "Guntur", "Bhilai"],
    4: ["Sikar", "Hapur", "Bettiah", "Karnal", "Hosur", "Satara", "Rewa"],
}
TIER_WEIGHTS = (0.30, 0.30, 0.25, 0.15)
# Smaller towns: lower GMV, fewer cards.
TIER_GMV = {1: 1.35, 2: 1.0, 3: 0.75, 4: 0.55}
TIER_CARD = {1: 1.25, 2: 1.0, 3: 0.8, 4: 0.6}

SURNAMES = ["Sharma", "Gupta", "Agarwal", "Patel", "Reddy", "Iyer", "Khan", "Singh", "Jain", "Das",
            "Nair", "Verma", "Mehta", "Rao", "Bose", "Yadav", "Kulkarni", "Shah", "Ali", "Menon"]
NOUNS = {
    "kirana": "Kirana Store", "electronics": "Electronics", "pharmacy": "Medicos",
    "restaurant_qsr": "Bhojanalay", "apparel": "Fashions", "d2c_online": "Online Store",
    "services": "Services",
}


def _mix(rng: random.Random, base: tuple, tier: int) -> dict[str, float]:
    w = list(base)
    card_idx = (2, 3, 4, 5)
    for i in card_idx:
        w[i] *= TIER_CARD[tier]
    w = [max(0.0, x * rng.uniform(0.7, 1.3)) for x in w]
    total = sum(w)
    pct = [round(100 * x / total, 1) for x in w]
    pct[0] = round(100 - sum(pct[1:]), 1)  # UPI absorbs rounding so the row sums to 100
    return dict(zip(MIX_KEYS, pct))


def generate(seed: int = SEED, n: int = N_MERCHANTS) -> list[dict]:
    rng = random.Random(seed)
    names = list(SEGMENTS)
    weights = [SEGMENTS[s]["share"] for s in names]
    rows = []
    for i in range(n):
        seg = rng.choices(names, weights)[0]
        p = SEGMENTS[seg]
        tier = rng.choices((1, 2, 3, 4), TIER_WEIGHTS)[0]
        gmv = p["gmv"] * TIER_GMV[tier] * math.exp(rng.gauss(0, 0.45))
        ticket = p["ticket"] * math.exp(rng.gauss(0, 0.3))
        mix = _mix(rng, p["mix"], tier)

        # Health signals. A minority of merchants are drifting: volume falling, Paytm's share
        # dropping, more failures and tickets. They are what the switch-risk score should find.
        drifting = rng.random() < 0.22
        has_soundbox = rng.random() < p["soundbox"]
        trend = rng.gauss(-14 if drifting else 4, 8)
        share = min(100.0, max(15.0, rng.gauss(55 if drifting else 72, 14)))
        share_change = rng.gauss(-9 if drifting else 1, 4)
        failed = max(0.2, rng.gauss(3.2 if drifting else 1.3, 0.8))
        tickets = max(0, int(rng.gauss(4.5 if drifting else 1.2, 1.6)))
        faults = max(0, int(rng.gauss(3 if drifting else 0.5, 1.2))) if has_soundbox else 0
        chargebacks = max(0, int(rng.gauss(p["cb"] * (1.6 if drifting else 1), 1.0)))
        gmv_cv = max(0.04, rng.gauss(p["vol"] * (1.4 if drifting else 1), 0.05))

        rows.append({
            "mid": f"PTM_PF_{i + 1:04d}",
            "name": f"{rng.choice(SURNAMES)} {NOUNS[seg]}",
            "segment": seg,
            "city": rng.choice(CITIES[tier]),
            "city_tier": tier,
            "monthly_gmv_inr": int(round(gmv, -2)),
            "avg_ticket_inr": int(round(ticket)),
            **{f"mix_{k}_pct": v for k, v in mix.items()},
            "paytm_share_pct": round(share, 1),
            "paytm_share_change_90d_pp": round(share_change, 1),
            "volume_trend_90d_pct": round(trend, 1),
            "failed_payment_rate_pct": round(failed, 2),
            "support_tickets_90d": tickets,
            "chargebacks_90d": chargebacks,
            "has_soundbox": int(has_soundbox),
            "soundbox_faults_90d": faults,
            "has_loan": int(rng.random() < p["loan"]),
            "gmv_monthly_cv": round(gmv_cv, 3),
        })
    return rows


def write(rows: list[dict], path: Path = OUT) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    data = generate()
    write(data)
    print(f"Wrote {len(data)} merchants to {OUT}")
