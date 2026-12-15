"""financial document links and types

Link documents to payments and disputes, and make document_type a required, checked value.
Document bytes stay where Phase 5 put them: durable shared storage (PostgreSQL
`document_blobs` by default), referenced by financial_documents.storage_key.

document_type was added (nullable, unchecked) by Phase 5. Existing rows are backfilled:
documents attached to a dispute message or document request become `dispute_evidence`
and are linked to that dispute; any other row without a type becomes `other`.

Revision ID: badfcf9f3da8
Revises: d7a3e9c0f2b1
Create Date: 2026-12-15 08:52:18.739799

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'badfcf9f3da8'
down_revision: str | Sequence[str] | None = 'd7a3e9c0f2b1'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOCUMENT_TYPES = ("invoice", "purchase_order", "delivery_receipt", "credit_note",
                  "payment_receipt", "bank_statement", "dispute_evidence", "other")


def upgrade() -> None:
    op.add_column('financial_documents', sa.Column('payment_id', sa.Uuid(), nullable=True))
    op.add_column('financial_documents', sa.Column('dispute_id', sa.Uuid(), nullable=True))

    # Preserve existing links: documents attached through dispute messages or requests.
    op.execute("""
        UPDATE financial_documents d SET dispute_id = src.dispute_id,
               document_type = COALESCE(d.document_type, 'dispute_evidence')
        FROM (SELECT organization_id, document_id, min(dispute_id::text)::uuid AS dispute_id
              FROM (SELECT organization_id, document_id, dispute_id FROM dispute_messages
                    WHERE document_id IS NOT NULL
                    UNION ALL
                    SELECT organization_id, document_id, dispute_id FROM document_requests
                    WHERE document_id IS NOT NULL) links
              GROUP BY organization_id, document_id) src
        WHERE d.organization_id = src.organization_id AND d.id = src.document_id
          AND d.dispute_id IS NULL
    """)
    op.execute("UPDATE financial_documents SET document_type = 'other' "
               "WHERE document_type IS NULL")
    op.alter_column('financial_documents', 'document_type',
                    existing_type=sa.String(length=30), nullable=False,
                    server_default='other')

    op.create_index('ix_financial_documents_org_dispute', 'financial_documents',
                    ['organization_id', 'dispute_id'], unique=False)
    op.create_index('ix_financial_documents_org_invoice', 'financial_documents',
                    ['organization_id', 'invoice_id'], unique=False)
    op.create_index('ix_financial_documents_org_payment', 'financial_documents',
                    ['organization_id', 'payment_id'], unique=False)
    op.create_foreign_key('fk_financial_documents_org_dispute', 'financial_documents',
                          'disputes', ['organization_id', 'dispute_id'],
                          ['organization_id', 'id'])
    op.create_foreign_key('fk_financial_documents_org_payment', 'financial_documents',
                          'payments', ['organization_id', 'payment_id'],
                          ['organization_id', 'id'])
    types = ",".join(f"'{t}'" for t in DOCUMENT_TYPES)
    op.create_check_constraint('ck_financial_documents_type', 'financial_documents',
                               f"document_type IN ({types})")


def downgrade() -> None:
    op.drop_constraint('ck_financial_documents_type', 'financial_documents', type_='check')
    op.drop_constraint('fk_financial_documents_org_payment', 'financial_documents',
                       type_='foreignkey')
    op.drop_constraint('fk_financial_documents_org_dispute', 'financial_documents',
                       type_='foreignkey')
    op.drop_index('ix_financial_documents_org_payment', table_name='financial_documents')
    op.drop_index('ix_financial_documents_org_invoice', table_name='financial_documents')
    op.drop_index('ix_financial_documents_org_dispute', table_name='financial_documents')
    op.alter_column('financial_documents', 'document_type',
                    existing_type=sa.String(length=30), nullable=True, server_default=None)
    op.drop_column('financial_documents', 'dispute_id')
    op.drop_column('financial_documents', 'payment_id')
