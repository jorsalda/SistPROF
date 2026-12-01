"""merge_heads_pre_deploy

Revision ID: 109b8e3b3e06
Revises: 83673c2f7a60, cf5d6e0d3ec2
Create Date: 2026-11-30 21:20:01.100898

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '109b8e3b3e06'
down_revision = ('83673c2f7a60', 'cf5d6e0d3ec2')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
