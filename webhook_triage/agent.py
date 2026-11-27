"""The mcp-agent app: reads payloads through the filesystem MCP server,
classifies them, optionally asks an LLM for a narrative, writes the report.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from mcp_agent.agents.agent import Agent
from mcp_agent.app import MCPApp

from .classify import PayloadResult, classify_all
from .report import render_report

REPORT_NAME = "triage_report.md"

INSTRUCTION = (
    "You are an on-call engineer triaging failed webhook deliveries. "
    "You are given structured findings produced by deterministic checks. "
    "Do not invent facts that are not in the findings."
)


def _text(result) -> str:
    """Join the text blocks of an MCP CallToolResult, raising on tool errors."""
    text = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")
    if result.isError:
        raise RuntimeError(f"MCP tool error: {text}")
    return text


def build_prompt(results: list[PayloadResult]) -> str:
    lines = ["Findings (one block per failing payload):"]
    for r in results:
        if r.findings:
            joined = "; ".join(f"{f.category}: {f.detail}" for f in r.findings)
            lines.append(f"- {r.file} [{r.source}/{r.event}] -> {joined}")
    lines.append(
        "\nWrite a short incident narrative (max 150 words): what is most likely "
        "going wrong, which failures share a root cause, and what to fix first. "
        "Use plain markdown, no headings."
    )
    return "\n".join(lines)


def read_local(input_dir: Path) -> list[tuple[str, str]]:
    """Plain-disk fallback used by --local-io (no Node/npx required)."""
    return [(p.name, p.read_text(encoding="utf-8")) for p in sorted(input_dir.glob("*.json"))]


async def read_via_mcp(agent: Agent, input_dir: Path) -> list[tuple[str, str]]:
    """List and read every *.json file via the filesystem MCP server's tools."""
    listing = _text(await agent.call_tool("filesystem_list_directory", {"path": str(input_dir)}))
    names = [
        line.removeprefix("[FILE]").strip()
        for line in listing.splitlines()
        if line.startswith("[FILE]") and line.strip().endswith(".json")
    ]
    records = []
    for name in sorted(names):
        path = str(input_dir / name)
        records.append((name, _text(await agent.call_tool("filesystem_read_text_file", {"path": path}))))
    return records


def _llm_class(provider: str):
    # Imported lazily so that --dry-run never needs provider SDKs configured.
    if provider == "anthropic":
        from mcp_agent.workflows.llm.augmented_llm_anthropic import AnthropicAugmentedLLM

        return AnthropicAugmentedLLM
    if provider == "openai":
        from mcp_agent.workflows.llm.augmented_llm_openai import OpenAIAugmentedLLM

        return OpenAIAugmentedLLM
    raise ValueError(f"unknown provider {provider!r}; use 'anthropic' or 'openai'")


async def run_triage(
    input_dir: Path,
    output_dir: Path,
    *,
    dry_run: bool = False,
    provider: str = "anthropic",
    local_io: bool = False,
) -> Path:
    """Run the full pipeline and return the path of the written report."""
    input_dir = input_dir.resolve()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / REPORT_NAME
    mode = "dry-run (rule-based, no LLM)" if dry_run else f"llm ({provider})"

    if dry_run and local_io:  # fully offline, no MCP server at all
        report_path.write_text(
            render_report(classify_all(read_local(input_dir)), mode), encoding="utf-8"
        )
        return report_path

    app = MCPApp(name="webhook_triage")
    async with app.run() as running:
        # Tell the filesystem server which folders it may touch.
        fs = running.context.config.mcp.servers["filesystem"]
        fs.args.extend([str(input_dir), str(output_dir)])

        agent = Agent(name="triage", instruction=INSTRUCTION, server_names=["filesystem"])
        async with agent:
            results = classify_all(await read_via_mcp(agent, input_dir))
            narrative = None
            if not dry_run:
                llm = await agent.attach_llm(_llm_class(provider))
                narrative = await llm.generate_str(message=build_prompt(results))
                if not narrative.strip():  # mcp-agent logs provider errors and returns ""
                    raise RuntimeError(
                        f"The {provider} LLM returned no text; check your API key in "
                        "mcp_agent.secrets.yaml and the log output above."
                    )
            await agent.call_tool(
                "filesystem_write_file",
                {"path": str(report_path), "content": render_report(results, mode, narrative)},
            )
    return report_path


def run_sync(*args, **kwargs) -> Path:
    return asyncio.run(run_triage(*args, **kwargs))
