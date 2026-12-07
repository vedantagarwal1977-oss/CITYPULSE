"""SQLite coverage for the additive data-integrity Alembic revision."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

MIGRATION_FILE = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "0002_data_integrity.py"
)
SPEC = importlib.util.spec_from_file_location("citypulse_data_integrity_migration", MIGRATION_FILE)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Unable to load migration at {MIGRATION_FILE}")
MIGRATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MIGRATION)


def create_legacy_schema(connection) -> None:
    connection.exec_driver_sql(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL)"
    )
    connection.exec_driver_sql(
        "CREATE TABLE civic_actions ("
        "id INTEGER PRIMARY KEY, incident_id INTEGER NOT NULL, "
        "user_id INTEGER NOT NULL, action_type VARCHAR(30) NOT NULL)"
    )
    connection.exec_driver_sql(
        "CREATE TABLE credit_transactions ("
        "id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, action_id INTEGER, "
        "amount INTEGER NOT NULL, reason VARCHAR(255) NOT NULL, created_at TIMESTAMP)"
    )
    connection.exec_driver_sql("INSERT INTO users (id, email) VALUES (1, 'user@test.local')")


def run_upgrade(connection) -> None:
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        MIGRATION.upgrade()


class DataIntegrityMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        self.connection = self.engine.connect()
        self.transaction = self.connection.begin()
        create_legacy_schema(self.connection)

    def tearDown(self) -> None:
        if self.transaction.is_active:
            self.transaction.rollback()
        self.connection.close()
        self.engine.dispose()

    def test_existing_ledger_is_preserved_and_daily_usage_is_backfilled(self):
        self.connection.execute(
            text(
                "INSERT INTO civic_actions (id, incident_id, user_id, action_type) "
                "VALUES (7, 11, 1, 'support')"
            )
        )
        self.connection.execute(
            text(
                "INSERT INTO credit_transactions "
                "(id, user_id, action_id, amount, reason, created_at) "
                "VALUES (9, 1, 7, 12, 'Existing reward', '2026-03-10 12:00:00')"
            )
        )

        run_upgrade(self.connection)

        ledger = self.connection.execute(
            text(
                "SELECT amount, reason, idempotency_key FROM credit_transactions WHERE id = 9"
            )
        ).one()
        self.assertEqual(ledger, (12, "Existing reward", "civic-action:7"))
        usage = self.connection.execute(
            text(
                "SELECT credits_awarded FROM credit_daily_usage "
                "WHERE user_id = 1 AND usage_date = '2026-03-10'"
            )
        ).scalar_one()
        self.assertEqual(usage, 12)

        with self.assertRaises(IntegrityError):
            self.connection.execute(
                text(
                    "INSERT INTO civic_actions (id, incident_id, user_id, action_type) "
                    "VALUES (8, 11, 1, 'support')"
                )
            )
        self.connection.rollback()

    def test_duplicate_legacy_actions_fail_without_deleting_rows(self):
        self.connection.execute(
            text(
                "INSERT INTO civic_actions (id, incident_id, user_id, action_type) "
                "VALUES (7, 11, 1, 'support'), (8, 11, 1, 'support')"
            )
        )

        with self.assertRaisesRegex(RuntimeError, "duplicate community actions"):
            run_upgrade(self.connection)

        count = self.connection.execute(text("SELECT COUNT(*) FROM civic_actions")).scalar_one()
        self.assertEqual(count, 2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
