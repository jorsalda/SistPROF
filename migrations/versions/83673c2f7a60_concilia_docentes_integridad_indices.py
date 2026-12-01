"""concilia_docentes_integridad_indices

Revision ID: 83673c2f7a60
Revises: 08f1bfe8333f
Create Date: 2026-11-30 20:51:44.934846

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '83673c2f7a60'
down_revision = '08f1bfe8333f'
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint('uq_docentes_documento', 'docentes', ['documento'])
    op.alter_column('docentes', 'documento', existing_type=sa.String(20), nullable=False)
    op.alter_column('docentes', 'email', existing_type=sa.String(120), nullable=False)
    op.alter_column(
        'docentes',
        'activo',
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text('true')
    )

    op.create_index('idx_docentes_colegio', 'docentes', ['colegio_id'], unique=False)
    op.create_index('idx_docentes_sede', 'docentes', ['sede_id'], unique=False)
    op.create_index('idx_docentes_documento', 'docentes', ['documento'], unique=False)
    op.create_index('idx_docentes_email', 'docentes', ['email'], unique=False)


def downgrade():
    op.drop_index('idx_docentes_email', table_name='docentes')
    op.drop_index('idx_docentes_documento', table_name='docentes')
    op.drop_index('idx_docentes_sede', table_name='docentes')
    op.drop_index('idx_docentes_colegio', table_name='docentes')

    op.alter_column(
        'docentes',
        'activo',
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None
    )
    op.alter_column('docentes', 'email', existing_type=sa.String(120), nullable=True)
    op.alter_column('docentes', 'documento', existing_type=sa.String(20), nullable=True)
    op.drop_constraint('uq_docentes_documento', 'docentes', type_='unique')
