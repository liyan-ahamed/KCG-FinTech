"""Deterministic integer-paise arithmetic. No floats touch money."""

BPS = 10_000


def share_floor(amount_paise: int, rate_bps: int) -> int:
    """amount * rate, rounded down: used for amounts we expect to receive (conservative)."""
    return amount_paise * rate_bps // BPS


def share_half_up(amount_paise: int, rate_bps: int) -> int:
    """amount * rate, rounded half up: used for costs and fees."""
    return (amount_paise * rate_bps + BPS // 2) // BPS


def interest_half_up(principal_paise: int, annual_rate_bps: int, days: int) -> int:
    """Simple interest on an actual/365 basis, rounded half up to the paise."""
    denominator = BPS * 365
    return (principal_paise * annual_rate_bps * days + denominator // 2) // denominator


def rupees(paise: int) -> str:
    """Display helper for CSV exports: exact two-decimal rupee string."""
    sign = "-" if paise < 0 else ""
    whole, fraction = divmod(abs(paise), 100)
    return f"{sign}{whole}.{fraction:02d}"
