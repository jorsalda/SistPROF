"""drop_examen_fecha_legacy

Revision ID: e3312ed68f3b
Revises: 9891ea146788
Create Date: 2026-11-30 20:31:38.307151

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e3312ed68f3b'
down_revision = '9891ea146788'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_column('examenes', 'fecha')


def downgrade():
    op.add_column('examenes', sa.Column('fecha', sa.Date(), nullable=True))
