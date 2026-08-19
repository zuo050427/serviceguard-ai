"""基础设施层：负责数据库连接、ORM 映射、Repository 和演示数据。"""

from serviceguard.infrastructure.database import Database, build_engine

__all__ = ["Database", "build_engine"]
