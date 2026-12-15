"""Allowed business state changes; these domains remain independent."""

TRANSITIONS = {
    "invoice": {"draft": {"issued", "void"}, "issued": {"void"}, "void": set()},
    "payment": {"pending": {"confirmed", "failed"}, "confirmed": {"refunded"},
                "failed": set(), "refunded": set()},
    "dispute": {"open": {"reviewing", "resolved", "rejected"},
                "reviewing": {"resolved", "rejected"}, "resolved": set(), "rejected": set()},
    "agreement": {"proposed": {"accepted", "rejected", "cancelled"},
                  "accepted": {"cancelled"}, "rejected": set(), "cancelled": set()},
}


def require_transition(domain: str, current: str, target: str) -> None:
    if target not in TRANSITIONS[domain][current]:
        raise ValueError(f"Invalid {domain} transition: {current} to {target}")
