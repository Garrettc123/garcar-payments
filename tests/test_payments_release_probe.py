"""Fail-closed payments readiness and service identity contract tests."""
import json
import unittest
from unittest.mock import patch

from scripts import payments_release_probe as probe


class FakeResponse:
    status = 200

    def __init__(self, data):
        self.data = json.dumps(data).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, n):
        return self.data[:n]


class PaymentsReleaseProbeTests(unittest.TestCase):
    def test_missing_origin_fails(self):
        with self.assertRaises(probe.PreflightError):
            probe.verify("")

    def test_prohibited_origin_values(self):
        bad = ("http://example.com", "https://user:pass@example.com",
               "https://example.com/path", "https://example.com/?token=s",
               "https://localhost", "https://127.0.0.1",
               "https://example.com:8080", "https://service.railway.internal")
        for value in bad:
            with self.subTest(value=value), self.assertRaises(probe.PreflightError):
                probe.validated_origin(value)

    def test_health_200_wrong_app_fails(self):
        with patch.object(probe.urllib.request, "urlopen", return_value=FakeResponse(
                {"service": "garcar-emergency-payments", "status": "ok"})):
            with self.assertRaisesRegex(probe.PreflightError, "identity"):
                probe.verify("https://example.com")

    def test_liveness_is_not_readiness(self):
        def fake_urlopen(req, timeout=12):
            if req.full_url.endswith("/health"):
                return FakeResponse({"service": "garcar-payments", "status": "ok"})
            return FakeResponse({"service": "garcar-payments", "ready": False})
        with patch.object(probe.urllib.request, "urlopen", side_effect=fake_urlopen):
            with self.assertRaisesRegex(probe.PreflightError, "not ready"):
                probe.verify("https://example.com")

    def test_successful_readiness(self):
        def fake_urlopen(req, timeout=12):
            if req.full_url.endswith("/health"):
                return FakeResponse({"service": "garcar-payments", "status": "ok"})
            return FakeResponse({"service": "garcar-payments", "ready": True,
                                 "environment": "production", "database_backend": "postgresql"})
        with patch.object(probe.urllib.request, "urlopen", side_effect=fake_urlopen):
            probe.verify("https://example.com")

    def test_edge_only_health_cannot_pass(self):
        with patch.object(probe.urllib.request, "urlopen", return_value=FakeResponse(
                {"service": "garcar-payments", "edge": True, "status": "ok"})):
            with self.assertRaisesRegex(probe.PreflightError, "not ready"):
                probe.verify("https://example.com")


    def test_ready_environment_and_database_backend_are_required(self):
        def fake_urlopen(req, timeout=12):
            if req.full_url.endswith("/health"):
                return FakeResponse({"service": "garcar-payments", "status": "ok"})
            return FakeResponse({"service": "garcar-payments", "ready": True,
                                 "environment": "development", "database_backend": "sqlite"})
        with patch.object(probe.urllib.request, "urlopen", side_effect=fake_urlopen):
            with self.assertRaisesRegex(probe.PreflightError, "production"):
                probe.verify("https://example.com")


if __name__ == "__main__":
    unittest.main()
