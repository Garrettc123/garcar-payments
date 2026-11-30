"""Read-only identity-aware payments health preflight; not transaction certification."""
from __future__ import annotations

import ipaddress
import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

SERVICE = "garcar-payments"
MAX_RESPONSE_BYTES = 32768


class PreflightError(ValueError):
    pass


def validated_origin(raw: str) -> str:
    """Reject local/credential-bearing origins; require an HTTPS service root."""
    if not isinstance(raw, str) or not raw or len(raw) > 2048 or raw != raw.strip():
        raise PreflightError("missing or invalid production service origin")
    try:
        p = urlsplit(raw)
        port = p.port
    except ValueError as exc:
        raise PreflightError("malformed service origin") from exc
    hostname = p.hostname or ""
    if (p.scheme != "https" or not hostname or p.username or p.password
            or p.path not in ("", "/") or p.query or p.fragment
            or port not in (None, 443)
            or hostname.endswith((".local", ".internal", ".localhost"))
            or hostname == "localhost"):
        raise PreflightError("HTTPS service origin required")
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not ip.is_global:
            raise PreflightError("nonpublic IP address")
    return raw.rstrip("/")


def _get_json(url: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "Garcar-ReadOnly-Release-Probe/1"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=12) as response:
        if response.status != 200:
            raise PreflightError("health response not HTTP 200")
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise PreflightError("response too large")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise PreflightError("health response was not valid JSON") from exc
    if not isinstance(data, dict):
        raise PreflightError("health response was not an object")
    return data


def verify(raw_origin: str) -> None:
    origin = validated_origin(raw_origin)
    health = _get_json(origin + "/health")
    if health.get("service") != SERVICE or health.get("status") != "ok":
        raise PreflightError("unexpected payment service identity or health")
    ready = _get_json(origin + "/readyz")
    if (ready.get("service") != SERVICE or ready.get("ready") is not True
            or ready.get("environment") != "production"
            or ready.get("database_backend") != "postgresql"):
        raise PreflightError("production payment service not ready")


def main() -> int:
    origin = os.environ.get("GARCAR_PAYMENTS_URL") or os.environ.get("APP_BASE_URL") or ""
    try:
        verify(origin)
    except (PreflightError, OSError, urllib.error.URLError) as exc:
        print(json.dumps({"result": "BLOCKED", "certified": False,
                          "reason": type(exc).__name__,
                          "scope": "identity_and_readiness_only"}))
        return 1
    print(json.dumps({"result": "HTTP_READINESS_PASS", "certified": False,
                      "service": SERVICE, "scope": "identity_and_readiness_only"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
