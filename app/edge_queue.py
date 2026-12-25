"""Edge queue consumer. Pyodide-safe.

Re-verifies HMAC with stdlib. Writes D1 when env.DB exists.
Does not import stripe, SQLAlchemy, or e2e_worker.
"""
from __future__ import annotations

from app.stripe_sig import SignatureError, parse_verified_event


async def process_queued_stripe_event(body: dict, env=None) -> dict:
    payload = body.get("payload") or ""
    signature = body.get("signature") or ""
    secret = ""
    if env is not None:
        secret = getattr(env, "STRIPE_WEBHOOK_SECRET", "") or ""
    if not secret:
        print("[edge_queue] missing STRIPE_WEBHOOK_SECRET; cannot persist")
        return {"ok": False, "reason": "webhook_not_configured"}
    # Signature freshness was checked on edge ingress, before queueing.
    # Replay against the recorded ingress time: legitimate delayed queue
    # deliveries must not be rejected just because processing took >5m.
    ingress_time = body.get("received_at")
    if (not isinstance(ingress_time, (int, float))
            or isinstance(ingress_time, bool)
            or not (0 < ingress_time < float("inf"))):
        return {"ok": False, "reason": "missing_verified_ingress_time"}
    try:
        event = parse_verified_event(
            payload, signature, secret, reference_time=ingress_time
        )
    except SignatureError:
        print("[edge_queue] invalid signature on queued payload")
        return {"ok": False, "reason": "invalid_signature"}
    except ValueError:
        print("[edge_queue] malformed queued payload")
        return {"ok": False, "reason": "malformed_payload"}

    # Untrusted envelope metadata cannot substitute for signed event fields.
    event_id = event.get("id")
    event_type = event.get("type")
    if not isinstance(event_id, str) or not isinstance(event_type, str):
        return {"ok": False, "reason": "invalid_verified_event"}
    obj = (event.get("data") or {}).get("object") or {}
    trace_id = body.get("trace_id")
    print(
        f"[edge_queue] accepted event_id={event_id} type={event_type} trace={trace_id}"
    )

    db = getattr(env, "DB", None) if env is not None else None
    if db is None:
        return {
            "ok": False,
            "persisted": False,
            "reason": "d1_unbound",
            "event_id": event_id,
            "trace_id": trace_id,
        }

    from app.d1 import D1Repo

    repo = D1Repo(db)
    try:
        await repo.ensure_schema()
        inserted = await repo.record_billing_event(
            event_id=event_id,
            event_type=event_type or "unknown",
            customer_id=obj.get("customer"),
            subscription_id=obj.get("subscription"),
            invoice_id=obj.get("invoice") or obj.get("id"),
            payload=payload,
        )
        if event_type in (
            "checkout.session.completed", "checkout.session.async_payment_succeeded"
        ):
            # A completed Checkout Session can still be UNPAID when an
            # asynchronous payment method is used. Never fulfill on that.
            email = (
                ((obj.get("customer_details") or {}).get("email"))
                or obj.get("customer_email")
                or ""
            )
            plan = (obj.get("metadata") or {}).get("garcar_plan") or ""
            checkout_id = obj.get("id")
            if (
                obj.get("payment_status") == "paid"
                and isinstance(plan, str) and plan
                and isinstance(email, str) and email
                and isinstance(checkout_id, str) and checkout_id
            ):
                await repo.enqueue_fulfillment(
                    stripe_event_id=event_id,
                    checkout_session_id=checkout_id,
                    plan=plan,
                    customer_email=email.lower().strip(),
                )
            else:
                print(f"[edge_queue] fulfillment_held event_id={event_id}")
        return {
            "ok": True,
            "persisted": True,
            "inserted": inserted,
            "event_id": event_id,
            "trace_id": trace_id,
        }
    except Exception as exc:
        print(f"[edge_queue] d1_failed {type(exc).__name__}")
        return {"ok": False, "reason": "d1_failed", "event_id": event_id}
