"""initial_schema

Revision ID: e67b195d0912
Revises: 
Create Date: 2026-10-03 22:09:29.189239

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e67b195d0912'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """初始化构建知识库核心表结构与全文索引虚表"""
    # 1. 结构化日志主表 log_entries
    op.create_table(
        'log_entries',
        sa.Column('log_id', sa.String(), primary_key=True),
        sa.Column('repo', sa.String(), nullable=False),
        sa.Column('file_path', sa.String(), nullable=False),
        sa.Column('class_name', sa.String(), nullable=False),
        sa.Column('method_name', sa.String(), nullable=False),
        sa.Column('line_number', sa.Integer(), nullable=False),
        sa.Column('log_level', sa.String(), nullable=False),
        sa.Column('logger_name', sa.String(), nullable=False),
        sa.Column('template', sa.Text(), nullable=False),
        sa.Column('raw_pattern', sa.Text(), nullable=True),
        sa.Column('param_count', sa.Integer(), nullable=False),
        sa.Column('parameters', sa.Text(), nullable=True),
        sa.Column('code_context', sa.Text(), nullable=True),
        sa.Column('docstring', sa.Text(), nullable=True),
        sa.Column('domain_tags', sa.Text(), nullable=True),
    )
    op.create_index('idx_log_repo', 'log_entries', ['repo'])
    op.create_index('idx_log_level', 'log_entries', ['log_level'])
    op.create_index('idx_log_params', 'log_entries', ['param_count'])

    # 2. 槽位持久化函数钩子表 slot_hooks (显式绑定 repo 来源)
    op.create_table(
        'slot_hooks',
        sa.Column('log_id', sa.String(), primary_key=True),
        sa.Column('template', sa.Text(), nullable=False),
        sa.Column('repo', sa.String(), nullable=True),
        sa.Column('hooks_json', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.current_timestamp()),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.current_timestamp()),
    )
    op.create_index('idx_slot_hooks_template', 'slot_hooks', ['template'])
    op.create_index('idx_slot_hooks_repo', 'slot_hooks', ['repo'])

    # 3. SQLite FTS5 全文索引虚表
    op.execute("""
    CREATE VIRTUAL TABLE IF NOT EXISTS log_entries_fts USING fts5(
        log_id UNINDEXED,
        template,
        method_name,
        docstring,
        parameters,
        tokenize = 'porter unicode61'
    )
    """)


def downgrade() -> None:
    """回滚删除数据表与索引"""
    op.execute("DROP TABLE IF EXISTS log_entries_fts")
    op.drop_index('idx_slot_hooks_repo', table_name='slot_hooks')
    op.drop_index('idx_slot_hooks_template', table_name='slot_hooks')
    op.drop_table('slot_hooks')
    op.drop_index('idx_log_params', table_name='log_entries')
    op.drop_index('idx_log_level', table_name='log_entries')
    op.drop_index('idx_log_repo', table_name='log_entries')
    op.drop_table('log_entries')
