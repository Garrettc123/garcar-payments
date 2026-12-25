"""
Tests for production-hardening additions:
- Settings module fail-closed behaviour
- Signed download URL verification
- Fulfillment worker (offline / mocked)
- Email adapter test double
- /livez and /readyz endpoints
- Download endpoint
"""
from __future__ import annotations

import os
import time
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.settings import Settings
from app.download import build_signed_download_url, verify_download_token
from app.email_adapter import ResendEmailAdapter, get_email_adapter


# ── Settings: production validation ─────────────────────────────────────────

def test_production_startup_refuses_incomplete_configuration():
    from app.settings import assert_production_ready
    with patch("app.settings.get_settings", return_value=Settings(
            environment="production", stripe_secret_key="")):
        with pytest.raises(RuntimeError, match="Production configuration incomplete"):
            assert_production_ready()


def test_development_startup_allows_missing_production_integrations():
    from app.settings import assert_production_ready
    with patch("app.settings.get_settings", return_value=Settings(
            environment="development", stripe_secret_key="")):
        assert_production_ready()


def test_settings_production_rejects_missing_stripe_key():
    """Production startup must fail when STRIPE_SECRET_KEY is absent."""
    s = Settings(
        stripe_secret_key="",
        environment="production",
    )
    missing = s.validate_for_production()
    assert "STRIPE_SECRET_KEY" in missing


def test_settings_production_rejects_missing_webhook_secret():
    s = Settings(
        stripe_secret_key="sk_live_test",
        stripe_webhook_secret="",
        environment="production",
    )
    missing = s.validate_for_production()
    assert "STRIPE_WEBHOOK_SECRET" in missing


def test_settings_production_rejects_missing_signing_secret():
    s = Settings(
        stripe_secret_key="sk_live_test",
        stripe_webhook_secret="whsec_test",
        download_signing_secret="",
        environment="production",
    )
    missing = s.validate_for_production()
    assert "DOWNLOAD_SIGNING_SECRET" in missing


def test_settings_production_passes_when_all_secrets_set():
    s = Settings(
        stripe_secret_key="sk_live_test",
        stripe_webhook_secret="whsec_test",
        download_signing_secret="abc123abc123abc123abc123abc123ab",
        app_base_url="https://example.com",
        stripe_price_audit="price_a",
        stripe_price_dealdesk="price_b",
        stripe_price_starter="price_c",
        stripe_price_pro="price_d",
        stripe_price_agency="price_e",
        supabase_url="https://example.supabase.co",
        supabase_service_key="service-key-test",
        environment="production",
        database_url="postgresql+psycopg://user:pass@postgres/db",
        cors_allow_origins="https://example.com",
        hubspot_access_token="test_hubspot",
        asana_access_token="test_asana",
        asana_workspace_gid="test_workspace",
        notion_token="test_notion",
        notion_revenue_db_id="test_db",
        resend_api_key="test_resend",
        email_from="noreply@example.com",
        linear_api_key="test_linear",
        linear_team_id="test_team",
    )
    assert s.validate_for_production() == []


def test_settings_rejects_placeholder_stripe_key():
    import pydantic
    with pytest.raises((pydantic.ValidationError, ValueError)):
        Settings(stripe_secret_key="sk_test_REPLACE_ME")


def test_settings_is_production():
    s = Settings(environment="production")
    assert s.is_production() is True

    s2 = Settings(environment="development")
    assert s2.is_production() is False


# ── Download URL signing ──────────────────────────────────────────────────────

def _override_signing_secret(secret: str):
    """Patch the signing secret for the duration of a test."""
    import app.download as _dl
    original = _dl._signing_secret
    _dl._signing_secret = lambda: secret
    return original


def test_download_url_valid_signature():
    import app.download as _dl
    orig = _dl._signing_secret
    _dl._signing_secret = lambda: "test-secret-abc"
    try:
        url = build_signed_download_url("audit", "buyer@example.com", "evt_123", ttl_seconds=3600)
        assert "/download?" in url
        assert "sig=" in url
        assert "expires=" in url
    finally:
        _dl._signing_secret = orig


