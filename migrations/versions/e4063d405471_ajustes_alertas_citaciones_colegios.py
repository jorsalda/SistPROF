"""ajustes_alertas_citaciones_colegios

Revision ID: e4063d405471
Revises: planmax01
Create Date: 2026-12-08 14:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e4063d405471'
down_revision = 'planmax01'
branch_labels = None
depends_on = None


def upgrade():
    """
    Los cambios ya fueron aplicados manualmente en la BD Local:
    - alertas: atendida, atendida_por, fecha_atencion
    - citaciones_acudiente: fecha, observaciones, tipo_origen
    - colegios: activa_recuperacion, nota_minima_recuperacion
    Esta migración solo registra el estado para que Alembic esté al día.
    """
    pass


def downgrade():
    """
    No se revierte nada para evitar pérdida de datos.
    """
    pass