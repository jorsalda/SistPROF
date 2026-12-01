"""corrige_alerta_indices_y_nulos

Revision ID: 1a8c8011b7cb
Revises: 8cf1d7961a41
Create Date: 2026-11-30 20:03:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '1a8c8011b7cb'
down_revision = '8cf1d7961a41'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('alertas', schema=None) as batch_op:
        batch_op.alter_column('activa',
               existing_type=sa.BOOLEAN(),
               nullable=False,
               existing_server_default=sa.text('false'))
        batch_op.create_index('idx_alertas_activa_atendida', ['activa', 'atendida'], unique=False)
        batch_op.create_index('idx_alertas_atendida_por', ['atendida_por'], unique=False)
        batch_op.create_index('idx_alertas_estudiante', ['estudiante_id'], unique=False)
        batch_op.create_index('idx_alertas_tipo_atendida', ['tipo', 'atendida'], unique=False)


def downgrade():
    with op.batch_alter_table('alertas', schema=None) as batch_op:
        batch_op.drop_index('idx_alertas_tipo_atendida')
        batch_op.drop_index('idx_alertas_estudiante')
        batch_op.drop_index('idx_alertas_atendida_por')
        batch_op.drop_index('idx_alertas_activa_atendida')
        batch_op.alter_column('activa',
               existing_type=sa.BOOLEAN(),
               nullable=True,
               existing_server_default=sa.text('false'))
