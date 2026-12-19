"""Suraksha Gullak: a safe spending pocket in the Paytm wallet, with an AI scam shield and auto-savings.

The customer-side twin of the merchant buddy. Buddy protects the merchant receiving money; Suraksha protects
the person sending it.

  Safe pocket   daily payments go from a small wallet balance (₹2,000–5,000). The bank account is hidden from
                payees, so a scam can take at most the wallet balance.
  Scam shield   every payment is scored 0–100 before it goes out, from named signals with fixed weights (SIGNALS).
                LOW pays; MEDIUM speaks a warning and asks again; HIGH starts a cooling-off pause the user set,
                and can alert a trusted family member. Nothing here is a model's guess: each point of the score
                is a rule that fired, listed in `signals`, so the user (and a reviewer) can see why.
  Gullak        round-ups of each payment go into a liquid-fund savings pot in the user's own name, paced by
                rules: double right after payday, skipped when the wallet is running low. Unspent balance above a
                buffer can be swept in at month end.

ILLUSTRATIVE: synthetic user, payees and scam lists. Not real Paytm data, pricing or policy. In production the
reported-account list would come from NPCI / I4C feeds and the savings would be a real fund via Paytm Money.
Same rule as the rest of this service: no language model computes a number or makes a decision.
"""
from __future__ import annotations

import math
import re
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

from . import clock

DISCLAIMER = "ILLUSTRATIVE: synthetic user, payees and scam signals; not real Paytm data or policy"

# ----------------------------------------------------------------------------- the scam shield

# signal -> (points, label). A payment's score is the sum of the signals that fire, capped at 100.
SIGNALS: dict[str, tuple[int, str]] = {
    "reported_payee": (45, "Payee is on the reported / mule-account list"),
    "scam_script":    (30, "Message matches a known scam script"),
    "screen_sharing": (25, "Screen sharing is on while paying"),
    "new_payee":      (15, "First payment to this payee"),
    "unusual_amount": (15, "Much bigger than your usual payments"),
    "wallet_drain":   (10, "Would empty most of your wallet"),
    "odd_hour":       (10, "Late-night payment"),
    "urgency":        (5,  "Pressure to pay right now"),
}
MEDIUM_AT = 30
HIGH_AT = 60

# Scam scripts seen in I4C / NCRP advisories, in Hinglish, Hindi and English (lower-cased match).
SCAM_SCRIPTS: dict[str, tuple[str, ...]] = {
    "Digital arrest": ("digital arrest", "cbi", "police", "customs", "narcotics", "arrest warrant", "court case",
                       "money laundering", "सीबीआई", "पुलिस", "गिरफ्तार", "डिजिटल अरेस्ट"),
    "KYC / account block": ("kyc", "account block", "account band", "account suspend", "pan update", "केवाईसी",
                            "खाता बंद"),
    "Fake refund / prize": ("refund", "lottery", "prize", "inaam", "cashback claim", "won", "इनाम", "लॉटरी"),
    "Electricity cut": ("bijli", "electricity", "power cut", "connection cut", "बिजली"),
    "Parcel / courier": ("parcel", "courier", "fedex", "पार्सल"),
    "Job / investment": ("task", "work from home", "double your money", "paisa double", "investment return",
                         "trading tip"),
    "OTP / remote access": ("otp", "anydesk", "teamviewer", "screen share", "ओटीपी"),
}
URGENCY_WORDS = ("abhi", "turant", "urgent", "immediately", "jaldi", "warna", "otherwise", "within 1 hour",
                 "तुरंत", "अभी", "जल्दी")

# Reported / mule accounts (synthetic stand-ins for NPCI and I4C feeds).
REPORTED_VPAS = {
    "cbi.verification@upi": "Reported 214 times: digital-arrest calls",
    "kyc.update.help@upi": "Reported 96 times: fake KYC expiry",
    "refund.desk.paytm@upi": "Reported 58 times: fake refund desk",
    "bijli.bill.urgent@upi": "Reported 41 times: fake electricity disconnection",
    "parcel.customs@upi": "Reported 33 times: fake customs duty",
}

