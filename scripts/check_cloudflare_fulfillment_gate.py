#!/usr/bin/env python3
"""Fail-closed STATIC Cloudflare payment deployment configuration gate.

This cannot prove live Cloudflare resources, credentials, or D1 migrations.
It rejects deployments that would silently acknowledge unpersisted Stripe
events, or lose events after queue retries exhaust without a dead-letter queue.
"""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path


def validate(config: dict) -> list[str]:
    errors: list[str] = []
    databases = config.get("d1_databases") or []
    configured_db = [
        db for db in databases
        if db.get("binding") == "DB"
        and db.get("database_name") == "garcar-payments-db"
        and isinstance(db.get("database_id"), str)
        and re.fullmatch(r"(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})", db["database_id"])
    ]
    if len(configured_db) != 1:
        errors.append(
            "One non-placeholder D1 DB binding for garcar-payments-db is required"
        )

    queues = config.get("queues") or {}
    producers = queues.get("producers") or []
    consumers = queues.get("consumers") or []
    if not any(
        row.get("queue") == "stripe-events"
        and row.get("binding") == "STRIPE_QUEUE"
        for row in producers
    ):
        errors.append("STRIPE_QUEUE producer binding is missing")

    matching = [
        row for row in consumers if row.get("queue") == "stripe-events"
    ]
    if len(matching) != 1:
        errors.append("Exactly one stripe-events consumer configuration required")
    else:
        consumer = matching[0]
        if not isinstance(consumer.get("max_retries"), int) or consumer["max_retries"] < 3:
            errors.append("Stripe queue needs at least three retries")
        if consumer.get("dead_letter_queue") != "stripe-events-dlq":
            errors.append("Stripe queue requires its dedicated DLQ")

    return errors


def main(path: str = "wrangler.toml") -> int:
    try:
        with Path(path).open("rb") as stream:
            config = tomllib.load(stream)
    except (FileNotFoundError, tomllib.TOMLDecodeError, OSError) as exc:
        print(f"::error::Cloudflare config unreadable: {type(exc).__name__}")
        return 2

    errors = validate(config)
    for error in errors:
        print(f"::error::{error}")
    if errors:
        print("BLOCKED: No Cloudflare deploy. Queue storage must be durable first.")
        return 3
    print(
        "Static Cloudflare queue/D1 wiring verified. This does NOT verify live "
        "Cloudflare bindings, D1 migrations, IAM or real webhook delivery."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "wrangler.toml"))
