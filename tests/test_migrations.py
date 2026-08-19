"""Alembic 迁移测试：从真正的空数据库执行 upgrade，并检查预期表、索引和版本号。"""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


class MigrationTests(unittest.TestCase):
    def test_upgrade_from_empty_database_creates_expected_schema(self) -> None:
        with TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "migration-test.db"
            database_url = f"sqlite:///{database_path.as_posix()}"
            config = Config(str(PROJECT_ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
            config.set_main_option("sqlalchemy.url", database_url)

            command.upgrade(config, "head")

            engine = create_engine(database_url)
            try:
                inspector = inspect(engine)
                tables = set(inspector.get_table_names())
                conversation_indexes = {
                    item["name"] for item in inspector.get_indexes("conversations")
                }
            finally:
                engine.dispose()

            self.assertEqual(
                tables,
                {
                    "agent_runs",
                    "alembic_version",
                    "approvals",
                    "audit_logs",
                    "conversation_messages",
                    "conversations",
                    "customers",
                    "customer_memories",
                    "devices",
                    "evidence_refs",
                    "order_items",
                    "orders",
                    "products",
                    "ticket_messages",
                    "tickets",
                    "tool_calls",
                },
            )
            self.assertIn("ix_conversations_customer_status", conversation_indexes)

            command.downgrade(config, "base")
            engine = create_engine(database_url)
            try:
                tables_after_downgrade = set(inspect(engine).get_table_names())
            finally:
                engine.dispose()

            self.assertEqual(tables_after_downgrade, {"alembic_version"})


if __name__ == "__main__":
    unittest.main()
