"""Allowed business state changes; these domains remain independent.

Instalment status is derived from allocations by services.instalments.sync_agreement.
"""

TRANSITIONS = {
    "invoice": {"draft": {"issued", "void"}, "issued": {"void"}, "void": set()},
    "payment": {"pending": {"confirmed", "failed"}, "confirmed": {"refunded"},
                "failed": set(), "refunded": set()},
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
