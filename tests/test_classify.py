import json
from pathlib import Path

import pytest

from webhook_triage.classify import (
    HEALTHY,
    INVALID_PAYLOAD,
    RETRY_STORM,
    SCHEMA_DRIFT,
    SIGNATURE_MISMATCH,
    check_schema,
    classify_all,
    parse_payload,
)

SAMPLES = Path(__file__).parent.parent / "sample_payloads"


def record(**delivery):
    base = {"event": "pull_request", "status_code": 200, "attempt": 1,
            "response_body": "ok", "signature_verified": True}
    base.update(delivery)
    body = {"action": "opened", "number": 1, "pull_request": {"id": 1},
            "repository": {"full_name": "a/b"}}
    return json.dumps({"source": "github", "delivery": base, "body": body})


def test_healthy_payload():
    r = parse_payload("ok.json", record())
    assert r.primary == HEALTHY and r.findings == []
    assert (r.source, r.event, r.status_code, r.attempt) == ("github", "pull_request", 200, 1)


def test_signature_flag_detected():
    r = parse_payload("x.json", record(signature_verified=False, status_code=401))
    assert r.primary == SIGNATURE_MISMATCH


def test_signature_detected_from_response_text():
    r = parse_payload("x.json", record(status_code=403, response_body="Bad Signature"))
    assert SIGNATURE_MISMATCH in r.categories


def test_400_without_signature_text_is_not_signature_mismatch():
    r = parse_payload("x.json", record(status_code=400, response_body="bad request"))
    assert SIGNATURE_MISMATCH not in r.categories


@pytest.mark.parametrize("attempt,expected", [(4, False), (5, True), (12, True)])
def test_retry_storm_threshold(attempt, expected):
    r = parse_payload("x.json", record(status_code=503, attempt=attempt))
    assert (RETRY_STORM in r.categories) is expected


def test_successful_late_attempt_is_not_a_storm():
    r = parse_payload("x.json", record(status_code=200, attempt=8))
    assert r.primary == HEALTHY


def test_schema_drift_missing_and_wrong_type():
    body = {"id": "evt", "type": "t", "created": 1,
            "data": {"object": {"id": "pi", "amount": "4200"}}}
    problems = check_schema("stripe", "payment_intent.succeeded", body)
    assert any("amount" in p and "str" in p for p in problems)
    assert any("currency" in p and "missing" in p for p in problems)


def test_bool_is_not_accepted_as_int():
    body = {"action": "x", "number": True, "pull_request": {"id": 1},
            "repository": {"full_name": "a/b"}}
    assert check_schema("github", "pull_request", body) == ["`number` is bool, expected int"]


def test_unknown_event_has_no_schema_check():
    assert check_schema("acme", "thing.happened", {"anything": 1}) == []


def test_invalid_json():
    r = parse_payload("bad.json", '{"source": "stripe",')
    assert r.primary == INVALID_PAYLOAD


def test_missing_envelope_is_invalid():
    assert parse_payload("x.json", "[1, 2]").primary == INVALID_PAYLOAD
    assert parse_payload("x.json", '{"source": "x"}').primary == INVALID_PAYLOAD


def test_priority_signature_beats_retry_storm():
    r = parse_payload("x.json", record(signature_verified=False, status_code=400, attempt=6))
    assert set(r.categories) == {SIGNATURE_MISMATCH, RETRY_STORM}
    assert r.primary == SIGNATURE_MISMATCH


def test_sample_corpus_expected_categories():
    records = [(p.name, p.read_text(encoding="utf-8")) for p in SAMPLES.glob("*.json")]
    got = {r.file: r.primary for r in classify_all(records)}
    assert got == {
        "broken_truncated.json": INVALID_PAYLOAD,
        "github_ok.json": HEALTHY,
        "github_retry_storm.json": RETRY_STORM,
        "github_signature_mismatch.json": SIGNATURE_MISMATCH,
        "shopify_ok.json": HEALTHY,
        "shopify_retry_storm.json": RETRY_STORM,
        "shopify_schema_drift.json": SCHEMA_DRIFT,
        "stripe_ok.json": HEALTHY,
        "stripe_schema_drift.json": SCHEMA_DRIFT,
        "stripe_signature_and_retry.json": SIGNATURE_MISMATCH,
        "stripe_signature_mismatch.json": SIGNATURE_MISMATCH,
    }


def test_classify_all_is_sorted():
    names = [r.file for r in classify_all([("b.json", "{"), ("a.json", "{")])]
    assert names == ["a.json", "b.json"]
