"""phase 6 financial intelligence and working capital rescue

Additive: new columns are nullable or have server defaults. Legacy financing statuses are
mapped ('simulated' -> 'offers_generated', 'cancelled' -> 'withdrawn'); no amount column is
rewritten.

Revision ID: b6f1c0de6a01
Revises: 4c2d9e7a1b30 (Phase 4)
Create Date: 2026-12-15 10:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'b6f1c0de6a01'
down_revision: str | Sequence[str] | None = '4c2d9e7a1b30'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE_FINANCING = "'draft','offers_generated','offer_selected','simulated_submitted'"
FINANCING_STATUSES = ACTIVE_FINANCING + ",'withdrawn','closed'"


def _tz(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade() -> None:
    # Verified balance snapshots
    op.create_table(
        'cash_balance_snapshots',
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('account_label', sa.String(length=100), nullable=False),
        sa.Column('balance_paise', sa.BigInteger(), nullable=False),
        sa.Column('as_of', sa.DateTime(timezone=True), nullable=False),
        sa.Column('source', sa.String(length=20), nullable=False),
        sa.Column('statement_import_id', sa.Uuid(), nullable=True),
        sa.Column('recorded_by', sa.Uuid(), nullable=True),
        sa.Column('note', sa.String(length=500), nullable=True),
        sa.Column('organization_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('bank','physical_cash')",
                           name='ck_cash_balance_snapshots_kind'),
        sa.CheckConstraint("source IN ('bank_statement','manual_entry','cash_count')",
                           name='ck_cash_balance_snapshots_source'),
        sa.CheckConstraint("(kind = 'bank' AND source IN ('bank_statement','manual_entry')) OR "
                           "(kind = 'physical_cash' AND source IN ('cash_count','manual_entry'))",
                           name='ck_cash_balance_snapshots_kind_source'),
        sa.CheckConstraint("kind = 'bank' OR balance_paise >= 0",
                           name='ck_cash_balance_snapshots_cash_nonnegative'),
        sa.ForeignKeyConstraint(['organization_id', 'statement_import_id'],
                                ['bank_statement_imports.organization_id',
                                 'bank_statement_imports.id'],
                                name='fk_cash_balance_snapshots_org_import'),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id']),
        sa.ForeignKeyConstraint(['recorded_by'], ['users.id'],
                                name='fk_cash_balance_snapshots_recorded_by'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('organization_id', 'kind', 'account_label', 'as_of',
                            name='uq_cash_balance_snapshots_point'))
    op.create_index(op.f('ix_cash_balance_snapshots_organization_id'),
                    'cash_balance_snapshots', ['organization_id'])
    op.create_index('ix_cash_balance_snapshots_latest', 'cash_balance_snapshots',
                    ['organization_id', 'kind', 'account_label', 'as_of'])

    # Financial obligations
    op.add_column('financial_obligations', sa.Column('category', sa.String(length=20),
                                                     server_default='other', nullable=False))
    op.add_column('financial_obligations', sa.Column('invoice_id', sa.Uuid(), nullable=True))
    op.add_column('financial_obligations', sa.Column('reference', sa.String(length=100),
                                                     nullable=True))
    op.add_column('financial_obligations', sa.Column('recurrence', sa.String(length=10),
                                                     server_default='none', nullable=False))
    op.add_column('financial_obligations', sa.Column('recurrence_end_date', sa.Date(),
                                                     nullable=True))
    op.add_column('financial_obligations', sa.Column('is_deferrable', sa.Boolean(),
                                                     server_default='false', nullable=False))
    op.add_column('financial_obligations', sa.Column('max_deferral_days', sa.Integer(),
                                                     server_default='0', nullable=False))
    op.add_column('financial_obligations', sa.Column('notes', sa.String(length=1000),
                                                     nullable=True))
    op.add_column('financial_obligations', _tz('paid_at'))
    op.add_column('financial_obligations', _tz('cancelled_at'))
    op.add_column('financial_obligations', sa.Column('created_by', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_financial_obligations_created_by', 'financial_obligations',
                          'users', ['created_by'], ['id'])
    op.create_foreign_key('fk_financial_obligations_org_invoice', 'financial_obligations',
                          'invoices', ['organization_id', 'invoice_id'],
                          ['organization_id', 'id'])
    op.create_unique_constraint('uq_financial_obligations_org_id', 'financial_obligations',
                                ['organization_id', 'id'])
    op.create_unique_constraint('uq_financial_obligations_org_reference',
                                'financial_obligations', ['organization_id', 'reference'])
    op.create_check_constraint(
        'ck_financial_obligations_category', 'financial_obligations',
        "category IN ('salary','rent','supplier','utility','loan_repayment','tax','other')")
    op.create_check_constraint('ck_financial_obligations_recurrence', 'financial_obligations',
                               "recurrence IN ('none','weekly','monthly')")
    op.create_check_constraint(
        'ck_financial_obligations_deferral', 'financial_obligations',
        "max_deferral_days >= 0 AND max_deferral_days <= 180 AND "
        "(is_deferrable OR max_deferral_days = 0)")
    op.create_check_constraint(
        'ck_financial_obligations_non_deferrable', 'financial_obligations',
        "NOT (is_deferrable AND category IN ('salary','loan_repayment','tax'))")
    op.create_check_constraint('ck_financial_obligations_invoice_one_off',
                               'financial_obligations',
                               "invoice_id IS NULL OR recurrence = 'none'")
    op.create_index('uq_financial_obligations_invoice', 'financial_obligations',
                    ['organization_id', 'invoice_id'], unique=True,
                    postgresql_where=sa.text("invoice_id IS NOT NULL AND status <> 'cancelled'"))
    op.create_index('ix_financial_obligations_status_due', 'financial_obligations',
                    ['organization_id', 'status', 'due_date'])

    # Simulated financing requests
    op.add_column('financing_requests', sa.Column('invoice_outstanding_paise', sa.BigInteger(),
                                                  server_default='0', nullable=False))
    op.add_column('financing_requests', sa.Column('document_check', sa.JSON(), nullable=True))
    op.add_column('financing_requests', sa.Column('eligibility', sa.JSON(), nullable=True))
    op.add_column('financing_requests', sa.Column('selected_offer_id', sa.Uuid(), nullable=True))
    op.add_column('financing_requests', sa.Column('status_reason', sa.String(length=500),
                                                  nullable=True))
    op.add_column('financing_requests', sa.Column('created_by', sa.Uuid(), nullable=True))
    op.add_column('financing_requests', _tz('closed_at'))
    op.create_foreign_key('fk_financing_requests_created_by', 'financing_requests', 'users',
                          ['created_by'], ['id'])
    op.drop_constraint('financing_requests_status_check', 'financing_requests', type_='check')
    op.execute("UPDATE financing_requests SET status = 'offers_generated' "
               "WHERE status = 'simulated'")
    op.execute("UPDATE financing_requests SET status = 'withdrawn', "
               "closed_at = COALESCE(closed_at, updated_at) WHERE status = 'cancelled'")
    op.create_check_constraint('financing_requests_status_check', 'financing_requests',
                               f"status IN ({FINANCING_STATUSES})")
    op.create_check_constraint('ck_financing_requests_outstanding', 'financing_requests',
                               'invoice_outstanding_paise >= 0')
    op.create_index('uq_financing_requests_active_invoice', 'financing_requests',
                    ['organization_id', 'invoice_id'], unique=True,
                    postgresql_where=sa.text(f"status IN ({ACTIVE_FINANCING})"))

    # Simulated financing offers
    offers = 'simulated_financing_offers'
    op.add_column(offers, sa.Column('profile_code', sa.String(length=40),
                                    server_default='legacy', nullable=False))
    op.add_column(offers, sa.Column('profile_label', sa.String(length=100),
                                    server_default='Illustrative profile', nullable=False))
    for name in ('advance_rate_bps', 'annual_rate_bps', 'processing_fee_bps', 'tenor_days',
                 'effective_annual_cost_bps'):
        op.add_column(offers, sa.Column(name, sa.Integer(), server_default='0', nullable=False))
    for name in ('interest_paise', 'processing_fee_paise', 'net_disbursal_paise'):
        op.add_column(offers, sa.Column(name, sa.BigInteger(), server_default='0',
                                        nullable=False))
    op.add_column(offers, sa.Column('status', sa.String(length=20), server_default='generated',
                                    nullable=False))
    op.add_column(offers, sa.Column('assumptions', sa.JSON(), nullable=True))
    op.create_unique_constraint('uq_simulated_financing_offers_org_id', offers,
                                ['organization_id', 'id'])
    op.create_check_constraint('ck_simulated_financing_offers_costs', offers,
                               'interest_paise >= 0 AND processing_fee_paise >= 0 AND '
                               'net_disbursal_paise >= 0 AND tenor_days >= 0')
    op.create_check_constraint('ck_simulated_financing_offers_status', offers,
                               "status IN ('generated','selected','declined','superseded')")


def downgrade() -> None:
    offers = 'simulated_financing_offers'
    op.drop_constraint('ck_simulated_financing_offers_status', offers, type_='check')
    op.drop_constraint('ck_simulated_financing_offers_costs', offers, type_='check')
    op.drop_constraint('uq_simulated_financing_offers_org_id', offers, type_='unique')
    for name in ('assumptions', 'status', 'net_disbursal_paise', 'processing_fee_paise',
                 'interest_paise', 'effective_annual_cost_bps', 'tenor_days',
                 'processing_fee_bps', 'annual_rate_bps', 'advance_rate_bps', 'profile_label',
                 'profile_code'):
        op.drop_column(offers, name)

    op.drop_index('uq_financing_requests_active_invoice', table_name='financing_requests')
    op.drop_constraint('ck_financing_requests_outstanding', 'financing_requests', type_='check')
    op.drop_constraint('financing_requests_status_check', 'financing_requests', type_='check')
    op.execute("UPDATE financing_requests SET status = 'simulated' "
               "WHERE status IN ('offers_generated','offer_selected','simulated_submitted')")
    op.execute("UPDATE financing_requests SET status = 'cancelled' "
               "WHERE status IN ('withdrawn','closed')")
    op.create_check_constraint('financing_requests_status_check', 'financing_requests',
                               "status IN ('draft','simulated','cancelled')")
    op.drop_constraint('fk_financing_requests_created_by', 'financing_requests',
                       type_='foreignkey')
    for name in ('closed_at', 'created_by', 'status_reason', 'selected_offer_id', 'eligibility',
                 'document_check', 'invoice_outstanding_paise'):
        op.drop_column('financing_requests', name)

    op.drop_index('ix_financial_obligations_status_due', table_name='financial_obligations')
    op.drop_index('uq_financial_obligations_invoice', table_name='financial_obligations')
    for name in ('ck_financial_obligations_invoice_one_off',
                 'ck_financial_obligations_non_deferrable', 'ck_financial_obligations_deferral',
                 'ck_financial_obligations_recurrence', 'ck_financial_obligations_category'):
        op.drop_constraint(name, 'financial_obligations', type_='check')
    op.drop_constraint('uq_financial_obligations_org_reference', 'financial_obligations',
                       type_='unique')
    op.drop_constraint('uq_financial_obligations_org_id', 'financial_obligations', type_='unique')
    op.drop_constraint('fk_financial_obligations_org_invoice', 'financial_obligations',
                       type_='foreignkey')
    op.drop_constraint('fk_financial_obligations_created_by', 'financial_obligations',
                       type_='foreignkey')
    for name in ('created_by', 'cancelled_at', 'paid_at', 'notes', 'max_deferral_days',
                 'is_deferrable', 'recurrence_end_date', 'recurrence', 'reference',
                 'invoice_id', 'category'):
        op.drop_column('financial_obligations', name)

    op.drop_index('ix_cash_balance_snapshots_latest', table_name='cash_balance_snapshots')
    op.drop_index(op.f('ix_cash_balance_snapshots_organization_id'),
                  table_name='cash_balance_snapshots')
    op.drop_table('cash_balance_snapshots')
