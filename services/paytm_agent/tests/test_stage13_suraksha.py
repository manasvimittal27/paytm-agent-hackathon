"""Stage 13: Suraksha Gullak, the wallet's scam shield and savings pot.

What must never happen: a reported account paid without a pause, a known shopkeeper blocked, the bank account
exposed or touched by a payment, money vanishing between wallet and gullak, or a score with no reasons behind it.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app import clock, suraksha

SABZI = "ramesh.sabzi@upi"
SCAMMER = "cbi.verification@upi"


@pytest.fixture(autouse=True)
def fresh_wallet():
    suraksha.reset()
    yield
    suraksha.reset()


def pay(client, **body):
    body.setdefault("hour", 11)
    return client.post("/suraksha/pay", json=body).json()


# --- the score -------------------------------------------------------------------------

def test_known_shopkeeper_small_amount_is_low_risk():
    r = suraksha.score(SABZI, 180, hour=10)
    assert r == {**r, "score": 0, "level": "LOW", "action": "PAY", "warning": None}


def test_score_is_the_sum_of_the_signals_that_fired():
    r = suraksha.score("new.shop@upi", 1600, note="pay abhi", hour=11)
    assert {s["key"] for s in r["signals"]} == {"new_payee", "unusual_amount", "urgency"}
    assert r["score"] == sum(s["points"] for s in r["signals"]) == 35
    assert all(s["label"] and s["detail"] for s in r["signals"])


@pytest.mark.parametrize("note,script", [
    ("Main CBI se bol raha hoon, aap digital arrest mein ho", "Digital arrest"),
    ("Aapka KYC expire ho gaya, account band ho jayega", "KYC / account block"),
    ("Bijli connection aaj raat cut ho jayega", "Electricity cut"),
    ("आपका पार्सल कस्टम में रुका है", "Parcel / courier"),
])
def test_scam_scripts_are_recognised_in_hinglish_and_hindi(note, script):
    r = suraksha.score(SABZI, 100, note=note, hour=11)
    sig = next(s for s in r["signals"] if s["key"] == "scam_script")
    assert script in sig["detail"]


def test_words_inside_other_words_do_not_fire():
    # Whole words only: "otp" must not fire inside "hotpot".
    r = suraksha.score(SABZI, 100, note="hotpot aur sabzi", hour=11)
    assert not any(s["key"] == "scam_script" for s in r["signals"])


@pytest.mark.parametrize("points,level", [(29, "LOW"), (30, "MEDIUM"), (59, "MEDIUM"), (60, "HIGH")])
def test_level_thresholds(points, level):
    lvl = "HIGH" if points >= suraksha.HIGH_AT else "MEDIUM" if points >= suraksha.MEDIUM_AT else "LOW"
    assert lvl == level


def test_reported_account_with_a_scam_script_is_high_and_capped_at_100():
    r = suraksha.score(SCAMMER, 2500, note="digital arrest, abhi pay karo", screen_sharing=True, hour=23)
    assert r["level"] == "HIGH" and r["action"] == "COOL_OFF" and r["score"] == 100
    assert "धोखाधड़ी" in r["warning"]["hi"] and "30 minutes" in r["warning"]["en"]


def test_odd_hour_edges():
    assert any(s["key"] == "odd_hour" for s in suraksha.score(SABZI, 100, hour=23)["signals"])
    assert any(s["key"] == "odd_hour" for s in suraksha.score(SABZI, 100, hour=4)["signals"])
    assert not any(s["key"] == "odd_hour" for s in suraksha.score(SABZI, 100, hour=5)["signals"])


# --- paying ----------------------------------------------------------------------------

def test_low_risk_pays_from_the_wallet_and_rounds_up_into_the_gullak(client):
    out = pay(client, payee_vpa=SABZI, amount_inr=184)
    assert out["status"] == "PAID"
    w = out["wallet"]
    assert out["roundup"]["inr"] == 6
    assert w["wallet_inr"] == 3000 - 184 - 6 and w["gullak"]["balance_inr"] == 6
    assert w["bank"] == {"hidden": True, "balance_inr": None}
    assert suraksha.state().bank_inr == 48000  # a payment never touches the bank account


def test_medium_warns_first_then_pays_only_when_acknowledged(client):
    first = pay(client, payee_vpa="new.chemist@upi", amount_inr=1640)
    assert first["status"] == "WARNING" and first["wallet"]["wallet_inr"] == 3000
    second = pay(client, payee_vpa="new.chemist@upi", amount_inr=1640, acknowledged=True)
    assert second["status"] == "PAID" and second["wallet"]["wallet_inr"] < 3000 - 1640 + 1


def test_heeding_a_warning_counts_as_money_protected(client):
    client.post("/suraksha/cancel", json={"payee_vpa": "new.chemist@upi", "amount_inr": 1640, "risk_score": 30})
    w = client.get("/suraksha/wallet").json()
    assert w["stats"]["heeded"] == 1 and w["stats"]["protected_inr"] == 1640 and w["wallet_inr"] == 3000


def test_high_risk_is_paused_not_paid_and_the_family_is_alerted(client):
    out = pay(client, payee_vpa=SCAMMER, amount_inr=2500, note="CBI digital arrest", screen_sharing=True)
    assert out["status"] == "COOLING_OFF"
    assert out["wallet"]["wallet_inr"] == 3000
    assert out["family_alert"]["to"] == "Rohit (son)"
    # Even "acknowledged" cannot skip the pause.
    again = pay(client, payee_vpa=SCAMMER, amount_inr=2500, note="CBI digital arrest", acknowledged=True)
    assert again["status"] == "COOLING_OFF"


def test_cooling_off_cancel_and_release(client):
    hold = pay(client, payee_vpa=SCAMMER, amount_inr=2000, note="digital arrest")["hold"]
    early = client.post(f"/suraksha/holds/{hold['hold_id']}/release").json()
    assert early["status"] == "STILL_COOLING_OFF" and early["minutes_left"] == 30
    clock.freeze(clock.now() + timedelta(minutes=31))
    released = client.post(f"/suraksha/holds/{hold['hold_id']}/release").json()
    assert released["status"] == "PAID" and released["hold"]["status"] == "RELEASED"

    hold2 = pay(client, payee_vpa=SCAMMER, amount_inr=500, note="digital arrest")["hold"]
    cancelled = client.post(f"/suraksha/holds/{hold2['hold_id']}/cancel").json()
    assert cancelled["status"] == "CANCELLED" and cancelled["wallet"]["stats"]["protected_inr"] == 500
    assert client.post(f"/suraksha/holds/{hold2['hold_id']}/cancel").status_code == 404


def test_scam_can_take_at_most_the_wallet(client):
    out = pay(client, payee_vpa=SABZI, amount_inr=9000, acknowledged=True)
    assert out["status"] == "INSUFFICIENT_WALLET"
    assert suraksha.state().bank_inr == 48000 and out["wallet"]["wallet_inr"] == 3000


def test_validation(client):
    assert client.post("/suraksha/pay", json={"payee_vpa": SABZI, "amount_inr": 0}).status_code == 400
    assert client.post("/suraksha/holds/X/explode").status_code == 400


# --- the gullak ------------------------------------------------------------------------

def test_roundup_pacing():
    w = suraksha.Wallet()
    mid_month = datetime(2026, 11, 15, tzinfo=timezone.utc)
    after_payday = datetime(2026, 11, 2, tzinfo=timezone.utc)
    assert suraksha.roundup_for(184, 2000, mid_month, w) == (6, "Rounded up to the next ₹10")
    assert suraksha.roundup_for(184, 2000, after_payday, w)[0] == 12
    assert suraksha.roundup_for(180, 2000, mid_month, w)[0] == 0
    assert suraksha.roundup_for(184, 503, mid_month, w)[0] == 0  # cash is tight: pause


def test_money_is_conserved_across_wallet_and_gullak(client):
    for amt in (184, 97, 255, 63):
        pay(client, payee_vpa=SABZI, amount_inr=amt)
    w = client.get("/suraksha/wallet").json()
    paid = sum(p["amount_inr"] for p in w["history"] if p["status"] == "PAID")
    assert w["wallet_inr"] + w["gullak"]["balance_inr"] + paid == 3000
    assert w["gullak"]["balance_inr"] == w["stats"]["roundups_inr"]


def test_sweep_keeps_the_buffer_and_top_up_respects_the_limit(client):
    s = client.post("/suraksha/sweep").json()
    assert s["swept_inr"] == 2000 and s["wallet"]["wallet_inr"] == 1000 and s["wallet"]["gullak"]["balance_inr"] == 2000
    t = client.post("/suraksha/top-up", json={"amount_inr": 10000}).json()
    assert t["amount_inr"] == 4000 and t["wallet"]["wallet_inr"] == 5000
    assert suraksha.state().bank_inr == 44000


def test_reset(client):
    pay(client, payee_vpa=SABZI, amount_inr=184)
    client.post("/suraksha/reset")
    assert client.get("/suraksha/wallet").json()["wallet_inr"] == 3000
