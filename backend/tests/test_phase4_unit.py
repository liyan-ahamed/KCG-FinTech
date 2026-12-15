"""Pure unit tests: schedule arithmetic, lifecycle transitions and request contracts."""

from datetime import date, timedelta

import pytest

from app.schemas.resolution import ProposalCreate
from app.services.instalments import (
    PlannedInstalment,
    ScheduleError,
    add_months,
    generate_schedule,
    validate_schedule,
)
from app.services.transitions import require_transition

TODAY = date(2026, 12, 15)


def test_generate_schedule_rounds_deterministically():
    plan = generate_schedule(100_001, 3, date(2027, 1, 31), "monthly")
    assert [p.amount_paise for p in plan] == [33_333, 33_333, 33_335]
    assert [p.due_date for p in plan] == [date(2027, 1, 31), date(2027, 2, 28),
                                          date(2027, 3, 31)]
    assert sum(p.amount_paise for p in plan) == 100_001
    assert generate_schedule(100_001, 3, date(2027, 1, 31), "monthly") == plan
    weekly = generate_schedule(10, 3, TODAY, "weekly")
    assert [p.amount_paise for p in weekly] == [3, 3, 4]
    assert weekly[2].due_date == TODAY + timedelta(days=14)


def test_generate_schedule_limits():
    with pytest.raises(ScheduleError):
        generate_schedule(2, 3, TODAY, "monthly")
    with pytest.raises(ScheduleError):
        generate_schedule(1_000, 37, TODAY, "monthly")
    with pytest.raises(ScheduleError):
        generate_schedule(1_000, 2, TODAY, "daily")


def test_add_months_handles_leap_years():
    assert add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)
    assert add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)


def test_validate_schedule():
    good = [PlannedInstalment(TODAY + timedelta(days=1), 60),
            PlannedInstalment(TODAY + timedelta(days=30), 40)]
    assert validate_schedule(good, 100, TODAY) == good
    with pytest.raises(ScheduleError, match="totals"):
        validate_schedule(good, 101, TODAY)
    with pytest.raises(ScheduleError, match="increasing"):
        validate_schedule(list(reversed(good)), 100, TODAY)
    with pytest.raises(ScheduleError, match="past"):
        validate_schedule([PlannedInstalment(TODAY - timedelta(days=1), 100)], 100, TODAY)
    with pytest.raises(ScheduleError, match="horizon"):
        validate_schedule([PlannedInstalment(TODAY + timedelta(days=400), 100)], 100, TODAY)


@pytest.mark.parametrize("domain,current,target", [
    ("dispute", "resolved", "reviewing"), ("dispute", "rejected", "resolved"),
    ("dispute", "awaiting_customer", "open"), ("agreement", "countered", "accepted"),
    ("agreement", "rejected", "accepted"), ("agreement", "accepted", "proposed"),
    ("agreement", "completed", "cancelled"), ("document_request", "accepted", "rejected"),
])
def test_invalid_transitions(domain, current, target):
    with pytest.raises(ValueError):
        require_transition(domain, current, target)


def test_valid_transitions():
    require_transition("dispute", "open", "awaiting_customer")
    require_transition("dispute", "awaiting_customer", "reviewing")
    require_transition("agreement", "proposed", "countered")
    require_transition("agreement", "accepted", "replaced")
    require_transition("document_request", "rejected", "submitted")


def test_proposal_kind_inference_keeps_v1_body():
    assert ProposalCreate(proposed_due_date=TODAY).kind == "extension"
    assert ProposalCreate(instalments=[{"due_date": TODAY, "amount_paise": 1}]).kind == \
        "instalment"
    assert ProposalCreate(kind="commitment").kind == "commitment"
