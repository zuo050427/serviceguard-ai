"""Alembic 迁移运行环境：连接项目 ORM 元数据，并支持在线/离线两种迁移。"""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Alembic 从 migrations 目录执行，因此手动加入 src 才能导入项目 ORM。
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from serviceguard.infrastructure.orm import Base  # noqa: E402

# context.config 对应 alembic.ini 和命令行参数。
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 自动生成迁移时，Alembic 会拿数据库结构与这份 ORM metadata 对比。
target_metadata = Base.metadata


def get_database_url() -> str:
    """优先读取命令行 -x database_url，其次使用 alembic.ini 默认地址。"""

    command_line = context.get_x_argument(as_dictionary=True)
    return command_line.get("database_url") or config.get_main_option("sqlalchemy.url")


def run_migrations_offline() -> None:
    """离线模式只生成 SQL，不建立真实数据库连接。"""

    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式建立连接并真正执行升级或降级。"""

    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_database_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    # SQLAlchemy 2.x 关闭裸连接时会回滚隐式事务；使用 begin() 可提交
    # Alembic 版本号记录。SQLite 的 DDL 本身并不完整支持事务，更需要显式处理。
    with connectable.begin() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


# Alembic 根据命令参数决定执行哪种模式。
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
