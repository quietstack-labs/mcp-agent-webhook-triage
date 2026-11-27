import shutil
from pathlib import Path

import pytest

from webhook_triage.__main__ import main
from webhook_triage.agent import build_prompt
from webhook_triage.classify import classify_all
from webhook_triage.report import render_report

ROOT = Path(__file__).parent.parent
SAMPLES = ROOT / "sample_payloads"


def results():
    return classify_all([(p.name, p.read_text(encoding="utf-8")) for p in SAMPLES.glob("*.json")])


def test_render_report_counts():
    text = render_report(results(), "dry-run")
    assert "Payloads analysed: **11**" in text
    for row in ["| invalid_payload | 1 |", "| signature_mismatch | 3 |",
                "| schema_drift | 2 |", "| retry_storm | 2 |", "| healthy | 3 |"]:
        assert row in text
    assert "Analyst narrative" not in text


def test_render_report_includes_narrative():
    assert "Analyst narrative" in render_report(results(), "llm", "Secrets rotated.")


def test_build_prompt_lists_only_failures():
    prompt = build_prompt(results())
    assert "stripe_schema_drift.json" in prompt and "github_ok.json" not in prompt


def test_dry_run_end_to_end_local_io(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    assert main(["--input", str(SAMPLES), "--output", str(tmp_path), "--dry-run", "--local-io"]) == 0
    report = (tmp_path / "triage_report.md").read_text(encoding="utf-8")
    assert report.startswith("# Webhook Incident Triage Report")
    assert "### stripe_signature_and_retry.json" in report
    assert "`dry-run (rule-based, no LLM)`" in report


def test_local_io_requires_dry_run():
    with pytest.raises(SystemExit):
        main(["--local-io"])


@pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node.js/npx")
def test_dry_run_end_to_end_through_filesystem_mcp_server(tmp_path, monkeypatch):
    """Real mcp-agent app + real @modelcontextprotocol/server-filesystem, still no LLM."""
    monkeypatch.chdir(ROOT)
    out_mcp, out_local = tmp_path / "mcp", tmp_path / "local"
    assert main(["--input", str(SAMPLES), "--output", str(out_mcp), "--dry-run"]) == 0
    assert main(["--input", str(SAMPLES), "--output", str(out_local), "--dry-run", "--local-io"]) == 0
    assert (out_mcp / "triage_report.md").read_text(encoding="utf-8") == (
        out_local / "triage_report.md"
    ).read_text(encoding="utf-8")