def test_download_verify_valid_token():
    import app.download as _dl
    orig = _dl._signing_secret
    _dl._signing_secret = lambda: "test-secret-abc"
    try:
        expires = int(time.time()) + 3600
        from app.download import _sign, _SIGNATURE_VERSION
        payload = f"{_SIGNATURE_VERSION}:audit:buyer@example.com:evt_123:{expires}"
        sig = _sign(payload, "test-secret-abc")
        assert verify_download_token("audit", "buyer@example.com", "evt_123", expires, sig) is True
    finally:
        _dl._signing_secret = orig


def test_download_verify_expired_token():
    import app.download as _dl
    orig = _dl._signing_secret
    _dl._signing_secret = lambda: "test-secret-abc"
    try:
        expires = int(time.time()) - 1  # already expired
        from app.download import _sign, _SIGNATURE_VERSION
        payload = f"{_SIGNATURE_VERSION}:audit:buyer@example.com:evt_123:{expires}"
        sig = _sign(payload, "test-secret-abc")
        assert verify_download_token("audit", "buyer@example.com", "evt_123", expires, sig) is False
    finally:
        _dl._signing_secret = orig


def test_download_verify_bad_signature():
    expires = int(time.time()) + 3600
    assert verify_download_token("audit", "buyer@example.com", "evt_123", expires, "badsig") is False


# ── Email adapter ─────────────────────────────────────────────────────────────

def test_missing_email_provider_blocks_fulfillment(monkeypatch):
    import app.email_adapter as delivery
    from types import SimpleNamespace
    monkeypatch.setattr(delivery, "_adapter", None)
    with patch("app.settings.get_settings", return_value=SimpleNamespace(resend_api_key="", email_from="")):
        with pytest.raises(ValueError, match="RESEND_API_KEY"):
            get_email_adapter()


@pytest.mark.parametrize("receipt", [None, {}, {"id": ""}])
def test_delivery_requires_provider_acceptance(receipt):
    with patch("resend.Emails.send", return_value=receipt):
        adapter = ResendEmailAdapter("unit-only", "sender@example.invalid")
        with pytest.raises(RuntimeError, match="acceptance unconfirmed"):
            adapter.send_download_link("user@example.invalid", "Review", "https://example.invalid/file")


def test_delivery_returns_provider_receipt():
    with patch("resend.Emails.send", return_value={"id": "accepted-1"}):
        adapter = ResendEmailAdapter("unit-only", "sender@example.invalid")
        assert adapter.send_download_link("user@example.invalid", "Review", "https://example.invalid/file") == "accepted-1"


# ── /livez and /readyz ────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_livez(client):
    resp = client.get("/livez")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "alive"
    assert "uptime_s" in data


def test_readyz(client):
    # In test environment STRIPE_SECRET_KEY is not set, so readyz returns 503
    # OR if the test env has it set it returns 200 — either is acceptable;
    # we just check the endpoint exists and returns JSON.
    resp = client.get("/readyz")
    assert resp.status_code in (200, 503)
    assert resp.headers["content-type"].startswith("application/json")


# ── /download endpoint ────────────────────────────────────────────────────────

def test_download_endpoint_rejects_bad_sig(client):
    resp = client.get(
        "/download",
        params={
            "plan": "audit",
            "email": "buyer@example.com",
            "event_id": "evt_test",
            "expires": int(time.time()) + 3600,
            "sig": "invalidsig",
        },
    )
    assert resp.status_code == 403


def test_download_endpoint_rejects_expired(client):
    import app.download as _dl
    orig = _dl._signing_secret
    _dl._signing_secret = lambda: "test-secret-abc"
    try:
        expires = int(time.time()) - 1
        from app.download import _sign, _SIGNATURE_VERSION
        payload = f"{_SIGNATURE_VERSION}:audit:buyer@example.com:evt_exp:{expires}"
        sig = _sign(payload, "test-secret-abc")
        resp = client.get(
            "/download",
            params={
                "plan": "audit",
                "email": "buyer@example.com",
                "event_id": "evt_exp",
                "expires": expires,
                "sig": sig,
            },
        )
        assert resp.status_code == 403
    finally:
        _dl._signing_secret = orig



def test_production_readiness_rejects_missing_required_config():
    from app.main import app
    from fastapi.testclient import TestClient
    from app.settings import Settings
    with patch("app.main.get_settings", return_value=Settings(
            environment="production", stripe_secret_key="sk_live_dummy")):
        response = TestClient(app).get("/readyz")
    assert response.status_code == 503
    assert response.json()["detail"] == {"ready": False}
    assert "STRIPE" not in str(response.json())  # no public configuration disclosure


