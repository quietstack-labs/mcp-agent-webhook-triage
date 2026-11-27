"""Render classification results as a markdown triage report."""
from __future__ import annotations

from collections import Counter

from .classify import (
    HEALTHY,
    INVALID_PAYLOAD,
    PRIORITY,
    RETRY_STORM,
    SCHEMA_DRIFT,
    SIGNATURE_MISMATCH,
    PayloadResult,
)

RECOMMENDATIONS = {
    SIGNATURE_MISMATCH: "Check the signing secret for this endpoint (was it rotated?) and verify "
    "the signature against the raw request body, not re-serialized JSON.",
    SCHEMA_DRIFT: "Compare the sender's changelog with your parser. Make the handler tolerant of "
    "the changed field, then update the schema in `webhook_triage/classify.py`.",
    RETRY_STORM: "Return 2xx quickly and process asynchronously; make the handler idempotent so "
    "the sender's retries are harmless, and check upstream health.",
    INVALID_PAYLOAD: "Inspect the raw log line; the body was truncated or is not the expected "
    "envelope. Check proxy body-size limits.",
}


def render_report(
    results: list[PayloadResult], mode: str, narrative: str | None = None
) -> str:
    counts = Counter(r.primary for r in results)
    lines = [
        "# Webhook Incident Triage Report",
        "",
        f"- Payloads analysed: **{len(results)}**",
        f"- Mode: `{mode}`",
        "",
        "## Summary",
        "",
        "| Category | Payloads |",
        "|---|---|",
    ]
    for category in PRIORITY + [HEALTHY]:
        lines.append(f"| {category} | {counts.get(category, 0)} |")

    lines += [
        "",
        "## Payloads",
        "",
        "| File | Source | Event | HTTP | Attempt | Primary |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        status = r.status_code if r.status_code is not None else "-"
        attempt = r.attempt if r.attempt is not None else "-"
        lines.append(
            f"| {r.file} | {r.source} | {r.event} | {status} | {attempt} | {r.primary} |"
        )

    lines += ["", "## Findings", ""]
    unhealthy = [r for r in results if r.primary != HEALTHY]
    if not unhealthy:
        lines.append("No failures detected.")
    for r in unhealthy:
        lines.append(f"### {r.file}")
        lines.append("")
        for f in r.findings:
            lines.append(f"- **{f.category}**: {f.detail}")
        lines.append(f"- Suggested fix: {RECOMMENDATIONS[r.primary]}")
        lines.append("")

    if narrative:
        lines += ["## Analyst narrative (LLM)", "", narrative.strip(), ""]
    return "\n".join(lines).rstrip() + "\n"
