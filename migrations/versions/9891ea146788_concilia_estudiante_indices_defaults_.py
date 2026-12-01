"""concilia_estudiante_indices_defaults_legacy

Revision ID: 9891ea146788
Revises: 1a8c8011b7cb
Create Date: 2026-11-30 20:15:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9891ea146788'
down_revision = '1a8c8011b7cb'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('estudiantes', schema=None) as batch_op:
        batch_op.create_index('idx_estudiantes_acudiente', ['acudiente_principal_id'], unique=False)
        batch_op.create_index('idx_estudiantes_colegio', ['colegio_id'], unique=False)
        batch_op.create_index('idx_estudiantes_docente', ['docente_id'], unique=False)
        batch_op.create_index('idx_estudiantes_grupo', ['grupo_id'], unique=False)
        batch_op.create_index('idx_estudiantes_jornada', ['jornada_id'], unique=False)
        batch_op.create_index('idx_estudiantes_sede', ['sede_id'], unique=False)
        batch_op.alter_column('tipo_documento',
               existing_type=sa.VARCHAR(length=20),
               server_default=sa.text("'TI'"),
               existing_nullable=True)
        batch_op.alter_column('apellido',
               existing_type=sa.VARCHAR(length=150),
               server_default=sa.text("''"),
               existing_nullable=False)


def downgrade():
    with op.batch_alter_table('estudiantes', schema=None) as batch_op:
        batch_op.alter_column('apellido',
               existing_type=sa.VARCHAR(length=150),
               server_default=None,
               existing_nullable=False)
        batch_op.alter_column('tipo_documento',
               existing_type=sa.VARCHAR(length=20),
               server_default=sa.text("'CC'::character varying"),
               existing_nullable=True)
        batch_op.drop_index('idx_estudiantes_sede')
        batch_op.drop_index('idx_estudiantes_jornada')
        batch_op.drop_index('idx_estudiantes_grupo')
        batch_op.drop_index('idx_estudiantes_docente')
        batch_op.drop_index('idx_estudiantes_colegio')
        batch_op.drop_index('idx_estudiantes_acudiente')
