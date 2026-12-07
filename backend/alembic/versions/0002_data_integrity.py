"""Add database-backed idempotency and daily credit accounting.

Revision ID: 0002_data_integrity
Revises: 0001
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text

revision = "0002_data_integrity"
down_revision = "0001"
branch_labels = None
depends_on = None


def _assert_no_duplicates(
    connection,
    table: str,
    columns: tuple[str, ...],
    label: str,
    *,
    where: str = "",
) -> None:
    grouped = ", ".join(columns)
    duplicates = connection.execute(
        text(
            f"SELECT {grouped}, COUNT(*) AS row_count FROM {table} {where} "
            f"GROUP BY {grouped} HAVING COUNT(*) > 1 LIMIT 5"
        )
    ).mappings().all()
    if duplicates:
        examples = [dict(row) for row in duplicates]
        raise RuntimeError(
            f"Cannot apply data-integrity migration: duplicate {label} exist "
            f"({examples}). Resolve them explicitly without deleting ledger history."
        )


def _has_unique(inspector, table: str, name: str) -> bool:
    indexes = inspector.get_indexes(table)
    constraints = inspector.get_unique_constraints(table)
    return any(index.get("name") == name and index.get("unique") for index in indexes) or any(
        constraint.get("name") == name for constraint in constraints
    )


def _ensure_unique_index(
    connection,
    table: str,
    name: str,
    columns: list[str],
) -> None:
    inspector = inspect(connection)
    if not _has_unique(inspector, table, name):
        op.create_index(name, table, columns, unique=True)


def upgrade() -> None:
    connection = op.get_bind()
    tables = set(inspect(connection).get_table_names())
    required = {"users", "civic_actions", "credit_transactions"}
    missing = required - tables
    if missing:
        raise RuntimeError(
            "Cannot apply data-integrity migration; required tables are missing: "
            + ", ".join(sorted(missing))
        )

    _assert_no_duplicates(
        connection,
        "civic_actions",
        ("incident_id", "user_id", "action_type"),
        "community actions for the same user and incident",
    )
    _assert_no_duplicates(
        connection,
        "credit_transactions",
        ("action_id",),
        "credit awards for the same civic action",
        where="WHERE action_id IS NOT NULL",
    )

    transaction_columns = {
        column["name"] for column in inspect(connection).get_columns("credit_transactions")
    }
    if "idempotency_key" not in transaction_columns:
        op.add_column("credit_transactions", sa.Column("idempotency_key", sa.String(length=200)))
    else:
        _assert_no_duplicates(
            connection,
            "credit_transactions",
            ("idempotency_key",),
            "credit idempotency keys",
            where="WHERE idempotency_key IS NOT NULL",
        )

    connection.execute(
        text(
            "UPDATE credit_transactions "
            "SET idempotency_key = 'civic-action:' || CAST(action_id AS VARCHAR) "
            "WHERE action_id IS NOT NULL AND idempotency_key IS NULL"
        )
    )

    if "credit_daily_usage" not in tables:
        op.create_table(
            "credit_daily_usage",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("usage_date", sa.Date(), nullable=False),
            sa.Column("credits_awarded", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_award_amount", sa.Integer(), nullable=False, server_default="0"),
            sa.UniqueConstraint("user_id", "usage_date", name="uq_credit_daily_usage_user_date"),
            sa.CheckConstraint("credits_awarded >= 0", name="ck_credit_daily_usage_nonnegative"),
            sa.CheckConstraint(
                "last_award_amount >= 0",
                name="ck_credit_daily_usage_last_nonnegative",
            ),
        )

    _ensure_unique_index(
        connection,
        "civic_actions",
        "uq_civic_actions_incident_user_type",
        ["incident_id", "user_id", "action_type"],
    )
    _ensure_unique_index(
        connection,
        "credit_transactions",
        "uq_credit_transactions_action_id",
        ["action_id"],
    )
    _ensure_unique_index(
        connection,
        "credit_transactions",
        "uq_credit_transactions_idempotency_key",
        ["idempotency_key"],
    )
    _ensure_unique_index(
        connection,
        "credit_daily_usage",
        "uq_credit_daily_usage_user_date",
        ["user_id", "usage_date"],
    )

    connection.execute(
        text(
            "INSERT INTO credit_daily_usage "
            "(user_id, usage_date, credits_awarded, last_award_amount) "
            "SELECT user_id, DATE(created_at), SUM(amount), 0 "
            "FROM credit_transactions "
            "WHERE amount > 0 AND created_at IS NOT NULL AND 1 = 1 "
            "GROUP BY user_id, DATE(created_at) "
            "ON CONFLICT (user_id, usage_date) DO NOTHING"
        )
    )


def downgrade() -> None:
    raise RuntimeError(
        "This migration is intentionally irreversible because removing idempotency "
        "and daily usage data would weaken ledger integrity."
    )
