# Build a Webhook Incident Triage Agent with mcp-agent

**Title options**

1. Build a Webhook Incident Triage Agent with mcp-agent and the Filesystem MCP Server
2. From Failing Webhooks to a Triage Report: A Practical mcp-agent Tutorial
3. Deterministic Rules, LLM Narrative: Building a Testable Agent with mcp-agent

*Tested with mcp-agent 0.2.6, Python 3.12, Node 24. Full code: the `mcp-agent-webhook-triage` repository.*

---

Webhooks fail in boring, repetitive ways. A signing secret gets rotated and every delivery starts returning 401. A sender changes a field from integer to string and your handler crashes. An endpoint times out and the sender retries the same event nine times. When you are on call, you open a folder of logged deliveries and sort them by hand.

In this tutorial we build an agent that does that sorting. It reads a folder of webhook delivery records through the standard **filesystem MCP server**, classifies each failure as a `signature_mismatch`, `retry_storm` or `schema_drift`, and writes a markdown triage report. It uses **mcp-agent** for the MCP plumbing and the LLM abstraction, and it works with Anthropic or OpenAI through a config switch.

One design choice shapes everything else: **the classification is plain Python, and the LLM only writes the narrative.** Rules are cheap, testable and reproducible, so the project has a `--dry-run` mode that needs no API key, and the test suite runs offline. The LLM does what it is good at: connecting findings into a short story about the likely root cause.

## 1. Install

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

`requirements.txt` contains:

```text
mcp-agent[anthropic,openai]==0.2.6
mcp<2
pytest>=8
```

The `mcp<2` line matters. mcp-agent 0.2.6 imports `mcp.server.fastmcp`, which the 2.x line of the `mcp` package removed, so an unpinned install fails on `import mcp_agent`. You also need Node.js, because the filesystem server is launched with `npx`.

## 2. The data

Each file in `sample_payloads/` is one logged delivery: an envelope with `source`, `delivery` metadata (event name, HTTP status of your endpoint, attempt number, response text, whether your signature check passed), `headers`, and the sender's `body`. All data is fictional. The repo ships 11 files, including one truncated, invalid JSON file. `make_samples.py` regenerates them.

## 3. Classify without an LLM

Open `webhook_triage/classify.py`. The categories and the retry threshold are constants:

```python
SIGNATURE_MISMATCH = "signature_mismatch"
RETRY_STORM = "retry_storm"
SCHEMA_DRIFT = "schema_drift"
INVALID_PAYLOAD = "invalid_payload"
HEALTHY = "healthy"

# Order matters: the first matching category becomes the "primary" one.
PRIORITY = [INVALID_PAYLOAD, SIGNATURE_MISMATCH, SCHEMA_DRIFT, RETRY_STORM]

RETRY_STORM_THRESHOLD = 5  # delivery attempts
```

Schema drift is detected by comparing the body against a per-event schema, expressed as dotted paths and expected types:

```python
SCHEMAS: dict[str, dict[str, type]] = {
    "stripe:payment_intent.succeeded": {
        "id": str,
        "type": str,
        "created": int,
        "data.object.id": str,
        "data.object.amount": int,
        "data.object.currency": str,
    },
```

The checker reports a missing field or a changed type, and it rejects booleans where an integer is expected, because `bool` is a subclass of `int` in Python:

```python
def _type_ok(value: Any, expected: type) -> bool:
    if expected is int:  # bool is an int subclass in Python; reject it explicitly
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, expected)
```

`parse_payload` ties the three checks together. A signature problem is either the explicit flag or a 400/401/403 whose response text mentions a signature. A retry storm is a failing delivery on attempt five or later; a successful late attempt is not a storm.

```python
    if delivery.get("signature_verified") is False or (
        status in (400, 401, 403) and "signature" in response.lower()
    ):
        result.findings.append(
            Finding(SIGNATURE_MISMATCH, f'HTTP {status}, receiver said: "{response}"')
        )
```

One payload can match several categories. `stripe_signature_and_retry.json` is both a signature failure and a retry storm, and `PayloadResult.primary` picks the first match in `PRIORITY`. That matters for triage: fixing the rotated secret is what ends the storm, so the report leads with the signature problem and still lists both findings.

## 4. Configure servers and models