WARNINGS = {
    "MEDIUM": {
        "hi": "रुकिए, यह पेमेंट थोड़ा अलग लग रहा है। {reasons}। अगर आप इस व्यक्ति को जानते हैं तभी आगे बढ़िए।",
        "en": "Wait, this payment looks unusual. {reasons}. Only continue if you know this person.",
    },
    "HIGH": {
        "hi": "रुकिए! यह पेमेंट धोखाधड़ी जैसा लग रहा है। {reasons}। कोई पुलिस या बैंक वाला फ़ोन पर पैसे नहीं माँगता। "
              "मैंने पेमेंट {minutes} मिनट के लिए रोक दिया है।",
        "en": "Stop! This payment looks like a scam. {reasons}. No police officer or bank asks for money on a call. "
              "I have paused it for {minutes} minutes.",
    },
}
REASON_HI = {
    "reported_payee": "इस खाते की कई बार शिकायत हो चुकी है",
    "scam_script": "यह मैसेज ठगी वाले तरीके से मिलता है",
    "screen_sharing": "आपकी स्क्रीन शेयर हो रही है",
    "new_payee": "आप इन्हें पहली बार पैसे भेज रहे हैं",
    "unusual_amount": "रकम आपकी आम पेमेंट से बहुत ज़्यादा है",
    "wallet_drain": "इससे आपका वॉलेट लगभग खाली हो जाएगा",
    "odd_hour": "रात का समय है",
    "urgency": "आप पर जल्दी करने का दबाव है",
}

# ----------------------------------------------------------------------------- the gullak

ROUND_TO = 10                 # round each payment up to the next ₹10
PAYDAY_DAYS = 3               # the first 3 days after payday save at double pace
LOW_BALANCE_INR = 500         # below this, round-ups pause ("cash is tight")
SWEEP_BUFFER_INR = 1000       # month-end sweep keeps this much in the wallet
FUND_RETURN_PCT = 6.5         # illustrative liquid-fund return, for the projection only


@dataclass
class Payment:
    id: str
    at: str
    payee_vpa: str
    payee_name: str
    amount_inr: int
    status: str               # PAID | CANCELLED | COOLING_OFF
    risk_score: int
    risk_level: str
    roundup_inr: int = 0


@dataclass
class Wallet:
    user_id: str = "USER_KAMLA"
    name: str = "Kamla Devi"
    age: int = 63
    city: str = "Lucknow"
    wallet_inr: int = 3000
    wallet_limit_inr: int = 5000
    bank_inr: int = 48000
    bank_hidden: bool = True
    gullak_inr: int = 0
    payday: int = 1           # pension day of month
    cooling_off_min: int = 30
    family: dict = field(default_factory=lambda: {"name": "Rohit (son)", "phone": "98XXXXXX21", "alerts_on": True})
    payees: dict = field(default_factory=lambda: {
        "ramesh.sabzi@upi": "Ramesh Sabzi Wala",
        "gupta.medical@upi": "Gupta Medical Store",
        "rohit.grandson@upi": "Rohit",
        "milk.dairy@upi": "Shyam Dairy",
    })
    usual_amounts: list = field(default_factory=lambda: [120, 180, 240, 90, 350, 60, 410, 150, 220, 300])
    history: list = field(default_factory=list)
    holds: dict = field(default_factory=dict)
    alerts: list = field(default_factory=list)
    stats: dict = field(default_factory=lambda: {"payments": 0, "warnings": 0, "heeded": 0, "cooled_off": 0,
                                                 "protected_inr": 0, "roundups_inr": 0, "swept_inr": 0})

    def as_dict(self) -> dict[str, Any]:
        return {
            "disclaimer": DISCLAIMER,
            "user_id": self.user_id, "name": self.name, "age": self.age, "city": self.city,
            "wallet_inr": self.wallet_inr, "wallet_limit_inr": self.wallet_limit_inr,
            "bank": {"hidden": self.bank_hidden, "balance_inr": None if self.bank_hidden else self.bank_inr},
            "gullak": {"balance_inr": self.gullak_inr, "fund": "Liquid fund in your own name (via Paytm Money)",
                       "return_pct_illustrative": FUND_RETURN_PCT,
                       "projected_1y_inr": int(round(self.gullak_inr * (1 + FUND_RETURN_PCT / 100)))},
            "settings": {"cooling_off_min": self.cooling_off_min, "payday": self.payday, "family": self.family},
            "payees": self.payees,
            "history": [p.__dict__ for p in reversed(self.history)][:20],
            "holds": list(self.holds.values()),
            "alerts": list(reversed(self.alerts))[:10],
            "stats": self.stats,
        }


