"""Suraksha Gullak endpoints: the wallet's scam shield and savings pot (see suraksha.py)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import suraksha
from .errors import error_response

router = APIRouter(prefix="/suraksha")


class PaymentBody(BaseModel):
    payee_vpa: str = Field(min_length=3)
    amount_inr: int = Field(gt=0)
    note: str = ""
    screen_sharing: bool = False
    hour: Optional[int] = Field(default=None, ge=0, le=23)
    acknowledged: bool = False


class CancelBody(BaseModel):
    payee_vpa: str
    amount_inr: int = Field(gt=0)
    risk_score: int = 0


class AmountBody(BaseModel):
    amount_inr: int = Field(gt=0)


@router.get("/wallet")
def wallet():
    return suraksha.snapshot()


@router.post("/score")
def score(body: PaymentBody):
    """Risk check only: what the shield would do, without paying."""
    return suraksha.score(body.payee_vpa, body.amount_inr, body.note, body.screen_sharing, body.hour)


@router.post("/pay")
def pay(body: PaymentBody):
    return suraksha.pay(body.payee_vpa, body.amount_inr, body.note, body.screen_sharing, body.hour,
                        body.acknowledged)


@router.post("/cancel")
def cancel(body: CancelBody):
    return suraksha.cancel(body.payee_vpa, body.amount_inr, body.risk_score)


@router.post("/holds/{hold_id}/{action}")
def hold(hold_id: str, action: str):
    if action not in ("cancel", "release"):
        return error_response("BAD_PAYLOAD", "action must be cancel or release", status=400)
    try:
        return suraksha.resolve_hold(hold_id, action)
    except KeyError:
        return error_response("NOT_FOUND", f"No active hold {hold_id!r}", status=404)


@router.post("/sweep")
def sweep():
    return suraksha.sweep()


@router.post("/top-up")
def top_up(body: AmountBody):
    return suraksha.top_up(body.amount_inr)


@router.post("/reset")
def reset():
    suraksha.reset()
    return {"ok": True}
