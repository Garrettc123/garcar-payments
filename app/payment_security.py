"""Pure provider-event policy; no provider side effects."""
import base64
import binascii
import hmac


def valid_shopify_signature(body: bytes, signature: str, secret: str) -> bool:
    if not isinstance(body, bytes) or not isinstance(signature, str):
        return False
    if not isinstance(secret, str) or not secret.strip() or not signature:
        return False
    try:
        received = base64.b64decode(signature, validate=True)
    except (ValueError, binascii.Error):
        return False
    return hmac.compare_digest(received, hmac.digest(secret.encode(), body, "sha256"))


def live_paid_checkout(session, expected_id=None, expected_plan=None) -> bool:
    """Verify payment eligibility, not payout or bank settlement."""
    try:
        metadata = session.get("metadata") or {}
        plan = metadata.get("garcar_plan")
        sid = session.get("id")
        return (
            session.get("livemode") is True
            and session.get("payment_status") == "paid"
            and isinstance(sid, str) and bool(sid)
            and isinstance(plan, str) and bool(plan)
            and (expected_id is None or sid == expected_id)
            and (expected_plan is None or plan == expected_plan)
        )
    except (AttributeError, TypeError):
        return False
