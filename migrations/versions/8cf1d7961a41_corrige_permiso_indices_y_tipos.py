"""corrige_permiso_indices_y_tipos

Revision ID: 8cf1d7961a41
Revises: 24f81f53b1d3
Create Date: 2026-11-30 19:50:01.361660

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '8cf1d7961a41'
down_revision = '24f81f53b1d3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('permisos', schema=None) as batch_op:
        batch_op.create_index(
            'idx_permisos_colegio_fechas',
            ['colegio_id', 'fecha_inicio', 'fecha_fin'],
            unique=False,
        )
        batch_op.create_index(
            'idx_permisos_docente',
            ['docente_id'],
            unique=False,
        )
        batch_op.create_index(
            'idx_permisos_estado_impreso',
            ['estado', 'impreso'],
            unique=False,
        )
        batch_op.create_index(
            'idx_permisos_impreso_por',
            ['impreso_por'],
            unique=False,
        )
        batch_op.drop_column('activo')


def downgrade():
    with op.batch_alter_table('permisos', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'activo',
                sa.Boolean(),
                server_default=sa.text('true'),
                autoincrement=False,
                nullable=True,
            )
        )
        batch_op.drop_index('idx_permisos_impreso_por')
        batch_op.drop_index('idx_permisos_estado_impreso')
        batch_op.drop_index('idx_permisos_docente')
        batch_op.drop_index('idx_permisos_colegio_fechas')
