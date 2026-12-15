"""phase 4 payment resolution centre and smart negotiation

Additive only: new columns are nullable or have server defaults, existing rows are
backfilled, and no financial balance or amount column is rewritten.

Revision ID: 4c2d9e7a1b30
Revises: 2fbf5918aa8c
Create Date: 2026-12-15 08:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '4c2d9e7a1b30'
down_revision: str | Sequence[str] | None = '2fbf5918aa8c'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATEGORIES = ("'invoice_upcoming','invoice_overdue','instalment_upcoming','instalment_missed',"
              "'commitment_missed','offer_expiring','dispute_update','negotiation_update'")


def _timestamps() -> list[sa.Column]:
    return [sa.Column('organization_id', sa.Uuid(), nullable=False),
            sa.Column('id', sa.Uuid(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False)]


def _tz(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade() -> None:
    # Notifications
    op.create_table(
        'notification_preferences',
        sa.Column('user_id', sa.Uuid(), nullable=True),
        sa.Column('customer_id', sa.Uuid(), nullable=True),
        sa.Column('category', sa.String(length=30), nullable=False),
        sa.Column('in_app', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('email', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(f"category IN ({CATEGORIES})",
                           name='ck_notification_preferences_category'),
        sa.CheckConstraint('(user_id IS NULL) <> (customer_id IS NULL)',
                           name='ck_notification_preferences_owner'),
        sa.ForeignKeyConstraint(['organization_id', 'customer_id'],
                                ['customers.organization_id', 'customers.id'],
                                name='fk_notification_preferences_org_customer'),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_notification_preferences_organization_id'),
                    'notification_preferences', ['organization_id'])
    op.create_index('uq_notification_preferences_customer', 'notification_preferences',
                    ['organization_id', 'customer_id', 'category'], unique=True,
                    postgresql_where=sa.text('customer_id IS NOT NULL'))
    op.create_index('uq_notification_preferences_user', 'notification_preferences',
                    ['organization_id', 'user_id', 'category'], unique=True,
                    postgresql_where=sa.text('user_id IS NOT NULL'))
    op.create_table(
        'notifications',
        sa.Column('recipient_type', sa.String(length=20), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=True),
        sa.Column('customer_id', sa.Uuid(), nullable=True),
        sa.Column('category', sa.String(length=30), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('entity_type', sa.String(length=50), nullable=True),
        sa.Column('entity_id', sa.Uuid(), nullable=True),
        sa.Column('dedupe_key', sa.String(length=200), nullable=False),
        _tz('read_at'),
        sa.Column('email_status', sa.String(length=20), server_default='not_requested',
                  nullable=False),
        sa.Column('email_attempts', sa.Integer(), server_default='0', nullable=False),
        *_timestamps(),
        sa.CheckConstraint("(recipient_type = 'user' AND user_id IS NOT NULL) OR "
                           "(recipient_type = 'customer' AND customer_id IS NOT NULL) OR "
                           "recipient_type = 'organization'", name='ck_notifications_recipient'),
        sa.CheckConstraint(f"category IN ({CATEGORIES})", name='ck_notifications_category'),
        sa.CheckConstraint("email_status IN ('not_requested','pending','sent','skipped','failed')",
                           name='ck_notifications_email_status'),
        sa.CheckConstraint("recipient_type IN ('user','customer','organization')",
                           name='ck_notifications_recipient_type'),
        sa.ForeignKeyConstraint(['organization_id', 'customer_id'],
                                ['customers.organization_id', 'customers.id'],
                                name='fk_notifications_org_customer'),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('organization_id', 'dedupe_key', name='uq_notifications_org_dedupe'))
    op.create_index(op.f('ix_notifications_organization_id'), 'notifications',
                    ['organization_id'])
    op.create_index('ix_notifications_recipient', 'notifications',
                    ['organization_id', 'recipient_type', 'user_id', 'customer_id', 'created_at'])

    # Financial documents
    op.add_column('financial_documents', sa.Column('source', sa.String(length=20),
                                                   server_default='staff', nullable=False))
    op.add_column('financial_documents', sa.Column('size_bytes', sa.BigInteger(), nullable=True))
    op.create_check_constraint('ck_financial_documents_source', 'financial_documents',
                               "source IN ('staff','customer')")

    # Disputes
    op.add_column('disputes', sa.Column('category', sa.String(length=30),
                                        server_default='general', nullable=False))
    op.add_column('disputes', sa.Column('priority', sa.String(length=10),
                                        server_default='medium', nullable=False))
    op.add_column('disputes', sa.Column('raised_by_type', sa.String(length=20),
                                        server_default='customer', nullable=False))
    op.add_column('disputes', sa.Column('disputed_amount_paise', sa.BigInteger(), nullable=True))
    op.add_column('disputes', sa.Column('expected_payment_date', sa.Date(), nullable=True))
    op.add_column('disputes', sa.Column('assigned_to', sa.Uuid(), nullable=True))
    op.add_column('disputes', _tz('assigned_at'))
    op.add_column('disputes', sa.Column('resolution_reason', sa.Text(), nullable=True))
    op.add_column('disputes', sa.Column('resolved_by', sa.Uuid(), nullable=True))
    op.add_column('disputes', _tz('resolved_at'))
    op.add_column('disputes', _tz('last_activity_at'))
    op.execute("UPDATE disputes SET last_activity_at = updated_at WHERE last_activity_at IS NULL")
    op.create_index('ix_disputes_org_status', 'disputes', ['organization_id', 'status'])
    op.create_foreign_key('fk_disputes_assigned_to', 'disputes', 'users', ['assigned_to'], ['id'])
    op.create_foreign_key('fk_disputes_resolved_by', 'disputes', 'users', ['resolved_by'], ['id'])
    op.drop_constraint('disputes_status_check', 'disputes', type_='check')
    op.create_check_constraint(
        'disputes_status_check', 'disputes',
        "status IN ('open','reviewing','awaiting_customer','resolved','rejected')")
    op.create_check_constraint(
        'ck_disputes_category', 'disputes',
        "category IN ('general','incorrect_amount','incomplete_delivery','quality_issue',"
        "'missing_documents','approval_delay','expected_payment_date')")
    op.create_check_constraint('ck_disputes_priority', 'disputes',
                               "priority IN ('low','medium','high','urgent')")
    op.create_check_constraint('ck_disputes_raised_by_type', 'disputes',
                               "raised_by_type IN ('customer','staff')")
    op.create_check_constraint('ck_disputes_disputed_amount', 'disputes',
                               "disputed_amount_paise IS NULL OR disputed_amount_paise > 0")

    # Dispute messages
    op.add_column('dispute_messages', sa.Column('author_user_id', sa.Uuid(), nullable=True))
    op.add_column('dispute_messages', sa.Column('document_id', sa.Uuid(), nullable=True))
    op.create_index('ix_dispute_messages_dispute', 'dispute_messages', ['dispute_id', 'created_at'])
    op.create_foreign_key('fk_dispute_messages_author', 'dispute_messages', 'users',
                          ['author_user_id'], ['id'])
    op.create_foreign_key('fk_dispute_messages_org_document', 'dispute_messages',
                          'financial_documents', ['organization_id', 'document_id'],
                          ['organization_id', 'id'])
    op.create_check_constraint('ck_dispute_messages_sender_type', 'dispute_messages',
                               "sender_type IN ('customer','staff','system')")

    # Document requests
    op.add_column('document_requests', sa.Column('direction', sa.String(length=20),
                                                 server_default='to_customer', nullable=False))
    op.add_column('document_requests', sa.Column('requested_by', sa.Uuid(), nullable=True))
    op.add_column('document_requests', sa.Column('due_date', sa.Date(), nullable=True))
    op.add_column('document_requests', _tz('fulfilled_at'))
    op.add_column('document_requests', sa.Column('reviewed_by', sa.Uuid(), nullable=True))
    op.add_column('document_requests', _tz('reviewed_at'))
    op.add_column('document_requests', sa.Column('review_note', sa.String(length=500),
                                                 nullable=True))
    op.create_foreign_key('fk_document_requests_requested_by', 'document_requests', 'users',
                          ['requested_by'], ['id'])
    op.create_foreign_key('fk_document_requests_reviewed_by', 'document_requests', 'users',
                          ['reviewed_by'], ['id'])
    op.create_check_constraint('ck_document_requests_direction', 'document_requests',
                               "direction IN ('to_customer','to_business')")

    # Payment agreements (each row is one proposal in a negotiation chain)
    op.add_column('payment_agreements', sa.Column('kind', sa.String(length=20),
                                                  server_default='extension', nullable=False))
    op.add_column('payment_agreements', sa.Column('proposed_by_type', sa.String(length=20),
                                                  server_default='customer', nullable=False))
    op.add_column('payment_agreements', sa.Column('proposed_by_user_id', sa.Uuid(), nullable=True))
    op.add_column('payment_agreements', sa.Column('previous_agreement_id', sa.Uuid(),
                                                  nullable=True))
    op.add_column('payment_agreements', sa.Column('replaces_agreement_id', sa.Uuid(),
                                                  nullable=True))
    for column in ('payable_paise', 'amount_paise', 'discount_paise'):
        op.add_column('payment_agreements', sa.Column(column, sa.BigInteger(), nullable=True))
    op.add_column('payment_agreements', sa.Column('discount_deadline', sa.Date(), nullable=True))
    op.add_column('payment_agreements', _tz('expires_at'))
    op.add_column('payment_agreements', sa.Column('proposed_schedule', sa.JSON(), nullable=True))
    op.add_column('payment_agreements', sa.Column('eligibility', sa.JSON(), nullable=True))
    op.add_column('payment_agreements', sa.Column('note', sa.Text(), nullable=True))
    op.add_column('payment_agreements', sa.Column('customer_decision', sa.String(length=20),
                                                  server_default='pending', nullable=False))
    op.add_column('payment_agreements', sa.Column('business_decision', sa.String(length=20),
                                                  server_default='pending', nullable=False))
    op.add_column('payment_agreements', _tz('customer_decided_at'))
    op.add_column('payment_agreements', _tz('business_decided_at'))
    op.add_column('payment_agreements', sa.Column('decision_reason', sa.Text(), nullable=True))
    op.add_column('payment_agreements', _tz('accepted_at'))
    op.add_column('payment_agreements', _tz('cancelled_at'))
    op.add_column('payment_agreements', sa.Column('cancelled_by', sa.Uuid(), nullable=True))
    op.add_column('payment_agreements', sa.Column('cancel_reason', sa.Text(), nullable=True))
    op.add_column('payment_agreements', _tz('completed_at'))
    # Legacy accepted rows were accepted by both parties under the Phase 1 workflow.
    op.execute("UPDATE payment_agreements SET customer_decision = 'accepted', "
               "business_decision = 'accepted', accepted_at = updated_at "
               "WHERE status = 'accepted'")
    op.execute("UPDATE payment_agreements SET customer_decision = 'accepted' "
               "WHERE status <> 'accepted'")
    op.create_foreign_key('fk_payment_agreements_proposed_by', 'payment_agreements', 'users',
                          ['proposed_by_user_id'], ['id'])
    op.create_foreign_key('fk_payment_agreements_cancelled_by', 'payment_agreements', 'users',
                          ['cancelled_by'], ['id'])
    op.create_foreign_key('fk_payment_agreements_org_previous', 'payment_agreements',
                          'payment_agreements', ['organization_id', 'previous_agreement_id'],
                          ['organization_id', 'id'])
    op.create_foreign_key('fk_payment_agreements_org_replaces', 'payment_agreements',
                          'payment_agreements', ['organization_id', 'replaces_agreement_id'],
                          ['organization_id', 'id'])
    op.drop_constraint('payment_agreements_status_check', 'payment_agreements', type_='check')
    op.create_check_constraint(
        'payment_agreements_status_check', 'payment_agreements',
        "status IN ('proposed','accepted','rejected','cancelled','countered','expired',"
        "'replaced','completed')")
    op.create_check_constraint(
        'ck_payment_agreements_kind', 'payment_agreements',
        "kind IN ('extension','instalment','commitment','early_discount')")
    op.create_check_constraint('ck_payment_agreements_proposed_by_type', 'payment_agreements',
                               "proposed_by_type IN ('customer','business')")
    op.create_check_constraint('ck_payment_agreements_customer_decision', 'payment_agreements',
                               "customer_decision IN ('pending','accepted','rejected')")
    op.create_check_constraint('ck_payment_agreements_business_decision', 'payment_agreements',
                               "business_decision IN ('pending','accepted','rejected')")
    op.create_check_constraint(
        'ck_payment_agreements_amounts', 'payment_agreements',
        "(payable_paise IS NULL OR payable_paise > 0) AND "
        "(amount_paise IS NULL OR amount_paise > 0) AND "
        "(discount_paise IS NULL OR discount_paise > 0)")
    op.create_index('uq_payment_agreements_open_invoice', 'payment_agreements',
                    ['organization_id', 'invoice_id'], unique=True,
                    postgresql_where=sa.text("status = 'proposed'"))
    op.create_index('uq_payment_agreements_active_invoice', 'payment_agreements',
                    ['organization_id', 'invoice_id'], unique=True,
                    postgresql_where=sa.text("status = 'accepted'"))

    # Financial adjustments
    op.add_column('financial_adjustments', sa.Column('agreement_id', sa.Uuid(), nullable=True))
    op.create_unique_constraint('financial_adjustments_agreement_id_key',
                                'financial_adjustments', ['agreement_id'])
    op.create_foreign_key('fk_financial_adjustments_org_agreement', 'financial_adjustments',
                          'payment_agreements', ['organization_id', 'agreement_id'],
                          ['organization_id', 'id'])

    # Instalment schedules: backfill invoice link and sequence before tightening.
    op.add_column('instalment_schedules', sa.Column('invoice_id', sa.Uuid(), nullable=True))
    op.add_column('instalment_schedules', sa.Column('sequence', sa.Integer(), nullable=True))
    op.add_column('instalment_schedules', sa.Column('paid_paise', sa.BigInteger(),
                                                    server_default='0', nullable=False))
    op.add_column('instalment_schedules', sa.Column('status', sa.String(length=20),
                                                    server_default='pending', nullable=False))
    op.add_column('instalment_schedules', _tz('paid_at'))
    op.add_column('instalment_schedules', _tz('missed_at'))
    op.execute("UPDATE instalment_schedules s SET invoice_id = a.invoice_id "
               "FROM payment_agreements a WHERE a.id = s.agreement_id")
    op.execute("UPDATE instalment_schedules s SET sequence = r.n FROM ("
               "SELECT id, row_number() OVER (PARTITION BY agreement_id ORDER BY due_date, id) n "
               "FROM instalment_schedules) r WHERE r.id = s.id")
    op.alter_column('instalment_schedules', 'invoice_id', nullable=False)
    op.alter_column('instalment_schedules', 'sequence', nullable=False)
    op.create_unique_constraint('uq_instalment_schedules_org_id', 'instalment_schedules',
                                ['organization_id', 'id'])
    op.create_unique_constraint('uq_instalment_schedules_agreement_sequence',
                                'instalment_schedules', ['agreement_id', 'sequence'])
    op.create_foreign_key('fk_instalment_schedules_org_invoice', 'instalment_schedules',
                          'invoices', ['organization_id', 'invoice_id'],
                          ['organization_id', 'id'])
    op.create_check_constraint('ck_instalment_schedules_paid', 'instalment_schedules',
                               "paid_paise >= 0 AND paid_paise <= amount_paise")
    op.create_check_constraint(
        'ck_instalment_schedules_status', 'instalment_schedules',
        "status IN ('pending','partially_paid','paid','missed','cancelled')")
    op.create_index('ix_instalment_schedules_status_due', 'instalment_schedules',
                    ['organization_id', 'status', 'due_date'])

    # Portal tokens
    op.add_column('portal_tokens', sa.Column('invoice_id', sa.Uuid(), nullable=True))
    op.add_column('portal_tokens', _tz('last_used_at'))
    op.create_foreign_key('fk_portal_tokens_org_invoice', 'portal_tokens', 'invoices',
                          ['organization_id', 'invoice_id'], ['organization_id', 'id'])

    # Payment links
    op.add_column('razorpay_payment_links', sa.Column('purpose', sa.String(length=20),
                                                      server_default='invoice', nullable=False))
    op.add_column('razorpay_payment_links', sa.Column('instalment_id', sa.Uuid(), nullable=True))
    op.add_column('razorpay_payment_links', sa.Column('amount_paise', sa.BigInteger(),
                                                      nullable=True))
    op.add_column('razorpay_payment_links', _tz('expires_at'))
    op.add_column('razorpay_payment_links', _tz('cancelled_at'))
    op.create_foreign_key('fk_payment_links_org_instalment', 'razorpay_payment_links',
                          'instalment_schedules', ['organization_id', 'instalment_id'],
                          ['organization_id', 'id'])
    op.create_check_constraint('ck_payment_links_purpose', 'razorpay_payment_links',
                               "purpose IN ('invoice','instalment')")
    op.create_check_constraint('ck_payment_links_amount', 'razorpay_payment_links',
                               "amount_paise IS NULL OR amount_paise > 0")
    # Fails loudly if pre-existing data already holds duplicate collectable links.
    op.create_index('uq_payment_links_active_invoice', 'razorpay_payment_links',
                    ['organization_id', 'invoice_id'], unique=True,
                    postgresql_where=sa.text("status IN ('created','partially_paid')"))


def downgrade() -> None:
    """Drops Phase 4 columns and tables. Phase 4 workflow data is lost on downgrade; rows using
    Phase 4-only statuses must be resolved first or the restored checks will fail."""
    op.drop_index('uq_payment_links_active_invoice', table_name='razorpay_payment_links')
    op.drop_constraint('ck_payment_links_amount', 'razorpay_payment_links', type_='check')
    op.drop_constraint('ck_payment_links_purpose', 'razorpay_payment_links', type_='check')
    op.drop_constraint('fk_payment_links_org_instalment', 'razorpay_payment_links',
                       type_='foreignkey')
    for column in ('cancelled_at', 'expires_at', 'amount_paise', 'instalment_id', 'purpose'):
        op.drop_column('razorpay_payment_links', column)

    op.drop_constraint('fk_portal_tokens_org_invoice', 'portal_tokens', type_='foreignkey')
    op.drop_column('portal_tokens', 'last_used_at')
    op.drop_column('portal_tokens', 'invoice_id')

    op.drop_index('ix_instalment_schedules_status_due', table_name='instalment_schedules')
    op.drop_constraint('ck_instalment_schedules_status', 'instalment_schedules', type_='check')
    op.drop_constraint('ck_instalment_schedules_paid', 'instalment_schedules', type_='check')
    op.drop_constraint('fk_instalment_schedules_org_invoice', 'instalment_schedules',
                       type_='foreignkey')
    op.drop_constraint('uq_instalment_schedules_agreement_sequence', 'instalment_schedules',
                       type_='unique')
    op.drop_constraint('uq_instalment_schedules_org_id', 'instalment_schedules', type_='unique')
    for column in ('missed_at', 'paid_at', 'status', 'paid_paise', 'sequence', 'invoice_id'):
        op.drop_column('instalment_schedules', column)

    op.drop_constraint('fk_financial_adjustments_org_agreement', 'financial_adjustments',
                       type_='foreignkey')
    op.drop_constraint('financial_adjustments_agreement_id_key', 'financial_adjustments',
                       type_='unique')
    op.drop_column('financial_adjustments', 'agreement_id')

    op.drop_index('uq_payment_agreements_active_invoice', table_name='payment_agreements')
    op.drop_index('uq_payment_agreements_open_invoice', table_name='payment_agreements')
    for name in ('ck_payment_agreements_amounts', 'ck_payment_agreements_business_decision',
                 'ck_payment_agreements_customer_decision',
                 'ck_payment_agreements_proposed_by_type', 'ck_payment_agreements_kind',
                 'payment_agreements_status_check'):
        op.drop_constraint(name, 'payment_agreements', type_='check')
    op.create_check_constraint('payment_agreements_status_check', 'payment_agreements',
                               "status IN ('proposed','accepted','rejected','cancelled')")
    for name in ('fk_payment_agreements_org_replaces', 'fk_payment_agreements_org_previous',
                 'fk_payment_agreements_cancelled_by', 'fk_payment_agreements_proposed_by'):
        op.drop_constraint(name, 'payment_agreements', type_='foreignkey')
    for column in ('completed_at', 'cancel_reason', 'cancelled_by', 'cancelled_at', 'accepted_at',
                   'decision_reason', 'business_decided_at', 'customer_decided_at',
                   'business_decision', 'customer_decision', 'note', 'eligibility',
                   'proposed_schedule', 'expires_at', 'discount_deadline', 'discount_paise',
                   'amount_paise', 'payable_paise', 'replaces_agreement_id',
                   'previous_agreement_id', 'proposed_by_user_id', 'proposed_by_type', 'kind'):
        op.drop_column('payment_agreements', column)

    op.drop_constraint('ck_document_requests_direction', 'document_requests', type_='check')
    op.drop_constraint('fk_document_requests_reviewed_by', 'document_requests', type_='foreignkey')
    op.drop_constraint('fk_document_requests_requested_by', 'document_requests',
                       type_='foreignkey')
    for column in ('review_note', 'reviewed_at', 'reviewed_by', 'fulfilled_at', 'due_date',
                   'requested_by', 'direction'):
        op.drop_column('document_requests', column)

    op.drop_constraint('ck_dispute_messages_sender_type', 'dispute_messages', type_='check')
    op.drop_constraint('fk_dispute_messages_org_document', 'dispute_messages', type_='foreignkey')
    op.drop_constraint('fk_dispute_messages_author', 'dispute_messages', type_='foreignkey')
    op.drop_index('ix_dispute_messages_dispute', table_name='dispute_messages')
    op.drop_column('dispute_messages', 'document_id')
    op.drop_column('dispute_messages', 'author_user_id')

    for name in ('ck_disputes_disputed_amount', 'ck_disputes_raised_by_type',
                 'ck_disputes_priority', 'ck_disputes_category', 'disputes_status_check'):
        op.drop_constraint(name, 'disputes', type_='check')
    op.create_check_constraint('disputes_status_check', 'disputes',
                               "status IN ('open','reviewing','resolved','rejected')")
    op.drop_constraint('fk_disputes_resolved_by', 'disputes', type_='foreignkey')
    op.drop_constraint('fk_disputes_assigned_to', 'disputes', type_='foreignkey')
    op.drop_index('ix_disputes_org_status', table_name='disputes')
    for column in ('last_activity_at', 'resolved_at', 'resolved_by', 'resolution_reason',
                   'assigned_at', 'assigned_to', 'expected_payment_date', 'disputed_amount_paise',
                   'raised_by_type', 'priority', 'category'):
        op.drop_column('disputes', column)

    op.drop_constraint('ck_financial_documents_source', 'financial_documents', type_='check')
    op.drop_column('financial_documents', 'size_bytes')
    op.drop_column('financial_documents', 'source')

    op.drop_index('ix_notifications_recipient', table_name='notifications')
    op.drop_index(op.f('ix_notifications_organization_id'), table_name='notifications')
    op.drop_table('notifications')
    op.drop_index('uq_notification_preferences_user', table_name='notification_preferences')
    op.drop_index('uq_notification_preferences_customer', table_name='notification_preferences')
    op.drop_index(op.f('ix_notification_preferences_organization_id'),
                  table_name='notification_preferences')
    op.drop_table('notification_preferences')
