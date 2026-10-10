"""add repo_versions table

Revision ID: 007d1b7634fc
Revises: 8fc64565b6ba
Create Date: 2026-10-04 22:40:00.000000

新增开源项目版本登记表 (repo_versions)。
每次源码抽取时登记该仓库的来源 commit/tag，保证知识库数据可追溯到具体版本，
避免后续版本升级维护时新旧版本日志条目混杂、重复抽取。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '007d1b7634fc'
down_revision: Union[str, Sequence[str], None] = '8fc64565b6ba'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'repo_versions',
        sa.Column('repo', sa.TEXT(), nullable=False),
        sa.Column('url', sa.TEXT(), nullable=True),
        sa.Column('commit_sha', sa.TEXT(), nullable=True),
        sa.Column('short_sha', sa.TEXT(), nullable=True),
        sa.Column('branch', sa.TEXT(), nullable=True),
        sa.Column('tag', sa.TEXT(), nullable=True),
        sa.Column('commit_date', sa.TEXT(), nullable=True),
        sa.Column('cloned_at', sa.TIMESTAMP(), server_default=sa.func.current_timestamp()),
        sa.Column('entry_count', sa.INTEGER(), server_default='0'),
        sa.Column('last_extracted_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('repo')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('repo_versions')