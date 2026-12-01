# mcp-agent Webhook Incident Triage

An [mcp-agent](https://github.com/lastmile-ai/mcp-agent) app that reads a folder of
webhook delivery records (Stripe / GitHub / Shopify style, all fictional) through the
standard **filesystem MCP server**, classifies every failure, and writes a markdown
triage report.

Failure classes: `signature_mismatch`, `retry_storm`, `schema_drift`, plus
`invalid_payload` (not JSON / wrong envelope) and `healthy`.

Tested with **mcp-agent 0.2.6** (PyPI), Python 3.12, Node 24 (for `npx`).

## How it works

```mermaid
flowchart LR
    A[sample_payloads/*.json] -->|filesystem_read_text_file| B(mcp-agent Agent<br/>server_names=filesystem)
    B --> C[classify.py<br/>deterministic rules]
    C -->|--dry-run| E[report.py]
    C -->|default| D[AugmentedLLM<br/>Anthropic or OpenAI<br/>incident narrative]
    D --> E
    E -->|filesystem_write_file| F[reports/triage_report.md]
```

Classification is deterministic Python (so it is testable and cheap). The LLM is only
used to write a short root-cause narrative on top of the findings. `--dry-run` skips it.

## Setup

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Node.js is required for the filesystem server (`npx -y @modelcontextprotocol/server-filesystem`).

> `requirements.txt` pins `mcp<2`: mcp-agent 0.2.6 imports `mcp.server.fastmcp`, which
> mcp 2.x removed. Without the pin `import mcp_agent` fails.

## Run

Offline, no API key (still goes through the real filesystem MCP server):

```bash
python -m webhook_triage --dry-run
```

No Node available? Read the files directly:

```bash
python -m webhook_triage --dry-run --local-io
```

With an LLM:

```bash
cp mcp_agent.secrets.yaml.example mcp_agent.secrets.yaml   # add ONE key
python -m webhook_triage --provider anthropic              # or: --provider openai
```

Models are set in `mcp_agent.config.yaml` (`anthropic.default_model`, `openai.default_model`).
Output lands in `reports/triage_report.md`.

## Test

```bash
python -m pytest
```

22 tests: parsing and classification, report rendering, a dry-run end to end without
MCP, and a dry-run end to end through the real filesystem MCP server (skipped when
`npx` is missing; asserts identical output to the no-MCP run).

## Layout

| Path | Purpose |
|---|---|
| `webhook_triage/classify.py` | parsing, schema checks, classification |
| `webhook_triage/report.py` | markdown rendering |
| `webhook_triage/agent.py` | the mcp-agent app (MCP I/O, LLM attach) |
| `mcp_agent.config.yaml` | servers, models (no secrets) |
| `mcp_agent.secrets.yaml.example` | API key template |
| `sample_payloads/` | 11 fictional records (`make_samples.py` regenerates them) |

## Related

- Free in-browser tool for inspecting webhook payloads: [Webhook JSON Workbench](https://quietstack-labs.github.io/webhook-json-workbench/)
- More MCP automation templates (paid): [MCP Support & Quote Starter Kit ($49)](https://quietstacklabs.gumroad.com/l/mcp-support-quote-starter) · [MCP Support & Quote Starter Kit](https://quietstacklabs.gumroad.com/l/mcp-support-quote-starter)

## License

MIT
