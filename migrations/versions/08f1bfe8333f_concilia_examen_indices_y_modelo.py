"""concilia_examen_indices_y_modelo

Revision ID: 08f1bfe8333f
Revises: e3312ed68f3b
Create Date: 2026-11-30 20:35:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '08f1bfe8333f'
down_revision = 'e3312ed68f3b'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('examenes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('idx_examenes_tipo_examen_id'))
        batch_op.create_index('idx_examenes_docente', ['docente_id'], unique=False)
        batch_op.create_index('idx_examenes_tipo', ['tipo_examen_id'], unique=False)

    with op.batch_alter_table('preguntas', schema=None) as batch_op:
        batch_op.create_index('idx_preguntas_examen', ['examen_id'], unique=False)

    with op.batch_alter_table('programacion_examenes', schema=None) as batch_op:
        batch_op.create_index('idx_prog_examenes_examen', ['examen_id'], unique=False)

    with op.batch_alter_table('resultados_examen', schema=None) as batch_op:
        batch_op.create_index('idx_resultados_examen', ['examen_id'], unique=False)


def downgrade():
    with op.batch_alter_table('resultados_examen', schema=None) as batch_op:
        batch_op.drop_index('idx_resultados_examen')

    with op.batch_alter_table('programacion_examenes', schema=None) as batch_op:
        batch_op.drop_index('idx_prog_examenes_examen')

    with op.batch_alter_table('preguntas', schema=None) as batch_op:
        batch_op.drop_index('idx_preguntas_examen')

    with op.batch_alter_table('examenes', schema=None) as batch_op:
        batch_op.drop_index('idx_examenes_tipo')
        batch_op.drop_index('idx_examenes_docente')
        batch_op.create_index(batch_op.f('idx_examenes_tipo_examen_id'), ['tipo_examen_id'], unique=False)
