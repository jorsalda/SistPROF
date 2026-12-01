"""add_campos_nombres_completos_actores

Revision ID: 467721a4d1b8
Revises: 52c3a04bdaa1
Create Date: 2026-11-23 16:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '467721a4d1b8'
down_revision = '52c3a04bdaa1' # O la revisión que tengas actualmente en la cabeza (head)
branch_labels = None
depends_on = None


def upgrade():
    # 1. Usuarios
    op.add_column('usuarios', sa.Column('segundo_nombre', sa.String(length=100), nullable=True))
    op.add_column('usuarios', sa.Column('segundo_apellido', sa.String(length=100), nullable=True))

    # 2. Docentes
    op.add_column('docentes', sa.Column('segundo_nombre', sa.String(length=100), nullable=True))
    op.add_column('docentes', sa.Column('segundo_apellido', sa.String(length=100), nullable=True))

    # 3. Estudiantes
    op.add_column('estudiantes', sa.Column('segundo_nombre', sa.String(length=150), nullable=True))
    op.add_column('estudiantes', sa.Column('segundo_apellido', sa.String(length=150), nullable=True))

    # 4. Acudientes
    op.add_column('acudientes', sa.Column('segundo_nombre', sa.String(length=100), nullable=True))
    op.add_column('acudientes', sa.Column('segundo_apellido', sa.String(length=100), nullable=True))

    # 5. Coordinadores
    op.add_column('coordinadores', sa.Column('nombre', sa.String(length=100), nullable=True))
    op.add_column('coordinadores', sa.Column('segundo_nombre', sa.String(length=100), nullable=True))
    op.add_column('coordinadores', sa.Column('segundo_apellido', sa.String(length=100), nullable=True))


def downgrade():
    # Deshacer los cambios en orden inverso
    # 5. Coordinadores
    op.drop_column('coordinadores', 'segundo_apellido')
    op.drop_column('coordinadores', 'segundo_nombre')
    op.drop_column('coordinadores', 'nombre')

    # 4. Acudientes
    op.drop_column('acudientes', 'segundo_apellido')
    op.drop_column('acudientes', 'segundo_nombre')

    # 3. Estudiantes
    op.drop_column('estudiantes', 'segundo_apellido')
    op.drop_column('estudiantes', 'segundo_nombre')

    # 2. Docentes
    op.drop_column('docentes', 'segundo_apellido')
    op.drop_column('docentes', 'segundo_nombre')

    # 1. Usuarios
    op.drop_column('usuarios', 'segundo_apellido')
    op.drop_column('usuarios', 'segundo_nombre')