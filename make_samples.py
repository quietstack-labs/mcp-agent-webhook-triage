"""One-off generator for the fictional sample payloads (kept so the data is reproducible)."""
import json
from pathlib import Path

out = Path(__file__).parent / "sample_payloads"
out.mkdir(exist_ok=True)


def stripe_body(amount=4200, **over):
    body = {
        "id": "evt_1Qfict0001",
        "type": "payment_intent.succeeded",
        "created": 1764201600,
        "data": {"object": {"id": "pi_fict_001", "amount": amount, "currency": "usd"}},
    }
    body.update(over)
    return body


def github_body():
    return {
        "action": "opened",
        "number": 42,
        "pull_request": {"id": 900001, "title": "Fix typo in docs"},
        "repository": {"full_name": "example-org/fictional-repo"},
    }


def shopify_body():
    return {
        "id": 820001,
        "total_price": "59.90",
        "currency": "EUR",
        "created_at": "2025-11-27T09:15:00Z",
        "line_items": [{"sku": "MUG-01", "quantity": 2}],
        "customer": {"id": 77001},
    }


def delivery(event, status, attempt=1, response="ok", verified=True, ts="2025-11-27T09:15:02Z"):
    return {
        "event": event,
        "received_at": ts,
        "attempt": attempt,
        "status_code": status,
        "response_body": response,
        "signature_verified": verified,
    }


files = {
    "stripe_ok.json": {
        "source": "stripe",
        "delivery": delivery("payment_intent.succeeded", 200),
        "headers": {"Stripe-Signature": "t=1764201600,v1=fictional"},
        "body": stripe_body(),
    },
    "stripe_signature_mismatch.json": {
        "source": "stripe",
        "delivery": delivery(
            "payment_intent.succeeded", 400, 1,
            "No signatures found matching the expected signature for payload", False),
        "headers": {"Stripe-Signature": "t=1764201600,v1=deadbeef"},
        "body": stripe_body(id="evt_1Qfict0002"),
    },
    "stripe_schema_drift.json": {
        "source": "stripe",
        "delivery": delivery("payment_intent.succeeded", 500, 2, "TypeError: amount must be int"),
        "headers": {"Stripe-Signature": "t=1764201600,v1=fictional"},
        "body": stripe_body(amount="4200", id="evt_1Qfict0003"),
    },
    "stripe_signature_and_retry.json": {
        "source": "stripe",
        "delivery": delivery(
            "payment_intent.succeeded", 400, 6,
            "Webhook signature verification failed (secret rotated?)", False),
        "headers": {"Stripe-Signature": "t=1764201600,v1=stale"},
        "body": stripe_body(id="evt_1Qfict0004"),
    },
    "github_ok.json": {
        "source": "github",
        "delivery": delivery("pull_request", 200),
        "headers": {"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=fictional"},
        "body": github_body(),
    },
    "github_signature_mismatch.json": {
        "source": "github",
        "delivery": delivery("pull_request", 401, 1, "invalid X-Hub-Signature-256", False),
        "headers": {"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=wrong"},
        "body": github_body(),
    },
    "github_retry_storm.json": {
        "source": "github",
        "delivery": delivery("pull_request", 503, 7, "upstream connect error or disconnect/reset"),
        "headers": {"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=fictional"},
        "body": github_body(),
    },
    "shopify_ok.json": {
        "source": "shopify",
        "delivery": delivery("orders/create", 200),
        "headers": {"X-Shopify-Topic": "orders/create", "X-Shopify-Hmac-Sha256": "fictional=="},
        "body": shopify_body(),
    },
    "shopify_schema_drift.json": {
        "source": "shopify",
        "delivery": delivery("orders/create", 422, 3, "customer is required"),
        "headers": {"X-Shopify-Topic": "orders/create", "X-Shopify-Hmac-Sha256": "fictional=="},
        "body": {k: v for k, v in shopify_body().items() if k != "customer"}
        | {"total_price": 59.9},
    },
    "shopify_retry_storm.json": {
        "source": "shopify",
        "delivery": delivery("orders/create", 504, 9, "gateway timeout after 5000ms"),
        "headers": {"X-Shopify-Topic": "orders/create", "X-Shopify-Hmac-Sha256": "fictional=="},
        "body": shopify_body(),
    },
}

for name, payload in files.items():
    (out / name).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

# A truncated payload that is not valid JSON at all.
(out / "broken_truncated.json").write_text(
    '{"source": "stripe", "delivery": {"event": "payment_intent.succeeded", "status_code": 500,\n',
    encoding="utf-8",
)
print(f"wrote {len(files) + 1} files to {out}")
