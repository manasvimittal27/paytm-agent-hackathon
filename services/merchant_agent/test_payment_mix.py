"""PAYMENT_MIX_ANALYSE on the merchant side: routing, what goes to Paytm, and the reply.

The Paytm body below is trimmed from services/paytm_agent's real answer for PAYTM_MERCH_8821 (illustrative data).
Every figure in the reply must come from that body; nothing is computed or estimated on this side.
"""
import httpx
import pytest

import router
import triage
import upstream
from conftest import NO_DATASET, ask, use_dataset

TRACE = [{"step": i + 1, "agent": a, "acted": i < 3, "note": "live"} for i, a in enumerate(upstream.AGENTS)]

MIX = {
    "available": True, "mid": "PAYTM_MERCH_8821",
    "disclaimer": "ILLUSTRATIVE: synthetic demo data and pricing, not actual Paytm pricing or policy",
    "window": {"from": "2026-08-21", "to": "2026-11-18", "days": 90},
    "totals": {"payments": 3755, "value_inr": 3127210, "monthly_value_inr": 1042403, "avg_ticket_inr": 833,
               "zero_mdr_share_of_value_pct": 77.3},
    "fees": {"mdr_window_inr": 13528, "mdr_monthly_inr": 4509, "gst_on_mdr_pct": 18.0, "gst_monthly_inr": 812,
             "gst_itc_eligible": True, "monthly_fee_bill_inr": 5321, "effective_mdr_pct": 0.433},
    "recommendations": [
        {"id": "EMI_ON_BIG_TICKETS", "title": "Offer card EMI on bills above ₹5,000", "merchant_impact_inr": 21885,
         "impact_kind": "extra sales per month", "paytm_mdr_change_inr": 438, "assumption": "EMI lifts ₹5k+ sales by 10%"},
    ],
}


@pytest.fixture
def paytm(client, monkeypatch):
    sent: list[dict] = []
    answer = {"body": MIX}

    async def fake(base, path, **kwargs):
        req = httpx.Request("POST", f"{base}{path}")
        if path == "/a2a/dispatch":
            env = kwargs["json"]
            sent.append(env)
            return httpx.Response(200, request=req, json={
                "status": "RESOLVED", "intent": env["intent"], "data": answer["body"], "agent_trace": TRACE,
                "action_required": None, "template_text": "English text", "escalation_ticket": None})
        raise httpx.ConnectError("8001 down", request=req)

    monkeypatch.setattr(upstream, "_post", fake)
    use_dataset(NO_DATASET)
    client.post("/reset")
    yield sent, answer
    client.post("/reset")


@pytest.mark.parametrize("text", [
    "mera fees kitna jaa raha hai?",
    "Kaunsa payment sasta padta hai, UPI ya card?",
    "MDR kyun kata",
    "how can I pay less fees",
    "fees kam kaise karun",
    "मेरी फीस कितनी जा रही है",
])
def test_fee_mix_questions_route_to_payment_mix(text):
    assert router.keyword_intent(text) == "PAYMENT_MIX_ANALYSE"


@pytest.mark.parametrize("text,intent", [
    ("GST kitna laga?", "FEE_GST_LOAN"),
    ("loan ka EDI kitna hai", "FEE_GST_LOAN"),
    ("Kal ₹1,00,000 sale tha, bank mein ₹95,840 aaya — ₹4,160 kahan kata?", "SETTLEMENT_RECONCILE"),
])
def test_other_money_questions_keep_their_intent(text, intent):
    assert router.keyword_intent(text) == intent


def test_payment_mix_is_low_severity():
    assert triage.BASE["PAYMENT_MIX_ANALYSE"][0] == triage.LOW


def test_reply_quotes_paytm_figures_only(client, paytm):
    sent, _ = paytm
    body = ask(client, "mera fees kitna jaa raha hai?").json()
    assert sent[-1]["intent"] == "PAYMENT_MIX_ANALYSE"
    assert "merchant_said" not in sent[-1]  # DPDP data minimisation, as for every intent
    reply = body["reply_text"]
    for figure in ("77.3%", "₹4,509", "₹812", "0.433%", "₹21,885"):
        assert figure in reply
    assert "EMI" in reply


def test_english_reply(client, paytm):
    body = client.post("/merchant/query", json={"text": "how can I pay less fees", "mid": "PAYTM_MERCH_8821",
                                                "consent_granted": True, "lang": "en"}).json()
    assert "₹4,509" in body["reply_text"]


def test_no_numbers_when_paytm_has_no_history(client, paytm):
    _, answer = paytm
    answer["body"] = {"available": False}
    reply = ask(client, "mera fees kitna jaa raha hai?").json()["reply_text"]
    assert "₹" not in reply


def test_offline_mock_claims_nothing():
    out = upstream.mock_paytm({"request_id": "r", "mid": "PAYTM_MERCH_8821", "intent": "PAYMENT_MIX_ANALYSE",
                               "payload": {}, "consent_token": "c"})
    assert out["data"] == {"available": False}
