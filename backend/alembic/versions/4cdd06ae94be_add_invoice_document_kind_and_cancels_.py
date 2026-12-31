"""add invoice document_kind and cancels_invoice_id

Step 8.5, credit notes. A nota de crédito is stored as a row of `invoice`:
document_kind says which rows are credit notes ('invoice' for every existing
row), and cancels_invoice_id points a credit note at the one invoice it
cancels in full (unique: an invoice has at most one credit note). How the
pair counts in the Monotributo windows is a rule of services/windows.py, not
of the schema.
Additive: the previous release ignores both columns, so a Vercel rollback
keeps working. It would then count a credit note as one more invoice, which
overstates the totals (the cautious side) until the new release is back.

Revision ID: 4cdd06ae94be
Revises: 0b39b56575ed
Create Date: 2026-12-31 17:37:27.986758

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4cdd06ae94be'
down_revision: Union[str, Sequence[str], None] = '0b39b56575ed'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('invoice', sa.Column('document_kind', sa.String(), server_default='invoice', nullable=False))
    op.add_column('invoice', sa.Column('cancels_invoice_id', sa.String(), nullable=True))
    op.create_index('uq_invoice_cancels_invoice_id', 'invoice', ['cancels_invoice_id'], unique=True)
    op.create_foreign_key('fk_invoice_cancels_invoice', 'invoice', 'invoice', ['cancels_invoice_id'], ['id'])
    op.create_check_constraint(
        'valid_invoice_document_kind', 'invoice', "document_kind IN ('invoice', 'credit_note')"
    )
    op.create_check_constraint(
        'valid_invoice_cancels_kind', 'invoice', "cancels_invoice_id IS NULL OR document_kind = 'credit_note'"
    )
    op.create_check_constraint(
        'valid_invoice_cancels_other', 'invoice', "cancels_invoice_id IS NULL OR cancels_invoice_id <> id"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('valid_invoice_cancels_other', 'invoice', type_='check')
    op.drop_constraint('valid_invoice_cancels_kind', 'invoice', type_='check')
    op.drop_constraint('valid_invoice_document_kind', 'invoice', type_='check')
    op.drop_constraint('fk_invoice_cancels_invoice', 'invoice', type_='foreignkey')
    op.drop_index('uq_invoice_cancels_invoice_id', table_name='invoice')
    op.drop_column('invoice', 'cancels_invoice_id')
    op.drop_column('invoice', 'document_kind')