mcp-agent reads `mcp_agent.config.yaml` from the working directory and merges `mcp_agent.secrets.yaml` on top. Ours declares the filesystem server and one default model per provider:

```yaml
execution_engine: asyncio

logger:
  transports: [console]
  level: warning
  progress_display: false

mcp:
  servers:
    # The standard filesystem MCP server. The allowed directories (input and
    # output folders) are appended to `args` at runtime by webhook_triage/agent.py.
    filesystem:
      command: "npx"
      args: ["-y", "@modelcontextprotocol/server-filesystem"]

# Pick the provider with `--provider anthropic|openai`; the model comes from here.
anthropic:
  default_model: claude-sonnet-4-20250514

openai:
  default_model: gpt-4o-mini
```

API keys live in a separate, git-ignored file. Copy `mcp_agent.secrets.yaml.example` and fill in one key:

```yaml
anthropic:
  api_key: "sk-ant-your-key-here"

openai:
  api_key: "sk-your-key-here"
```

The filesystem server only serves directories passed as arguments. We append them at runtime rather than hard-coding paths, which keeps the config portable.

## 5. The mcp-agent app

Everything MCP-related is in `webhook_triage/agent.py`. Start with a small helper. MCP tool calls return a `CallToolResult` made of content blocks, so we join the text blocks and raise if the server flagged an error:

```python
def _text(result) -> str:
    """Join the text blocks of an MCP CallToolResult, raising on tool errors."""
    text = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")
    if result.isError:
        raise RuntimeError(f"MCP tool error: {text}")
    return text
```

Reading the folder is two kinds of tool call on the agent: list the directory, then read each JSON file:

```python
async def read_via_mcp(agent: Agent, input_dir: Path) -> list[tuple[str, str]]:
    """List and read every *.json file via the filesystem MCP server's tools."""
    listing = _text(await agent.call_tool("filesystem_list_directory", {"path": str(input_dir)}))
    names = [
        line.removeprefix("[FILE]").strip()
        for line in listing.splitlines()
        if line.startswith("[FILE]") and line.strip().endswith(".json")
    ]
```

`Agent.call_tool(name, arguments)` is the direct route to a server's tool when you already know which one you need. When you list the agent's tools, mcp-agent exposes them as `<server>_<tool>`, which is why we call `filesystem_list_directory` and `filesystem_read_text_file`. The alternative, which we use for the narrative below, is to give the tools to an LLM and let it decide.

Now the main function. We create an `MCPApp`, enter `app.run()`, extend the server arguments with the allowed folders, and open an `Agent` bound to the `filesystem` server:

```python
    app = MCPApp(name="webhook_triage")
    async with app.run() as running:
        # Tell the filesystem server which folders it may touch.
        fs = running.context.config.mcp.servers["filesystem"]
        fs.args.extend([str(input_dir), str(output_dir)])

        agent = Agent(name="triage", instruction=INSTRUCTION, server_names=["filesystem"])
        async with agent:
            results = classify_all(await read_via_mcp(agent, input_dir))
```

`async with agent` connects to the listed servers on entry and shuts them down on exit. The `INSTRUCTION` is the agent's system prompt, and it tells the model not to invent facts that are not in the findings.

## 6. Attach an LLM, switch provider by flag

In mcp-agent an agent becomes useful to a model through an *augmented LLM*: a wrapper that adds tool calling and history on top of a provider SDK. `agent.attach_llm(...)` takes the class. Because we want the provider to be a command-line choice, we map the name to a class and import lazily, so `--dry-run` never touches a provider SDK:

```python
def _llm_class(provider: str):
    # Imported lazily so that --dry-run never needs provider SDKs configured.
    if provider == "anthropic":
        from mcp_agent.workflows.llm.augmented_llm_anthropic import AnthropicAugmentedLLM

        return AnthropicAugmentedLLM
    if provider == "openai":
        from mcp_agent.workflows.llm.augmented_llm_openai import OpenAIAugmentedLLM

        return OpenAIAugmentedLLM
    raise ValueError(f"unknown provider {provider!r}; use 'anthropic' or 'openai'")
```

Back inside the agent context, the whole LLM step is three lines plus a guard:

```python
            narrative = None
            if not dry_run:
                llm = await agent.attach_llm(_llm_class(provider))
                narrative = await llm.generate_str(message=build_prompt(results))
                if not narrative.strip():  # mcp-agent logs provider errors and returns ""
                    raise RuntimeError(
                        f"The {provider} LLM returned no text; check your API key in "
                        "mcp_agent.secrets.yaml and the log output above."
                    )
```

