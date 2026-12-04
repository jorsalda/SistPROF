"""Crear tabla plan_estudios_max_horas (maximo horas por grado/colegio)

Revision ID: planmax01
Revises: 109b8e3b3e06
Create Date: 2026-12-04

Guarda el maximo de horas semanales configurado por grado (clave normalizada)
para la vista de plan de estudios / intensidad horaria. Sin modales; editable.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "planmax01"
down_revision = "109b8e3b3e06"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "plan_estudios_max_horas",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("colegio_id", sa.Integer(), nullable=False),
        sa.Column("grado_key", sa.String(length=60), nullable=False),
        sa.Column("max_horas", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["colegio_id"], ["colegios.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("colegio_id", "grado_key", name="uq_plan_max_horas_colegio_grado"),
    )
    op.create_index("ix_plan_estudios_max_horas_colegio_id", "plan_estudios_max_horas", ["colegio_id"], unique=False)


def downgrade():
    op.drop_index("ix_plan_estudios_max_horas_colegio_id", table_name="plan_estudios_max_horas")
    op.drop_table("plan_estudios_max_horas")
