import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# 将项目根目录加入模块搜索路径以复用全局配置
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from src.config import get_config

# Alembic Config 对象
config = context.config

# 配置 Python 日志记录
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 动态绑定 config.yml 中的数据库存储路径（支持外部自定义覆盖）
current_url = config.get_main_option("sqlalchemy.url")
if not current_url or "driver://user:pass@localhost/dbname" in current_url:
    app_cfg = get_config()
    db_path = app_cfg.get("storage.db_path", "data/knowledge_base.db")
    abs_db_path = os.path.abspath(os.path.join(ROOT_DIR, db_path))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{abs_db_path}")

target_metadata = None


def run_migrations_offline() -> None:
    """离线模式运行数据库迁移"""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True  # 启用 SQLite 批量模式支持无损结构变更
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式运行数据库迁移"""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True  # 启用 SQLite 批量模式支持无损结构变更
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
