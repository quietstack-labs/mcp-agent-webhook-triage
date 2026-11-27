"""CLI: python -m webhook_triage --input sample_payloads --output reports --dry-run"""
from __future__ import annotations

import argparse
from pathlib import Path

from .agent import run_sync


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="webhook_triage", description=__doc__)
    p.add_argument("--input", type=Path, default=Path("sample_payloads"))
    p.add_argument("--output", type=Path, default=Path("reports"))
    p.add_argument("--provider", choices=["anthropic", "openai"], default="anthropic")
    p.add_argument("--dry-run", action="store_true", help="rule-based only, no LLM / API key")
    p.add_argument(
        "--local-io",
        action="store_true",
        help="with --dry-run: read files directly instead of via the filesystem MCP server",
    )
    args = p.parse_args(argv)
    if args.local_io and not args.dry_run:
        p.error("--local-io is only valid together with --dry-run")
    path = run_sync(
        args.input,
        args.output,
        dry_run=args.dry_run,
        provider=args.provider,
        local_io=args.local_io,
    )
    print(f"Report written to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
