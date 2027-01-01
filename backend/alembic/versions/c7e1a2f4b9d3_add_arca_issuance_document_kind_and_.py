"""add arca_issuance document_kind and cancels_issuance_id

Step 8.5, issuing credit notes through ARCA (services/arca/credit_note.py).
arca_issuance.document_kind says whether a row asked ARCA for an invoice or
for a credit note ('invoice' for every existing row), and
cancels_issuance_id points a credit note at the issuance of the invoice it
cancels in full.

ARCA numbers credit notes apart from invoices (its own sequence per type and
punto de venta), so the two partial unique indexes that guard a sequence are
rebuilt with the kind in them: one unresolved issuance per sequence, and one
authorized issuance per number of a sequence. A third one allows one credit
note per invoice among the attempts that are authorized or may still be
(pending, unknown, conflict); a rejected or not issued attempt frees it.

Additive: every existing row is an invoice, and for invoices alone the new
indexes guard exactly what the old ones did. The previous release ignores the
new columns and writes invoices as before, so a Vercel rollback keeps working.
It would then treat an unresolved credit note as blocking the invoices of its
punto de venta too, which is the cautious side.

Revision ID: c7e1a2f4b9d3
Revises: 4cdd06ae94be
Create Date: 2026-12-31 22:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7e1a2f4b9d3'
down_revision: Union[str, Sequence[str], None] = '4cdd06ae94be'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UNRESOLVED = sa.text("state IN ('pending', 'unknown', 'conflict')")
AUTHORIZED = sa.text("state = 'authorized'")
LIVE = sa.text("state IN ('pending', 'unknown', 'conflict', 'authorized')")


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'arca_issuance', sa.Column('document_kind', sa.String(), server_default='invoice', nullable=False)
    )
    op.add_column('arca_issuance', sa.Column('cancels_issuance_id', sa.String(), nullable=True))
    op.create_foreign_key(
        'fk_arca_issuance_cancels_issuance', 'arca_issuance', 'arca_issuance', ['cancels_issuance_id'], ['id']
    )
    op.create_check_constraint(
        'valid_issuance_document_kind', 'arca_issuance', "document_kind IN ('invoice', 'credit_note')"
    )
    op.create_check_constraint(
        'valid_issuance_cancels', 'arca_issuance',
        "(document_kind = 'credit_note') = (cancels_issuance_id IS NOT NULL)",
    )
    op.create_check_constraint(
        'valid_issuance_cancels_other', 'arca_issuance', "cancels_issuance_id IS NULL OR cancels_issuance_id <> id"
    )

    # The new indexes are created before the old ones are dropped: a sequence is never left unguarded
    op.create_index(
        'uq_arca_issuance_unresolved_kind', 'arca_issuance',
        ['environment', 'invoice_type', 'point_of_sale', 'document_kind'], unique=True, postgresql_where=UNRESOLVED,
    )
    op.create_index(
        'uq_arca_issuance_authorized_kind_number', 'arca_issuance',
        ['environment', 'invoice_type', 'point_of_sale', 'document_kind', 'number'],
        unique=True, postgresql_where=AUTHORIZED,
    )
    op.create_index(
        'uq_arca_issuance_cancels_issuance', 'arca_issuance', ['cancels_issuance_id'],
        unique=True, postgresql_where=LIVE,
    )
    op.drop_index('uq_arca_issuance_unresolved', table_name='arca_issuance', postgresql_where=UNRESOLVED)
    op.drop_index('uq_arca_issuance_authorized_number', table_name='arca_issuance', postgresql_where=AUTHORIZED)


def downgrade() -> None:
    """
    Downgrade schema. Fails while credit notes exist that share a number, or an
    unresolved state, with an invoice of their punto de venta: the old indexes
    can't hold both, and no row is ever deleted to make room.
    """
    op.create_index(
        'uq_arca_issuance_authorized_number', 'arca_issuance',
        ['environment', 'invoice_type', 'point_of_sale', 'number'], unique=True, postgresql_where=AUTHORIZED,
    )
    op.create_index(
        'uq_arca_issuance_unresolved', 'arca_issuance',
        ['environment', 'invoice_type', 'point_of_sale'], unique=True, postgresql_where=UNRESOLVED,
    )
    op.drop_index('uq_arca_issuance_cancels_issuance', table_name='arca_issuance', postgresql_where=LIVE)
    op.drop_index(
        'uq_arca_issuance_authorized_kind_number', table_name='arca_issuance', postgresql_where=AUTHORIZED
    )
    op.drop_index('uq_arca_issuance_unresolved_kind', table_name='arca_issuance', postgresql_where=UNRESOLVED)
    op.drop_constraint('valid_issuance_cancels_other', 'arca_issuance', type_='check')
    op.drop_constraint('valid_issuance_cancels', 'arca_issuance', type_='check')
    op.drop_constraint('valid_issuance_document_kind', 'arca_issuance', type_='check')
    op.drop_constraint('fk_arca_issuance_cancels_issuance', 'arca_issuance', type_='foreignkey')
    op.drop_column('arca_issuance', 'cancels_issuance_id')
    op.drop_column('arca_issuance', 'document_kind')
