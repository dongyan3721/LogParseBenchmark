"""add_new_feature_table

Revision ID: 8fc64565b6ba
Revises: e67b195d0912
Create Date: 2026-10-03 23:02:18.450196

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8fc64565b6ba'
down_revision: Union[str, Sequence[str], None] = 'e67b195d0912'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
