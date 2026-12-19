"""PAYMENT_MIX_ANALYSE: "mera fees kitna jaa raha hai, aur kam kaise ho?"

Where the merchant's money comes in from (UPI, cards, wallet, Postpaid), what each costs
in MDR, the effective rate and monthly fee bill, and two to four rule-based moves with a
rupee impact each.

Read-only. Nothing here changes the account, so LedgerOpsAgent stays idle and says so.
The numbers come from payment_mix.analyse, which is plain arithmetic over the ledger and
the (illustrative) rate card.
"""
from __future__ import annotations

from .. import payment_mix, templates
from ..mesh import Case


def gather(case: Case) -> str:
    """IntelligenceAgent: read 90 days of payments and the rate card."""
    mid = case.req.mid
    if not payment_mix.available(mid):
        case.data = {"available": False, "disclaimer": payment_mix.DISCLAIMER}
        return "No payment history available for this merchant"
    case.data = {"available": True,
                 **payment_mix.analyse(mid, loan=payment_mix.load_loan_book())}
    t, f = case.data["totals"], case.data["fees"]
    return (f"Read {t['payments']} payments over {case.data['window']['days']} days: "
            f"effective MDR {f['effective_mdr_pct']}%, fees {f['mdr_monthly_inr']}/month")


def assess(case: Case) -> str:
    """RiskPolicyAgent: explaining the merchant's own fees is always safe."""
    if not case.data.get("available"):
        return "Nothing to judge without payment history"
    return "Advice on the merchant's own payment mix: safe to share, no money moves"


def resolve(case: Case) -> str:
    """ResolutionAgent: the fee picture and the best moves, in one sentence set."""
    data = case.data
    case.template_text = templates.render("PAYMENT_MIX_ANALYSE", data, "RESOLVED")
    case.action_taken = "None, explained only"
    if not data.get("available"):
        case.found = "No payment history to analyse"
        return "Said there is no history to analyse"
    f = data["fees"]
    case.found = (f"Effective MDR {f['effective_mdr_pct']}%, fee bill {f['monthly_fee_bill_inr']}/month, "
                  f"{len(data['recommendations'])} recommendations")
    top = data["recommendations"][0]["id"] if data["recommendations"] else "none"
    case.suggested_next_step = f"Top recommendation: {top}"
    return f"Explained the fee mix and {len(data['recommendations'])} ways to change it"
