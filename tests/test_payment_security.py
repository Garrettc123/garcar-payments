"""Offline regression tests: no provider calls."""
import base64
import hmac
import unittest
from app.payment_security import live_paid_checkout, valid_shopify_signature


class PaymentSecurityTests(unittest.TestCase):
    def test_signature(self):
        body = b'{"id":1}'
        secret = "unit-test-only"
        sig = base64.b64encode(hmac.digest(secret.encode(), body, "sha256")).decode()
        self.assertTrue(valid_shopify_signature(body, sig, secret))
        for payload, signature, key in [
            (body+b" ", sig, secret), (body, sig, ""), (body, "", secret),
            (body, "!", secret), (body, sig, "wrong"), (body, None, secret)
        ]:
            with self.subTest(signature=signature):
                self.assertFalse(valid_shopify_signature(payload, signature, key))

    def test_live_checkout(self):
        session = {"livemode": True, "payment_status": "paid", "id": "cs_fixture",
                   "metadata": {"garcar_plan": "audit"}}
        self.assertTrue(live_paid_checkout(session, "cs_fixture", "audit"))
        for change in [
            {"livemode": False}, {"livemode": 1}, {"livemode": None},
            {"payment_status": "unpaid"}, {"payment_status": "no_payment_required"},
            {"id": ""}, {"metadata": {}}, {"metadata": {"garcar_plan": "other"}},
            {"metadata": "invalid"},
        ]:
            with self.subTest(change=change):
                self.assertFalse(live_paid_checkout(dict(session, **change), "cs_fixture", "audit"))
        self.assertFalse(live_paid_checkout(session, "cs_other", "audit"))
