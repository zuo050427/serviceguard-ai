"""创建 SQLAlchemy 数据库引擎，并统一管理事务的提交、回滚和关闭。"""

from __future__ import annotations  # 延迟类型注解求值

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from serviceguard.infrastructure.orm import Base


def _sqlite_connect_args(database_url: str) -> dict[str, bool]:
    """允许 FastAPI 的不同线程复用 SQLite 连接。"""

    if database_url.startswith("sqlite"):
        return {"check_same_thread": False}
    return {}


def build_engine(database_url: str, *, echo: bool = False) -> Engine:
    """创建数据库引擎，并确保 SQLite 真正启用外键约束。"""

    # 使用相对路径的文件数据库时，先创建 data 等父目录。
    if database_url.startswith("sqlite:///./"):
        database_path = Path(database_url.removeprefix("sqlite:///"))
        database_path.parent.mkdir(parents=True, exist_ok=True)

    engine_options = {
        "echo": echo,
        "future": True,
        "connect_args": _sqlite_connect_args(database_url),
    }
    # 内存 SQLite 默认每条连接各有一份数据库；StaticPool 让测试共享同一连接。
    if database_url.startswith("sqlite") and ":memory:" in database_url:
        engine_options["poolclass"] = StaticPool  # 只维护一个全局链接，这样才能数据共享
    engine = create_engine(database_url, **engine_options)

    if database_url.startswith("sqlite"):

        @event.listens_for(engine, "connect")  # 事件监听
        def enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            """每次建立 SQLite 连接时执行 PRAGMA，防止产生孤儿记录。"""

            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")  # 强制启动外键检查
            cursor.close()

    return engine


class Database:
    """持有数据库引擎，并向业务代码提供清晰的事务边界。"""

    def __init__(self, database_url: str, *, echo: bool = False) -> None:
        """构建引擎和 Session 工厂，但此时不会自动建表。"""

        self.engine = build_engine(database_url, echo=echo)
        self.session_factory = sessionmaker(
            bind=self.engine,
            class_=Session,
            expire_on_commit=False,  # 提交事务后对象数据不会过期
            autoflush=False,  # 关闭自动刷新
        )

    def create_schema(self) -> None:
        """根据 ORM 元数据创建缺失的数据表，主要供本地演示和测试使用。"""

        Base.metadata.create_all(self.engine)  # 只能创建新表不能修改已有表格结构

    @contextmanager
    def session(self) -> Iterator[Session]:
        """提供一个事务：正常结束提交，发生异常回滚，最后始终关闭连接。"""

        db_session = self.session_factory()
        try:
            yield db_session
            # with 代码块没有异常，统一提交本次业务修改。
            db_session.commit()
        except Exception:
            # 任意一步失败都撤销整笔事务，避免数据库只写入一半。
            db_session.rollback()
            raise
        finally:
            db_session.close()

    def dispose(self) -> None:
        """释放连接池；测试结束或应用关闭时调用。"""

        self.engine.dispose()
