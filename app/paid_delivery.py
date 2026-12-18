"""Fail-closed Stripe receipt verification and private, integrity-checked assets.

This module intentionally does no network or provider writes. The Stripe client
and immutable buyer-specific receipt identifiers are supplied by its caller.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from typing import Any

MAX_ASSET_BYTES = 64 * 1024 * 1024


def _field(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid {name}")
    return value.strip()


def asset_catalog() -> dict[str, dict[str, str]]:
    """Only explicitly configured immutable digital SKUs are eligible.

    GARCAR_PAID_ASSETS_JSON maps a product plan to its exact Stripe Price,
    Payment Link, relative filename, SHA-256 digest and customer-facing name.
    An absent or malformed configuration never creates a purchasable SKU.
    """
    raw = os.environ.get("GARCAR_PAID_ASSETS_JSON", "")
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError("Invalid private asset manifest") from exc
    if not isinstance(value, dict):
        raise ValueError("Invalid private asset manifest")
    result = {}
    for plan, item in value.items():
        if (not isinstance(plan, str) or not re.fullmatch(r"[a-z0-9_]{1,64}", plan)
                or not isinstance(item, dict)):
            raise ValueError("Invalid private asset manifest entry")
        price = _field(item.get("price_id"), "price_id")
        link = _field(item.get("payment_link_id"), "payment_link_id")
        filename = _field(item.get("filename"), "filename")
        digest = _field(item.get("sha256"), "sha256").lower()
        name = _field(item.get("name"), "name")
        if (not re.fullmatch(r"price_[A-Za-z0-9]+", price) or
                not re.fullmatch(r"plink_[A-Za-z0-9]+", link) or
                len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest) or
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.zip", filename)):
            raise ValueError("Invalid private asset manifest entry")
        result[plan] = {"price_id": price, "payment_link_id": link,
                        "filename": filename, "sha256": digest, "name": name}
    return result


def verified_paid_receipt(stripe_api: Any, session_id: str, price_id: str,
                          buyer_email: str, payment_link_id: str | None = None,
                          require_live: bool = False) -> dict[str, str]:
    """Read-only Stripe verification; no entitlement on missing/partial payment.

    A complete session, one exact SKU, succeeded intent and intact captured
    charge are all required. Refunds/disputes revoke access on every request.
    """
    session_id = _field(session_id, "checkout_session_id")
    price_id = _field(price_id, "price_id")
    buyer_email = _field(buyer_email, "buyer_email").lower()
    session = stripe_api.checkout.Session.retrieve(session_id)
    actual_email = ((session.get("customer_details") or {}).get("email") or
                    session.get("customer_email") or "")
    if (session.get("id") != session_id or session.get("status") != "complete" or
            session.get("payment_status") != "paid" or session.get("mode") != "payment" or
            not isinstance(session.get("amount_total"), int) or
            isinstance(session.get("amount_total"), bool) or session["amount_total"] <= 0 or
            not isinstance(actual_email, str) or actual_email.strip().lower() != buyer_email or
            (require_live and session.get("livemode") is not True)):
        raise ValueError("Checkout is not a verified paid purchase")
    if payment_link_id is not None and session.get("payment_link") != payment_link_id:
        raise ValueError("Checkout payment link does not match product")
    if payment_link_id is None and session.get("payment_link"):
        raise ValueError("Unrecognized external payment link")
    line_items = stripe_api.checkout.Session.list_line_items(session_id, limit=2)
    lines = line_items.get("data") or []
    if (line_items.get("has_more") or len(lines) != 1 or
            (lines[0].get("price") or {}).get("id") != price_id or
            lines[0].get("quantity") != 1 or
            lines[0].get("amount_total") != session.get("amount_total")):
        raise ValueError("Checkout does not match the exact product price")
    intent_id = _field(session.get("payment_intent"), "payment_intent")
    intent = stripe_api.PaymentIntent.retrieve(intent_id, expand=["latest_charge"])
    if (intent.get("id") != intent_id or intent.get("status") != "succeeded" or
            intent.get("amount_received") != session.get("amount_total") or
            intent.get("currency") != session.get("currency") or
            (require_live and intent.get("livemode") is not True)):
        raise ValueError("Payment intent has not settled at Stripe")
    charge = intent.get("latest_charge")
    if isinstance(charge, str):
        charge = stripe_api.Charge.retrieve(charge)
    if (not isinstance(charge, dict) or charge.get("paid") is not True or
            charge.get("captured") is not True or charge.get("refunded") is not False or
            charge.get("disputed") is not False or charge.get("amount_refunded") != 0 or
            charge.get("status") != "succeeded"):
        raise ValueError("Charge is missing, refunded, disputed or not captured")
    return {"session_id": session_id, "email": buyer_email,
            "payment_intent_id": intent_id,
            "customer_id": session.get("customer") or ""}


def verified_asset_bytes(plan: str, manifest: dict[str, dict[str, str]]) -> tuple[bytes, str]:
    """Read only a private, hash-pinned ZIP from an operator-provisioned mount."""
    item = manifest.get(plan)
    root_env = os.environ.get("GARCAR_PRIVATE_ASSET_DIR", "")
    if not item or not root_env:
        raise ValueError("Private paid asset is not configured")
    root = Path(root_env).resolve(strict=True)
    path = root / item["filename"]
    if not root.is_dir() or path.is_symlink() or path.resolve(strict=True).parent != root:
        raise ValueError("Unsafe private paid asset path")
    if not path.is_file() or path.stat().st_size > MAX_ASSET_BYTES:
        raise ValueError("Missing or oversized private paid asset")
    data = path.read_bytes()
    if len(data) > MAX_ASSET_BYTES or not hmac.compare_digest(
            hashlib.sha256(data).hexdigest(), item["sha256"]):
        raise ValueError("Paid asset integrity verification failed")
    return data, item["filename"]
