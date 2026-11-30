"""Local SQLite proof that distinct Stripe events cannot duplicate one order.

No Cloudflare access; test matches the SQL schema shipped to D1.
"""
import sqlite3
from pathlib import Path

import pytest

from app.d1 import SCHEMA_SQL


def _insert(conn: sqlite3.Connection, event: str, checkout: str):
    conn.execute(
        """INSERT INTO fulfillment_jobs
        (stripe_event_id, checkout_session_id, plan, customer_email,
         status, attempts, email_sent, created_at, updated_at)
        VALUES (?, ?, 'audit', 'buyer@example.invalid', 'pending', 0, 0, 1, 1)""",
        (event, checkout),
    )


@pytest.mark.parametrize("schema", [
    SCHEMA_SQL,
    (Path(__file__).parents[1] / "migrations/0001_d1_init.sql").read_text(),
])
def test_different_paid_event_ids_cannot_fulfill_same_checkout_twice(schema):
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(schema)
        _insert(conn, "evt_completed", "cs_order_001")
        with pytest.raises(sqlite3.IntegrityError):
            _insert(conn, "evt_async_succeeded", "cs_order_001")
        assert conn.execute(
            "SELECT COUNT(*) FROM fulfillment_jobs WHERE checkout_session_id = ?",
            ("cs_order_001",),
        ).fetchone()[0] == 1


def test_distinct_checkout_sessions_are_allowed():
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(SCHEMA_SQL)
        _insert(conn, "evt_a", "cs_order_a")
        _insert(conn, "evt_b", "cs_order_b")
        assert conn.execute("SELECT COUNT(*) FROM fulfillment_jobs").fetchone()[0] == 2
