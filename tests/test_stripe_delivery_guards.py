"""Offline regression contracts: signed ingress, durable queue, paid-only fulfillment.

No provider calls, real cards, credentials, or production writes.
"""
import importlib.util
import json
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from app.edge_queue import process_queued_stripe_event
from app.stripe_sig import (
    SignatureError, compute_signature, parse_verified_event, verify_header,
)

SECRET = "whsec_fixture_only"


def signed_event(*, event_type="checkout.session.completed", payment_status="paid",
                 event_id="evt_delivery_fixture", plan="audit", timestamp=None):
    timestamp = int(time.time() if timestamp is None else timestamp)
    event = {
        "id": event_id, "type": event_type, "livemode": False,
        "data": {"object": {
            "id": "cs_delivery_fixture", "payment_status": payment_status,
            "customer_details": {"email": "buyer@example.invalid"},
            "metadata": {"garcar_plan": plan},
        }},
    }
    payload = json.dumps(event, separators=(",", ":"))
    signature = f"t={timestamp},v1={compute_signature(timestamp, payload, SECRET)}"
    return {"payload": payload, "signature": signature, "received_at": float(timestamp)}


class StripeSignatureIngressTests(unittest.TestCase):
    def test_current_signed_payload_accepted(self):
        item = signed_event()
        self.assertEqual(
            parse_verified_event(item["payload"], item["signature"], SECRET)["id"],
            "evt_delivery_fixture",
        )

    def test_future_signed_timestamp_rejected(self):
        item = signed_event(timestamp=int(time.time()) + 600)
        with self.assertRaisesRegex(SignatureError, "timestamp outside tolerance"):
            parse_verified_event(item["payload"], item["signature"], SECRET)

    def test_invalid_tolerance_cannot_disable_replay_protection(self):
        item = signed_event()
        with self.assertRaisesRegex(SignatureError, "invalid Stripe signature tolerance"):
            verify_header(item["payload"], item["signature"], SECRET, tolerance=0)

    def test_queue_delay_does_not_invalidate_original_ingress_signature(self):
        ingress = int(time.time()) - 1200
        item = signed_event(timestamp=ingress)
        with self.assertRaises(SignatureError):
            parse_verified_event(item["payload"], item["signature"], SECRET)
        verified = parse_verified_event(
            item["payload"], item["signature"], SECRET,
            reference_time=item["received_at"],
        )
        self.assertEqual(verified["id"], "evt_delivery_fixture")

    def test_nonfinite_queue_ingress_time_rejected(self):
        item = signed_event()
        with self.assertRaises(SignatureError):
            parse_verified_event(
                item["payload"], item["signature"], SECRET,
                reference_time=float("nan"),
            )


class EdgeQueueDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def _env(self, *, db=True, secret=SECRET):
        return types.SimpleNamespace(
            STRIPE_WEBHOOK_SECRET=secret, DB=object() if db else None
        )

    async def _with_repo(self, item):
        with patch("app.d1.D1Repo") as repo_class:
            repo = repo_class.return_value
            repo.ensure_schema = AsyncMock()
            repo.record_billing_event = AsyncMock(return_value=True)
            repo.enqueue_fulfillment = AsyncMock(return_value=True)
            result = await process_queued_stripe_event(item, self._env())
            return result, repo

    async def test_missing_d1_is_retryable_not_acknowledged(self):
        result = await process_queued_stripe_event(signed_event(), self._env(db=False))
        self.assertFalse(result["ok"])
        self.assertFalse(result["persisted"])
        self.assertEqual(result["reason"], "d1_unbound")

    async def test_missing_secret_is_not_reported_as_success(self):
        result = await process_queued_stripe_event(signed_event(), self._env(secret=""))
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "webhook_not_configured")

    async def test_paid_checkout_persists_then_enqueues(self):
        result, repo = await self._with_repo(signed_event())
        self.assertTrue(result["ok"] and result["persisted"])
        repo.record_billing_event.assert_awaited_once()
        repo.enqueue_fulfillment.assert_awaited_once()

    async def test_unpaid_checkout_is_recorded_but_not_fulfilled(self):
        result, repo = await self._with_repo(signed_event(payment_status="unpaid"))
        self.assertTrue(result["persisted"])
        repo.record_billing_event.assert_awaited_once()
        repo.enqueue_fulfillment.assert_not_awaited()

    async def test_paid_async_checkout_can_enqueue_after_completion(self):
        result, repo = await self._with_repo(
            signed_event(event_type="checkout.session.async_payment_succeeded")
        )
        self.assertTrue(result["persisted"])
        repo.enqueue_fulfillment.assert_awaited_once()

    async def test_missing_offer_metadata_holds_fulfillment(self):
        result, repo = await self._with_repo(signed_event(plan=""))
        self.assertTrue(result["persisted"])
        repo.enqueue_fulfillment.assert_not_awaited()

    async def test_db_failure_is_not_success(self):
        with patch("app.d1.D1Repo") as repo_class:
            repo = repo_class.return_value
            repo.ensure_schema = AsyncMock(side_effect=RuntimeError("db offline"))
            result = await process_queued_stripe_event(signed_event(), self._env())
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "d1_failed")

    async def test_delayed_queue_delivery_uses_authenticated_ingress_time(self):
        item = signed_event(timestamp=int(time.time()) - 900)
        result, repo = await self._with_repo(item)
        self.assertTrue(result["persisted"])
        repo.record_billing_event.assert_awaited_once()


class CloudflareBatchRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_persistence_retries_only_failed_message(self):
        workers_stub = types.ModuleType("workers")
        workers_stub.WorkerEntrypoint = object
        workers_stub.Response = object
        with patch.dict(sys.modules, {"workers": workers_stub}):
            spec = importlib.util.spec_from_file_location(
                "_delivery_test_entry", Path(__file__).parents[1] / "app" / "entry.py"
            )
            entry_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(entry_module)
        instance = entry_module.Default()
        instance.env = self
        good = MagicMock(body={"id": "good"})
        bad = MagicMock(body={"id": "bad"})
        batch = types.SimpleNamespace(messages=[good, bad])
        with patch(
            "app.edge_queue.process_queued_stripe_event",
            new=AsyncMock(side_effect=[
                {"ok": True, "persisted": True},
                {"ok": False, "persisted": False, "reason": "d1_failed"},
            ]),
        ):
            await instance.queue(batch)
        good.retry.assert_not_called()
        bad.retry.assert_called_once_with()


class FulfillmentAdmissionTests(unittest.TestCase):
    def test_unpaid_or_unmapped_checkout_never_opens_database(self):
        from app.main import _enqueue_fulfillment, OFFER_CATALOG
        with patch.dict(OFFER_CATALOG, {"audit": {"name": "fixture"}}, clear=True):
            for status, plan in [("unpaid", "audit"), ("paid", ""), ("paid", "unknown")]:
                with self.subTest(status=status, plan=plan):
                    with patch("app.main.SessionLocal") as connect:
                        _enqueue_fulfillment(
                            {"id": "evt_offline_fixture"},
                            {"id": "cs_offline_fixture", "payment_status": status,
                             "metadata": {"garcar_plan": plan},
                             "customer_details": {"email": "buyer@example.invalid"}},
                        )
                        connect.assert_not_called()
