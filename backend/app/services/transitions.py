"""Allowed business state changes; these domains remain independent.

Instalment status is derived from allocations by services.instalments.sync_agreement.
"""

TRANSITIONS = {
    "invoice": {"draft": {"issued", "void"}, "issued": {"void"}, "void": set()},
    # Phase 5: pending cash/cheque/submission payments can be cancelled (rejected, bounced);
    # a confirmed bank-statement or cash payment recorded in error is cancelled by an audited
    # reversal that keeps its rows. Razorpay payments are only ever refunded.
    "payment": {"pending": {"confirmed", "failed", "cancelled"},
                "confirmed": {"refunded", "cancelled"},
                "failed": set(), "refunded": set(), "cancelled": set()},
    "dispute": {"open": {"reviewing", "awaiting_customer", "resolved", "rejected"},
                "reviewing": {"awaiting_customer", "resolved", "rejected"},
                "awaiting_customer": {"reviewing", "resolved", "rejected"},
                "resolved": set(), "rejected": set()},
    "agreement": {"proposed": {"accepted", "rejected", "cancelled", "countered", "expired"},
                  "accepted": {"cancelled", "replaced", "completed"}, "rejected": set(),
                  "cancelled": set(), "countered": set(), "expired": set(), "replaced": set(),
                  "completed": set()},
    "document_request": {"open": {"submitted"}, "submitted": {"accepted", "rejected"},
                         "accepted": set(), "rejected": {"submitted"}},
}


def require_transition(domain: str, current: str, target: str) -> None:
    if target not in TRANSITIONS[domain][current]:
        raise ValueError(f"Invalid {domain} transition: {current} to {target}")