_STATE = Wallet()


def reset() -> None:
    global _STATE
    _STATE = Wallet()


def state() -> Wallet:
    return _STATE


def _norm_vpa(vpa: str) -> str:
    return (vpa or "").strip().lower()


def _matches(text: str, words) -> list[str]:
    t = (text or "").lower()
    return [w for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", t)]


def score(payee_vpa: str, amount_inr: float, note: str = "", screen_sharing: bool = False,
          hour: Optional[int] = None, w: Optional[Wallet] = None) -> dict[str, Any]:
    """Risk score with every signal that fired. Pure rules over the payment and the user's own history."""
    w = w or _STATE
    vpa = _norm_vpa(payee_vpa)
    amount = float(amount_inr)
    hour = clock.now().hour if hour is None else int(hour)
    fired: list[dict[str, Any]] = []

    def fire(key: str, detail: str) -> None:
        pts, label = SIGNALS[key]
        fired.append({"key": key, "points": pts, "label": label, "detail": detail})

    if vpa in REPORTED_VPAS:
        fire("reported_payee", REPORTED_VPAS[vpa])
    scripts = [name for name, words in SCAM_SCRIPTS.items() if _matches(note, words)]
    if scripts:
        fire("scam_script", ", ".join(scripts))
    if screen_sharing:
        fire("screen_sharing", "A screen-sharing app is active")
    if vpa not in w.payees:
        fire("new_payee", f"{vpa or 'Unknown payee'} is not in your payees")
    usual = sorted(w.usual_amounts)
    median = usual[len(usual) // 2] if usual else 0
    if median and amount > max(3 * median, 1000):
        fire("unusual_amount", f"₹{int(amount):,} vs your usual ₹{median:,}")
    if w.wallet_inr and amount >= 0.8 * w.wallet_inr:
        fire("wallet_drain", f"₹{int(amount):,} of your ₹{w.wallet_inr:,} wallet")
    if hour >= 23 or hour < 5:
        fire("odd_hour", f"{hour:02d}:00")
    urgent = _matches(note, URGENCY_WORDS)
    if urgent:
        fire("urgency", ", ".join(urgent[:3]))

    total = min(100, sum(s["points"] for s in fired))
    level = "HIGH" if total >= HIGH_AT else "MEDIUM" if total >= MEDIUM_AT else "LOW"
    action = {"LOW": "PAY", "MEDIUM": "WARN", "HIGH": "COOL_OFF"}[level]
    top = sorted(fired, key=lambda s: s["points"], reverse=True)[:2]
    warning = None
    if level != "LOW":
        warning = {
            "hi": WARNINGS[level]["hi"].format(reasons=", ".join(REASON_HI[s["key"]] for s in top),
                                               minutes=w.cooling_off_min),
            "en": WARNINGS[level]["en"].format(reasons="; ".join(s["label"] for s in top),
                                               minutes=w.cooling_off_min),
        }
    return {"score": total, "level": level, "action": action, "signals": fired, "warning": warning,
            "thresholds": {"medium": MEDIUM_AT, "high": HIGH_AT}, "payee_known": vpa in w.payees,
            "payee_name": w.payees.get(vpa)}


def roundup_for(amount_inr: int, wallet_after: int, today: Optional[datetime] = None,
                w: Optional[Wallet] = None) -> tuple[int, str]:
    """(round-up to save, pacing reason). Rule-based pacing: double after payday, skip when cash is tight."""
    w = w or _STATE
    base = (math.ceil(amount_inr / ROUND_TO) * ROUND_TO - amount_inr) if amount_inr % ROUND_TO else 0
    if not base:
        return 0, "Exact amount, nothing to round up"
    today = today or clock.now()
    if wallet_after - base < LOW_BALANCE_INR:
        return 0, f"Wallet below ₹{LOW_BALANCE_INR}: saving paused"
    days_since_payday = (today.day - w.payday) % 31
    if days_since_payday < PAYDAY_DAYS and wallet_after - 2 * base >= LOW_BALANCE_INR:
        return 2 * base, "Just after payday: saving at double pace"
    return base, f"Rounded up to the next ₹{ROUND_TO}"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def _record(w: Wallet, vpa: str, name: str, amount: int, status: str, risk: dict, roundup: int = 0) -> Payment:
    p = Payment(id=_new_id("PAY"), at=clock.now().isoformat(timespec="seconds"), payee_vpa=vpa, payee_name=name,
                amount_inr=amount, status=status, risk_score=risk["score"], risk_level=risk["level"],
                roundup_inr=roundup)
    w.history.append(p)
    return p


def _execute(w: Wallet, vpa: str, amount: int, risk: dict) -> dict[str, Any]:
    if amount > w.wallet_inr:
        return {"status": "INSUFFICIENT_WALLET",
                "message": {"hi": f"वॉलेट में सिर्फ़ ₹{w.wallet_inr:,} हैं। आपका बैंक खाता छिपा है, इसलिए पहले वॉलेट में पैसे डालिए।",
                            "en": f"Your wallet has only ₹{w.wallet_inr:,}. Your bank account stays hidden, so top up "
                                  "the wallet first."},
                "risk": risk, "wallet": w.as_dict()}
    w.wallet_inr -= amount
    name = w.payees.get(vpa) or vpa
    roundup, why = roundup_for(amount, w.wallet_inr, w=w)
    if roundup:
        w.wallet_inr -= roundup
        w.gullak_inr += roundup
        w.stats["roundups_inr"] += roundup
    w.payees.setdefault(vpa, vpa.split("@")[0].replace(".", " ").title())
    w.usual_amounts.append(amount)
    w.stats["payments"] += 1
    p = _record(w, vpa, name, amount, "PAID", risk, roundup)
    return {"status": "PAID", "payment": p.__dict__, "roundup": {"inr": roundup, "reason": why},
            "risk": risk, "wallet": w.as_dict()}


def pay(payee_vpa: str, amount_inr: int, note: str = "", screen_sharing: bool = False,
        hour: Optional[int] = None, acknowledged: bool = False) -> dict[str, Any]:
    """Score, then pay / ask again / pause, by the risk level."""
    w = _STATE
    vpa = _norm_vpa(payee_vpa)
    amount = int(amount_inr)
    if amount <= 0:
        raise ValueError("amount must be positive")
    risk = score(vpa, amount, note, screen_sharing, hour, w)

    if risk["level"] == "HIGH":
        w.stats["warnings"] += 1
        w.stats["cooled_off"] += 1
        release = clock.now() + timedelta(minutes=w.cooling_off_min)
        hold = {"hold_id": _new_id("HOLD"), "payee_vpa": vpa, "amount_inr": amount, "note": note,
                "risk_score": risk["score"], "release_at": release.isoformat(timespec="seconds"),
                "status": "COOLING_OFF"}
        w.holds[hold["hold_id"]] = hold
        alert = None
        if w.family.get("alerts_on"):
            alert = {"to": w.family["name"], "phone": w.family["phone"], "at": clock.now().isoformat(timespec="seconds"),
                     "text": f"{w.name} is trying to pay ₹{amount:,} to {vpa}. Our scam shield paused it "
                             f"({risk['score']}/100). Please call her."}
            w.alerts.append(alert)
        return {"status": "COOLING_OFF", "hold": hold, "family_alert": alert, "risk": risk, "wallet": w.as_dict()}

    if risk["level"] == "MEDIUM" and not acknowledged:
        w.stats["warnings"] += 1
        return {"status": "WARNING", "risk": risk, "wallet": w.as_dict()}

    return _execute(w, vpa, amount, risk)


def cancel(payee_vpa: str, amount_inr: int, risk_score: int = 0) -> dict[str, Any]:
    """The user heeded a MEDIUM warning and did not pay."""
    w = _STATE
    w.stats["heeded"] += 1
    w.stats["protected_inr"] += int(amount_inr)
    risk = {"score": risk_score, "level": "MEDIUM"}
    _record(w, _norm_vpa(payee_vpa), _norm_vpa(payee_vpa), int(amount_inr), "CANCELLED", risk)
    return {"status": "CANCELLED", "wallet": w.as_dict()}


def resolve_hold(hold_id: str, action: str, now_override: Optional[datetime] = None) -> dict[str, Any]:
    """Cancel a cooled-off payment, or release it once the pause is over."""
    w = _STATE
    hold = w.holds.get(hold_id)
    if not hold or hold["status"] != "COOLING_OFF":
        raise KeyError(hold_id)
    risk = {"score": hold["risk_score"], "level": "HIGH"}
    if action == "cancel":
        hold["status"] = "CANCELLED"
        w.stats["heeded"] += 1
        w.stats["protected_inr"] += hold["amount_inr"]
        _record(w, hold["payee_vpa"], hold["payee_vpa"], hold["amount_inr"], "CANCELLED", risk)
        return {"status": "CANCELLED", "hold": hold, "wallet": w.as_dict()}
    if action == "release":
        now = now_override or clock.now()
        if now < datetime.fromisoformat(hold["release_at"]):
            mins = math.ceil((datetime.fromisoformat(hold["release_at"]) - now).total_seconds() / 60)
            return {"status": "STILL_COOLING_OFF", "minutes_left": mins, "hold": hold, "wallet": w.as_dict()}
        hold["status"] = "RELEASED"
        out = _execute(w, hold["payee_vpa"], hold["amount_inr"], risk)
        out["hold"] = hold
        return out
    raise ValueError("action must be cancel or release")


def sweep() -> dict[str, Any]:
    """Month end: move unspent wallet balance above the buffer into the gullak."""
    w = _STATE
    amount = max(0, w.wallet_inr - SWEEP_BUFFER_INR)
    w.wallet_inr -= amount
    w.gullak_inr += amount
    w.stats["swept_inr"] += amount
    return {"status": "SWEPT", "swept_inr": amount, "buffer_inr": SWEEP_BUFFER_INR, "wallet": w.as_dict()}


def top_up(amount_inr: int) -> dict[str, Any]:
    """Move money from the hidden bank account into the wallet, up to the limit the user set."""
    w = _STATE
    amount = min(int(amount_inr), w.wallet_limit_inr - w.wallet_inr, w.bank_inr)
    amount = max(0, amount)
    w.bank_inr -= amount
    w.wallet_inr += amount
    return {"status": "TOPPED_UP", "amount_inr": amount, "wallet": w.as_dict()}


def snapshot() -> dict[str, Any]:
    return deepcopy(_STATE.as_dict())
