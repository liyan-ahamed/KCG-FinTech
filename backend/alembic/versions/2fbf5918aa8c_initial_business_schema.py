"""tenant reference integrity

Revision ID: 2fbf5918aa8c
Revises: 6741fdec40c9
Create Date: 2026-12-15 12:06:10.075851

"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '2fbf5918aa8c'
down_revision: str | Sequence[str] | None = '6741fdec40c9'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_unique_constraint('uq_financial_documents_org_id', 'financial_documents',
                                ['organization_id', 'id'])
    op.create_unique_constraint('uq_financing_requests_org_id', 'financing_requests',
                                ['organization_id', 'id'])
    op.create_unique_constraint('uq_recommendations_org_id', 'reconciliation_recommendations',
                                ['organization_id', 'id'])
    op.drop_constraint(op.f('document_requests_document_id_fkey'), 'document_requests', type_='foreignkey')
    op.create_foreign_key('fk_document_requests_org_document', 'document_requests',
                          'financial_documents', ['organization_id', 'document_id'],
                          ['organization_id', 'id'])
    op.drop_constraint(op.f('reconciliation_decisions_recommendation_id_fkey'), 'reconciliation_decisions', type_='foreignkey')
    op.create_foreign_key('fk_reconciliation_decisions_org_recommendation',
                          'reconciliation_decisions', 'reconciliation_recommendations',
                          ['organization_id', 'recommendation_id'], ['organization_id', 'id'])
    op.drop_constraint(op.f('simulated_financing_offers_request_id_fkey'), 'simulated_financing_offers', type_='foreignkey')
    op.create_foreign_key('fk_financing_offers_org_request', 'simulated_financing_offers',
                          'financing_requests', ['organization_id', 'request_id'],
                          ['organization_id', 'id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('fk_financing_offers_org_request', 'simulated_financing_offers',
                       type_='foreignkey')
    op.create_foreign_key(op.f('simulated_financing_offers_request_id_fkey'), 'simulated_financing_offers', 'financing_requests', ['request_id'], ['id'])
    op.drop_constraint('fk_reconciliation_decisions_org_recommendation',
                       'reconciliation_decisions', type_='foreignkey')
    op.create_foreign_key(op.f('reconciliation_decisions_recommendation_id_fkey'), 'reconciliation_decisions', 'reconciliation_recommendations', ['recommendation_id'], ['id'])
    op.drop_constraint('fk_document_requests_org_document', 'document_requests',
                       type_='foreignkey')
    op.create_foreign_key(op.f('document_requests_document_id_fkey'), 'document_requests', 'financial_documents', ['document_id'], ['id'])
    op.drop_constraint('uq_recommendations_org_id', 'reconciliation_recommendations',
                       type_='unique')
    op.drop_constraint('uq_financing_requests_org_id', 'financing_requests', type_='unique')
    op.drop_constraint('uq_financial_documents_org_id', 'financial_documents', type_='unique')
