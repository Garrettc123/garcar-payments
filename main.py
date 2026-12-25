"""Garcar Payments — FastAPI entry point.
Routes Stripe and Shopify webhooks through the cross-system integration layer.
Garcar Base Contract: /health /meta /metrics /events.
"""
import os
from collections import deque
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request, Header, HTTPException, Depends
import logging

from app.stripe_sig import parse_verified_event
from app.payment_security import valid_shopify_signature
from app.api_key_auth import require_admin_key

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
logger = logging.getLogger(__name__)

SYSTEM = "garcar-payments"
ROLE = "payments"
VERSION = "2.0.0"
CONTRACT_VERSION = "1.0.0"

app = FastAPI(
    title="Garcar Payments API",
    description="Cross-system integration: Stripe → HubSpot → Supabase → Linear → Notion → DocuSign → Hunter → Shopify → HuggingFace",
    version=VERSION,
)

_events: deque[dict[str, Any]] = deque(maxlen=1000)
_counters: dict[str, int] = {
    "requests_total": 0,
    "stripe_webhooks": 0,
    "shopify_webhooks": 0,
    "health_checks": 0,
    "meta_checks": 0,
    "metrics_checks": 0,
    "events_checks": 0,
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_event(topic: str, source: str, payload: dict[str, Any] | None = None) -> None:
    _events.append({
        "topic": topic,
        "source": source,
        "payload": payload or {},
        "timestamp": _now(),
    })


@app.get("/health")
async def health():
    _counters["health_checks"] += 1
    _counters["requests_total"] += 1
    return {
        "status": "ok",
        "system": SYSTEM,
        "version": VERSION,
        "timestamp": _now(),
        "service": SYSTEM,
    }


@app.get("/meta")
async def meta():
    _counters["meta_checks"] += 1
    _counters["requests_total"] += 1
    return {
        "system": SYSTEM,
        "role": ROLE,
        "contract_version": CONTRACT_VERSION,
        "endpoints": ["/health", "/meta", "/metrics", "/events"],
        "event_bus_topic_schema": "garcar.{system}.{event_type}",
    }


@app.get("/metrics")
async def metrics():
    _counters["metrics_checks"] += 1
    _counters["requests_total"] += 1
    return dict(_counters)


# Hardening audit Oct 2026: the event log needs PAYMENTS_ADMIN_API_KEY (503 if unset).
@app.get("/events", dependencies=[Depends(require_admin_key)])
async def events():
    _counters["events_checks"] += 1
    _counters["requests_total"] += 1
    ev = list(_events)
    return {"events": ev, "total": len(ev)}


@app.post("/webhooks/stripe")
async def stripe_webhook(
    request: Request,
    stripe_signature: str = Header(None, alias="Stripe-Signature")
):
    payload = await request.body()
    # Hardening audit Oct 2026: fail closed. An empty signing secret would let anyone
    # forge a valid-looking signature, so refuse everything until it is set.
    if not os.getenv("STRIPE_WEBHOOK_SECRET", "").strip():
        logger.error("Stripe webhook refused: STRIPE_WEBHOOK_SECRET is not set")
        raise HTTPException(status_code=503, detail="Webhook not configured")
    if not stripe_signature:
        raise HTTPException(status_code=400, detail="Missing Stripe-Signature header")
    try:
        parse_verified_event(payload.decode("utf-8"), stripe_signature,
                             os.environ["STRIPE_WEBHOOK_SECRET"].strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid webhook")
    # Legacy ingress bypassed the durable fulfillment queue.
    raise HTTPException(status_code=503, detail="Use the approved payment ingress")


@app.post("/webhooks/shopify")
async def shopify_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None, alias="X-Shopify-Hmac-Sha256"),
):
    secret = os.getenv("SHOPIFY_WEBHOOK_SECRET", "")
    if not secret.strip():
        raise HTTPException(status_code=503, detail="Webhook not configured")
    if not valid_shopify_signature(await request.body(), x_shopify_hmac_sha256, secret):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    # No durable Shopify consumer exists here. Do not acknowledge or fulfill.
    raise HTTPException(status_code=503, detail="Shopify fulfillment not enabled")


@app.get("/integrations/status", dependencies=[Depends(require_admin_key)])
async def integration_status():
    """Quick check of which env vars are configured."""
    import os
    keys = [
        "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET",
        "HUBSPOT_TOKEN", "SUPABASE_URL", "SUPABASE_SERVICE_KEY",
        "LINEAR_API_KEY", "LINEAR_TEAM_ID",
        "NOTION_TOKEN", "NOTION_CLIENTS_DB_ID",
        "DOCUSIGN_ACCOUNT_ID", "DOCUSIGN_ACCESS_TOKEN",
        "HUNTER_API_KEY", "SHOPIFY_STORE_DOMAIN", "SHOPIFY_ADMIN_TOKEN",
        "HF_TOKEN", "GITHUB_TOKEN"
    ]
    return {
        k: ("✅ set" if os.environ.get(k) else "❌ missing")
        for k in keys
    }
