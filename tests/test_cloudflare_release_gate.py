"""Offline checks for the production Cloudflare queue/D1 release gate."""
import copy
import tomllib
from pathlib import Path

from scripts.check_cloudflare_fulfillment_gate import validate

CONFIG = Path(__file__).parents[1] / "wrangler.toml"

VALID = {
    "d1_databases": [
        {"binding": "DB", "database_name": "garcar-payments-db",
         "database_id": "0123456789abcdef0123456789abcdef"}
    ],
    "queues": {
        "producers": [{"queue": "stripe-events", "binding": "STRIPE_QUEUE"}],
        "consumers": [{
            "queue": "stripe-events", "max_retries": 5,
            "dead_letter_queue": "stripe-events-dlq"
        }]
    }
}


def test_valid_static_configuration_passes_without_provider_calls():
    assert validate(copy.deepcopy(VALID)) == []


def test_current_unbound_d1_configuration_blocks_live_deploy():
    with CONFIG.open("rb") as stream:
        current = tomllib.load(stream)
    assert any("D1 DB binding" in reason for reason in validate(current))


def test_placeholder_database_id_fails_closed():
    conf = copy.deepcopy(VALID)
    conf["d1_databases"][0]["database_id"] = "PASTE_REAL_ID_HERE"
    assert any("D1 DB binding" in reason for reason in validate(conf))


def test_wrong_d1_binding_fails_closed():
    conf = copy.deepcopy(VALID)
    conf["d1_databases"][0]["binding"] = "OTHER_DB"
    assert validate(conf)


def test_missing_producer_binding_fails_closed():
    conf = copy.deepcopy(VALID)
    conf["queues"]["producers"] = []
    assert any("producer" in reason for reason in validate(conf))


def test_missing_dlq_fails_closed():
    conf = copy.deepcopy(VALID)
    conf["queues"]["consumers"][0]["dead_letter_queue"] = ""
    assert any("DLQ" in reason for reason in validate(conf))


def test_insufficient_queue_retries_fails_closed():
    conf = copy.deepcopy(VALID)
    conf["queues"]["consumers"][0]["max_retries"] = 0
    assert any("retries" in reason for reason in validate(conf))
