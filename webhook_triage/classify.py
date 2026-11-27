"""Deterministic parsing and classification of webhook delivery records.

No network and no LLM here: the same input always gives the same findings,
which is what lets the test-suite and the --dry-run path run offline.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

SIGNATURE_MISMATCH = "signature_mismatch"
RETRY_STORM = "retry_storm"
SCHEMA_DRIFT = "schema_drift"
INVALID_PAYLOAD = "invalid_payload"
HEALTHY = "healthy"

# Order matters: the first matching category becomes the "primary" one.
PRIORITY = [INVALID_PAYLOAD, SIGNATURE_MISMATCH, SCHEMA_DRIFT, RETRY_STORM]

RETRY_STORM_THRESHOLD = 5  # delivery attempts

# "source:event" -> {dotted.path: expected type}
SCHEMAS: dict[str, dict[str, type]] = {
    "stripe:payment_intent.succeeded": {
        "id": str,
        "type": str,
        "created": int,
        "data.object.id": str,
        "data.object.amount": int,
        "data.object.currency": str,
    },
    "github:pull_request": {
        "action": str,
        "number": int,
        "pull_request.id": int,
        "repository.full_name": str,
    },
    "shopify:orders/create": {
        "id": int,
        "total_price": str,
        "currency": str,
        "created_at": str,
        "line_items": list,
        "customer.id": int,
    },
}


@dataclass
class Finding:
    category: str
    detail: str


@dataclass
class PayloadResult:
    file: str
    source: str = "unknown"
    event: str = "unknown"
    status_code: int | None = None
    attempt: int | None = None
    findings: list[Finding] = field(default_factory=list)

    @property
    def categories(self) -> list[str]:
        return [f.category for f in self.findings]

    @property
    def primary(self) -> str:
        for category in PRIORITY:
            if category in self.categories:
                return category
        return HEALTHY


def _lookup(body: Any, dotted: str) -> tuple[bool, Any]:
    node = body
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


def _type_ok(value: Any, expected: type) -> bool:
    if expected is int:  # bool is an int subclass in Python; reject it explicitly
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, expected)


def check_schema(source: str, event: str, body: Any) -> list[str]:
    """Return human-readable drift problems; empty if the body matches or no schema exists."""
    schema = SCHEMAS.get(f"{source}:{event}")
    if schema is None:
        return []
    problems = []
    for path, expected in schema.items():
        present, value = _lookup(body, path)
        if not present:
            problems.append(f"missing field `{path}` (expected {expected.__name__})")
        elif not _type_ok(value, expected):
            problems.append(
                f"`{path}` is {type(value).__name__}, expected {expected.__name__}"
            )
    return problems


def parse_payload(file: str, text: str) -> PayloadResult:
    """Parse one webhook record (JSON text) and classify it."""
    result = PayloadResult(file=file)
    try:
        record = json.loads(text)
    except json.JSONDecodeError as exc:
        result.findings.append(
            Finding(INVALID_PAYLOAD, f"not valid JSON: {exc.msg} (line {exc.lineno})")
        )
        return result
    if not isinstance(record, dict) or "delivery" not in record or "body" not in record:
        result.findings.append(
            Finding(INVALID_PAYLOAD, "record must be an object with `delivery` and `body`")
        )
        return result

    delivery = record["delivery"] if isinstance(record["delivery"], dict) else {}
    result.source = str(record.get("source", "unknown"))
    result.event = str(delivery.get("event", "unknown"))
    result.status_code = delivery.get("status_code")
    result.attempt = delivery.get("attempt")

    status = result.status_code
    response = str(delivery.get("response_body", ""))

    if delivery.get("signature_verified") is False or (
        status in (400, 401, 403) and "signature" in response.lower()
    ):
        result.findings.append(
            Finding(SIGNATURE_MISMATCH, f'HTTP {status}, receiver said: "{response}"')
        )

    for problem in check_schema(result.source, result.event, record["body"]):
        result.findings.append(Finding(SCHEMA_DRIFT, problem))

    failed = not (isinstance(status, int) and 200 <= status < 300)
    if (
        isinstance(result.attempt, int)
        and result.attempt >= RETRY_STORM_THRESHOLD
        and failed
    ):
        result.findings.append(
            Finding(
                RETRY_STORM,
                f"attempt #{result.attempt} still failing with HTTP {status} "
                f"(threshold {RETRY_STORM_THRESHOLD})",
            )
        )
    return result


def classify_all(records: list[tuple[str, str]]) -> list[PayloadResult]:
    """Classify (filename, text) pairs, sorted by filename for stable output."""
    return [parse_payload(name, text) for name, text in sorted(records)]
