"""Offline, no-network regression coverage for fail-closed paid delivery."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.paid_delivery import asset_catalog, verified_asset_bytes, verified_paid_receipt


class FakeSession:
    def __init__(self, data, lines):
        self.data = data
        self.lines = lines

    def retrieve(self, session_id):
        return self.data

    def list_line_items(self, session_id, limit=2):
        return self.lines


class FakeRetrieve:
    def __init__(self, data):
        self.data = data

    def retrieve(self, *_args, **_kwargs):
        return self.data


def stripe_fixture():
    charge = {"id": "ch_ok", "paid": True, "captured": True, "refunded": False,
              "disputed": False, "amount_refunded": 0, "status": "succeeded"}
    intent = {"id": "pi_ok", "status": "succeeded", "amount_received": 2700,
              "currency": "usd", "livemode": True, "latest_charge": charge}
    session = {"id": "cs_ok", "status": "complete", "payment_status": "paid",
               "mode": "payment", "amount_total": 2700, "currency": "usd",
               "livemode": True, "customer_details": {"email": "buyer@example.test"},
               "payment_link": "plink_ok", "payment_intent": "pi_ok"}
    lines = {"data": [{"price": {"id": "price_ok"},
                       "quantity": 1, "amount_total": 2700}], "has_more": False}
    return SimpleNamespace(checkout=SimpleNamespace(Session=FakeSession(session, lines)),
                           PaymentIntent=FakeRetrieve(intent), Charge=FakeRetrieve(charge))


def verify(api):
    return verified_paid_receipt(api, "cs_ok", "price_ok", "buyer@example.test",
                                 payment_link_id="plink_ok", require_live=True)


def test_paid_exact_purchase_qualifies():
    assert verify(stripe_fixture())["payment_intent_id"] == "pi_ok"


@pytest.mark.parametrize("field,value", [
    ("payment_status", "unpaid"), ("payment_status", "no_payment_required"),
    ("status", "open"), ("mode", "subscription"), ("livemode", False),
    ("amount_total", 0), ("amount_total", True), ("payment_link", "plink_other"),
    ("payment_intent", ""), ("id", "cs_wrong"),
])
def test_rejects_invalid_session(field, value):
    api = stripe_fixture()
    api.checkout.Session.data[field] = value
    with pytest.raises(ValueError):
        verify(api)


@pytest.mark.parametrize("field,value", [
    ("status", "requires_payment_method"), ("amount_received", 0),
    ("currency", "eur"), ("livemode", False), ("id", "pi_other")
])
def test_rejects_invalid_intent(field, value):
    api = stripe_fixture()
    api.PaymentIntent.data[field] = value
    with pytest.raises(ValueError):
        verify(api)


@pytest.mark.parametrize("field,value", [
    ("paid", False), ("captured", False), ("refunded", True),
    ("disputed", True), ("amount_refunded", 1), ("status", "failed")
])
def test_rejects_bad_charge(field, value):
    api = stripe_fixture()
    api.PaymentIntent.data["latest_charge"][field] = value
    with pytest.raises(ValueError):
        verify(api)


def test_rejects_wrong_price_and_extra_line():
    api = stripe_fixture()
    api.checkout.Session.lines["data"][0]["price"]["id"] = "price_other"
    with pytest.raises(ValueError):
        verify(api)
    api = stripe_fixture()
    api.checkout.Session.lines["has_more"] = True
    with pytest.raises(ValueError):
        verify(api)


def test_rejects_buyer_email_mismatch():
    api = stripe_fixture()
    api.checkout.Session.data["customer_details"]["email"] = "other@example.test"
    with pytest.raises(ValueError):
        verify(api)


def test_unconfigured_manifest_is_closed(monkeypatch):
    monkeypatch.delenv("GARCAR_PAID_ASSETS_JSON", raising=False)
    assert asset_catalog() == {}
    with pytest.raises(ValueError):
        verified_asset_bytes("prompts", {})


def test_asset_digest_and_traversal(monkeypatch, tmp_path):
    raw = b"PK\x03\x04private-test-archive"
    (tmp_path / "asset.zip").write_bytes(raw)
    manifest = {"prompts": {"price_id": "price_123", "payment_link_id": "plink_123",
                             "filename": "asset.zip", "sha256": hashlib.sha256(raw).hexdigest(),
                             "name": "Test asset"}}
    monkeypatch.setenv("GARCAR_PRIVATE_ASSET_DIR", str(tmp_path))
    monkeypatch.setenv("GARCAR_PAID_ASSETS_JSON", json.dumps(manifest))
    items = asset_catalog()
    assert verified_asset_bytes("prompts", items) == (raw, "asset.zip")
    (tmp_path / "asset.zip").write_bytes(b"corrupted")
    with pytest.raises(ValueError):
        verified_asset_bytes("prompts", items)
    manifest["prompts"]["filename"] = "../private.zip"
    monkeypatch.setenv("GARCAR_PAID_ASSETS_JSON", json.dumps(manifest))
    with pytest.raises(ValueError):
        asset_catalog()


def test_supervisor_entrypoint_imports():
    # The container starts app.supervisor; a broken worker module stops the whole API.
    from app.supervisor import main, worker_loop
    assert callable(main) and callable(worker_loop)


def _production_link_webhook(monkeypatch, tmp_path, event_id, session_id, link="plink_ok"):
    """Post a signed live Payment Link checkout, which carries no garcar_plan metadata."""
    import app.main as main_module
    from fastapi.testclient import TestClient
    from tests.stripe_test_utils import signed_headers

    data = b"private zip bytes"
    monkeypatch.setenv("GARCAR_PRIVATE_ASSET_DIR", str(tmp_path))
    monkeypatch.setenv("GARCAR_PAID_ASSETS_JSON", json.dumps({"prompts": {
        "price_id": "price_ok", "payment_link_id": "plink_ok", "filename": "prompts.zip",
        "sha256": hashlib.sha256(data).hexdigest(), "name": "Prompts"}}))
    settings = SimpleNamespace(is_production=lambda: True, validate_for_production=lambda: [],
                               stripe_webhook_secret="")
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "OFFER_CATALOG", {"prompts": {
        "name": "Prompts", "price_id": "price_ok", "payment_link_id": "plink_ok",
        "mode": "payment"}})
    api = stripe_fixture()
    api.checkout.Session.data.update(id=session_id, payment_link=link)
    monkeypatch.setattr(main_module, "stripe", api)
    ledger = []
    monkeypatch.setattr(main_module, "_append_gc_ledger", lambda e, o: ledger.append(e["id"]))
    monkeypatch.setattr(main_module, "_emit_dispatch", lambda *a, **k: None)
    payload = json.dumps({"id": event_id, "type": "checkout.session.completed", "livemode": True,
                          "data": {"object": api.checkout.Session.data}}).encode()
    client = TestClient(main_module.app)

    def post():
        return client.post("/stripe-webhook", content=payload, headers=signed_headers(payload))

    return post, ledger, lambda: (tmp_path / "prompts.zip").write_bytes(data)


def _jobs(event_id):
    from app.db import FulfillmentJob, SessionLocal
    db = SessionLocal()
    try:
        return [job.plan for job in db.query(FulfillmentJob).filter_by(stripe_event_id=event_id)]
    finally:
        db.close()


def test_production_payment_link_sale_retries_until_asset_ready(monkeypatch, tmp_path):
    post, ledger, provision = _production_link_webhook(
        monkeypatch, tmp_path, "evt_link_retry", "cs_link_retry")
    assert post().status_code == 503
    assert _jobs("evt_link_retry") == [] and ledger == []
    provision()
    assert post().status_code == 200
    assert _jobs("evt_link_retry") == ["prompts"] and ledger == ["evt_link_retry"]
    # A further duplicate delivery changes nothing.
    assert post().status_code == 200
    assert _jobs("evt_link_retry") == ["prompts"] and ledger == ["evt_link_retry"]


def test_production_unknown_payment_link_is_not_queued(monkeypatch, tmp_path):
    post, ledger, provision = _production_link_webhook(
        monkeypatch, tmp_path, "evt_link_unknown", "cs_link_unknown", link="plink_other")
    provision()
    assert post().status_code == 200
    assert _jobs("evt_link_unknown") == [] and ledger == []
