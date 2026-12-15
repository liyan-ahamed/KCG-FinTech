"""financial document binary storage

Store uploaded document bytes in PostgreSQL (BYTEA) instead of the API server's filesystem,
and link documents to payments and disputes. Additive: existing rows keep their metadata and
legacy storage_key; scripts/import_legacy_documents.py copies any legacy files into the
database. Works on local PostgreSQL and Supabase (no extensions required).

Revision ID: badfcf9f3da8
Revises: 4c2d9e7a1b30
Create Date: 2026-12-15 08:52:18.739799

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'badfcf9f3da8'
down_revision: str | Sequence[str] | None = '4c2d9e7a1b30'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
DOCUMENT_TYPES = ("invoice", "payment_proof", "purchase_order", "delivery_receipt",
                  "dispute_evidence", "other")


def upgrade() -> None:
    op.add_column('financial_documents', sa.Column('payment_id', sa.Uuid(), nullable=True))
    op.add_column('financial_documents', sa.Column('dispute_id', sa.Uuid(), nullable=True))
    op.add_column('financial_documents', sa.Column('document_type', sa.String(length=30),
                                                   server_default='other', nullable=False))
    op.add_column('financial_documents', sa.Column('content', sa.LargeBinary(), nullable=True))
    # PDFs and images are already compressed: store out of line without TOAST compression.
    op.execute("ALTER TABLE financial_documents ALTER COLUMN content SET STORAGE EXTERNAL")
    op.alter_column('financial_documents', 'storage_key',
                    existing_type=sa.VARCHAR(length=500), nullable=True)

    # Preserve existing links: documents attached through dispute messages or requests.
    op.execute("""
        UPDATE financial_documents d SET dispute_id = src.dispute_id,
               document_type = 'dispute_evidence'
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
    op.create_check_constraint('ck_financial_documents_has_content', 'financial_documents',
                               "content IS NOT NULL OR storage_key IS NOT NULL")
    op.create_check_constraint(
        'ck_financial_documents_content_size', 'financial_documents',
        "content IS NULL OR (octet_length(content) = size_bytes "
        f"AND size_bytes <= {MAX_DOCUMENT_BYTES})")


def downgrade() -> None:
    # Refuse to drop document bytes that exist only in the database.
    bind = op.get_bind()
    orphaned = bind.execute(sa.text(
        "SELECT count(*) FROM financial_documents WHERE storage_key IS NULL")).scalar()
    if orphaned:
        raise RuntimeError(f"{orphaned} documents are stored only in PostgreSQL; "
                           "downgrading would delete them. Export them first.")
    op.drop_constraint('ck_financial_documents_content_size', 'financial_documents',
                       type_='check')
    op.drop_constraint('ck_financial_documents_has_content', 'financial_documents',
                       type_='check')
    op.drop_constraint('ck_financial_documents_type', 'financial_documents', type_='check')
    op.drop_constraint('fk_financial_documents_org_payment', 'financial_documents',
                       type_='foreignkey')
    op.drop_constraint('fk_financial_documents_org_dispute', 'financial_documents',
                       type_='foreignkey')
    op.drop_index('ix_financial_documents_org_payment', table_name='financial_documents')
    op.drop_index('ix_financial_documents_org_invoice', table_name='financial_documents')
    op.drop_index('ix_financial_documents_org_dispute', table_name='financial_documents')
    op.alter_column('financial_documents', 'storage_key',
                    existing_type=sa.VARCHAR(length=500), nullable=False)
    op.drop_column('financial_documents', 'content')
    op.drop_column('financial_documents', 'document_type')
    op.drop_column('financial_documents', 'dispute_id')
    op.drop_column('financial_documents', 'payment_id')
