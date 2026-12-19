"""One module per intent, each worked by the four sub-agents in mesh.py.

A module supplies whichever of these it needs, and each returns one line saying what it
did, which becomes that sub-agent's entry in the agent_trace:

    gather(case)   IntelligenceAgent   read the request and the ledger
    assess(case)   RiskPolicyAgent     decide: close it, or hand it to a human
    resolve(case)  ResolutionAgent     compose the remedy and the merchant's sentence
    apply(case)    LedgerOpsAgent      change the merchant's account

A stage a module leaves out is reported as idle rather than skipped quietly, so
"LedgerOpsAgent: no ledger change required" is something the trace can prove.
"""
from __future__ import annotations

from . import (
    advisory,
    cashflow,
    chargeback,
    duplicate,
    escalate,
    fees,
    mandate,
    payment_mix,
    refund,
    settlement,
    utr,
)

MODULES = {
    "MANDATE_TROUBLESHOOT": mandate,
    "SETTLEMENT_RECONCILE": settlement,
    "CHARGEBACK_RESOLVE": chargeback,
    "UTR_VERIFY": utr,
    "DUPLICATE_PAYMENT_RECONCILE": duplicate,
    "WORKING_CAPITAL_ADVISORY": advisory,
    "CASHFLOW_EDI_SWITCH": cashflow,
    "ESCALATE_HUMAN": escalate,
    # contract v1 intents that Person 1 and Person 3 still emit
    "FEE_GST_LOAN": fees,
    "REFUND_MANAGE": refund,
    # payment-mix analyser (read-only advice on fees and instruments)
    "PAYMENT_MIX_ANALYSE": payment_mix,
}