The guard comes from a real gotcha. With a missing API key, mcp-agent 0.2.6 logs the provider error and `generate_str` returns an empty string instead of raising. Without the guard you would silently get a report with no narrative. The prompt itself contains only the failing payloads' findings, so the model has facts to connect and nothing to invent.

Finally the report goes back out through the same server, using `filesystem_write_file`:

```python
            await agent.call_tool(
                "filesystem_write_file",
                {"path": str(report_path), "content": render_report(results, mode, narrative)},
            )
```

## 7. The offline path

`--dry-run` does everything above except the LLM step, so the report differs only by the missing narrative section and the mode label. For machines without Node there is `--local-io`, which skips MCP entirely and reads the folder with `pathlib`. The CLI refuses `--local-io` without `--dry-run`, because the point of the real run is to exercise MCP.

```bash
python -m webhook_triage --dry-run
```

On the sample folder this prints `Report written to ...reports\triage_report.md`. The first run is slow because `npx` downloads the server. The summary table in the report reads:

```text
| invalid_payload | 1 |
| signature_mismatch | 3 |
| schema_drift | 2 |
| retry_storm | 2 |
| healthy | 3 |
```

Note that `stripe_signature_and_retry.json` counts under `signature_mismatch`, its primary category, not under both.

For a real run, add a key to `mcp_agent.secrets.yaml` and drop the flag:

```bash
python -m webhook_triage --provider anthropic
```

## 8. Test it

The classification tests are table-style and fast. This one pins the retry threshold exactly:

```python
@pytest.mark.parametrize("attempt,expected", [(4, False), (5, True), (12, True)])
def test_retry_storm_threshold(attempt, expected):
    r = parse_payload("x.json", record(status_code=503, attempt=attempt))
    assert (RETRY_STORM in r.categories) is expected
```

Another test walks the whole sample corpus and asserts the primary category of all 11 files, which doubles as documentation of what each sample demonstrates.

The most valuable test runs the real stack. It starts the actual filesystem MCP server and checks that the report matches the one produced without MCP:

```python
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
```

The `chdir` is there because mcp-agent finds `mcp_agent.config.yaml` relative to the working directory. Run everything with:

```bash
python -m pytest
```

The suite has 22 tests and none needs an API key.

## 9. Pitfalls we hit

Three things cost time while building this, and each is worth knowing before you start your own project.

First, the dependency pin described in section 1. The error appears at import time and mentions `mcp.server.fastmcp`, which does not obviously point at a version conflict, so it is easy to chase the wrong cause.

Second, the silent empty string from `generate_str` when credentials are missing. Anything that writes the model's output to disk should check for emptiness first, otherwise a configuration mistake looks like a successful run.

Third, the filesystem server's sandbox. It refuses any path outside the directories it was started with, which is the correct behavior for a tool you hand to a model, but it means the output folder must be added to the arguments alongside the input folder. If a write fails with an "access denied" style message, check the allowed directories printed in the server's startup log before debugging anything else.

A related habit worth keeping: log nothing at `info` level by default. The config sets `level: warning` and turns the progress display off so that the CLI prints one useful line. Raise the level in `mcp_agent.config.yaml` when you need to see tool calls. Quiet defaults, loud failures: the app prints little on success and raises a clear error when something is wrong, which is what you want from a tool that runs unattended.

## 10. Where to take it

- **More sources.** Add an entry to `SCHEMAS`, drop sample files in the folder, and extend the corpus test. No agent code changes.
- **Let the model call tools.** We read files ourselves, so the run is predictable. To let the model browse a larger log directory, call `agent.attach_llm` first and ask it to find the files; mcp-agent then offers the filesystem tools to the model automatically.
- **Add the fetch server.** Declare `mcp-server-fetch` under `mcp.servers` and add `"fetch"` to `server_names` so the agent can pull a sender's public changelog when it sees schema drift.
- **Group by event id.** Count duplicate event ids across files to detect storms that span delivery records.

The pattern is the one to keep: let deterministic code establish facts, let MCP move data in and out, and let the LLM explain. You get an agent you can test, run offline, and trust a little more at three in the morning.