def test_production_checkout_does_not_charge_when_unready():
    from app.main import app
    from fastapi.testclient import TestClient
    from app.settings import Settings
    with patch("app.main.get_settings", return_value=Settings(
            environment="production", stripe_secret_key="sk_live_dummy")):
        with patch("stripe.checkout.Session.create") as call:
            response = TestClient(app).post("/create-checkout-session", json={
                "plan": "audit", "email": "buyer@example.com"})
            call.assert_not_called()
    assert response.status_code == 503


def test_production_catalog_disallows_baked_in_development_prices():
    from app.main import _build_offer_catalog
    with patch("app.main.get_settings", return_value=Settings(
            environment="production", stripe_secret_key="sk_live_dummy",
            stripe_price_audit="", stripe_price_dealdesk="")):
        catalog = _build_offer_catalog()
    assert catalog["audit"]["price_id"] == ""
    assert catalog["dealdesk"]["price_id"] == ""


def test_production_rejects_sqlite_and_wildcard_cors():
    s = Settings(environment="production", stripe_secret_key="sk_live_dummy",
                 database_url="sqlite:///./local.db", cors_allow_origins="*")
    missing = s.validate_for_production()
    assert "DATABASE_URL" in missing
    assert "CORS_ALLOW_ORIGINS" in missing


def test_production_rejects_test_mode_key():
    s = Settings(environment="production", stripe_secret_key="sk_test_dummy")
    assert "STRIPE_SECRET_KEY" in s.validate_for_production()



def test_missing_production_fulfillment_providers_are_blocking():
    s = Settings(environment="production", stripe_secret_key="sk_live_dummy",
                 stripe_webhook_secret="whsec_dummy", resend_api_key="",
                 hubspot_access_token="", asana_access_token="")
    missing = s.validate_for_production()
    assert "RESEND_API_KEY" in missing
    assert "HUBSPOT_ACCESS_TOKEN" in missing
    assert "ASANA_ACCESS_TOKEN" in missing


def test_missing_resend_cannot_select_fake_production_adapter():
    import app.email_adapter as email
    with patch("app.settings.get_settings", return_value=Settings(
            environment="production", resend_api_key="")):
        with patch.object(email, "_adapter", None):
            with pytest.raises(RuntimeError, match="RESEND_API_KEY"):
                email.get_email_adapter()


def test_existing_fake_email_adapter_rejected_in_production():
    import app.email_adapter as email
    with patch("app.settings.get_settings", return_value=Settings(
            environment="production", resend_api_key="test_resend")):
        with patch.object(email, "_adapter", TestEmailAdapter()):
            with pytest.raises(RuntimeError, match="real email adapter"):
                email.get_email_adapter()


def test_resend_requires_provider_message_receipt():
    from app.email_adapter import ResendEmailAdapter
    adapter = ResendEmailAdapter("dummy_api_key", "sender@example.com")
    with patch("resend.Emails.send", return_value={}):
        with pytest.raises(RuntimeError, match="acknowledge"):
            adapter.send_download_link("buyer@example.com", "Audit", "https://example.com/download")
    with patch("resend.Emails.send", return_value={"id": "email_123"}) as sent:
        adapter.send_download_link("buyer@example.com", "Audit", "https://example.com/download")
        sent.assert_called_once()


def test_worker_does_not_claim_jobs_when_production_configuration_incomplete():
    from app.e2e_worker import run_once
    with patch("app.e2e_worker.get_settings", return_value=Settings(
            environment="production", resend_api_key="")):
        with patch("app.e2e_worker.SessionLocal") as db:
            assert run_once() == 0
            db.assert_not_called()


def test_production_webhook_rejects_partial_fulfillment_before_event_write():
    from app.main import app
    from tests.stripe_test_utils import signed_headers
    from fastapi.testclient import TestClient
    payload = b'{"id":"evt_unready","type":"checkout.session.completed"}'
    with patch("app.main.get_settings", return_value=Settings(
            environment="production", stripe_secret_key="sk_live_dummy",
            stripe_webhook_secret="whsec_test_secret")):
        with patch("app.main.parse_verified_event") as verified:
            result = TestClient(app).post("/stripe-webhook", content=payload,
                                          headers=signed_headers(payload))
            verified.assert_not_called()
    assert result.status_code == 503
