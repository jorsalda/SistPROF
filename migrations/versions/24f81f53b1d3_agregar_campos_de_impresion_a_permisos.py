"""agregar campos de impresion a permisos

Revision ID: 24f81f53b1d3
Revises: 467721a4d1b8
Create Date: 2026-11-30 16:38:10.597380

Agrega las columnas impreso, fecha_impresion e impreso_por a la tabla permisos.
"""
from alembic import op
import sqlalchemy as sa


revision = '24f81f53b1d3'
down_revision = '467721a4d1b8'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'permisos',
        sa.Column('impreso', sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        'permisos',
        sa.Column('fecha_impresion', sa.DateTime(), nullable=True)
    )
    op.add_column(
        'permisos',
        sa.Column('impreso_por', sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        'fk_permisos_impreso_por_usuarios',
        'permisos',
        'usuarios',
        ['impreso_por'],
        ['id'],
        ondelete='SET NULL'
    )


def downgrade():
    op.drop_constraint(
        'fk_permisos_impreso_por_usuarios',
        'permisos',
        type_='foreignkey'
    )
    op.drop_column('permisos', 'impreso_por')
    op.drop_column('permisos', 'fecha_impresion')
    op.drop_column('permisos', 'impreso')
