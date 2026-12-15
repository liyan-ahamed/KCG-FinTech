"""merge phase 5 and phase 6 heads

No schema change: joins Phase 5 (c5e2a7b91f40) and Phase 6 (b6f1c0de6a01), which both revise
Phase 4 (4c2d9e7a1b30).

Revision ID: d7a3e9c0f2b1
Revises: c5e2a7b91f40, b6f1c0de6a01
Create Date: 2026-12-15 11:00:00.000000

"""
from collections.abc import Sequence

revision: str = 'd7a3e9c0f2b1'
down_revision: str | Sequence[str] | None = ('c5e2a7b91f40', 'b6f1c0de6a01')
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
