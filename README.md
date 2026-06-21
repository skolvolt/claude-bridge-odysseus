# claude-bridge-odysseus

An OpenAI-compatible HTTP bridge that lets [Odysseus](https://github.com/odysseus-ai/odysseus) (or any OpenAI-API-compatible chat UI) use the **Claude Code CLI** as a local model endpoint — no API key required, just your existing Claude CLI OAuth session.

## How it works

`claude_bridge.py` is a tiny FastAPI app that:
- Exposes `/v1/models` and `/v1/chat/completions` on `http://localhost:9000`
- Translates incoming OpenAI-format requests into `claude --print --output-format stream-json` subprocess calls
- Streams token chunks back as Server-Sent Events so Odysseus sees it as a normal streaming model

Because it shells out to the Claude CLI, it inherits your existing `~/.claude/.credentials.json` OAuth session — the same auth that powers your `claude` terminal sessions. No `ANTHROPIC_API_KEY` needed.

## Requirements

- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) installed and authenticated (`claude --version` should work)
- Python 3.10+
- `fastapi` and `uvicorn` (already in the Odysseus venv, or `pip install fastapi uvicorn`)

## Quick start

```bash
# From your Odysseus directory (uses the Odysseus venv):
python claude_bridge.py
# Bridge now running on http://127.0.0.1:9000
```

Then in Odysseus → Settings → Models, add a custom endpoint:
- **Base URL:** `http://127.0.0.1:9000/v1`
- **Model ID:** `claude-code`
- **API Key:** *(leave blank or put any placeholder)*

## Run as a systemd user service (auto-start on login)

```bash
# Copy the service file
cp claude-bridge.service ~/.config/systemd/user/

# Edit WorkingDirectory and ExecStart to match your paths
nano ~/.config/systemd/user/claude-bridge.service

# Enable and start
systemctl --user daemon-reload
systemctl --user enable --now claude-bridge
systemctl --user status claude-bridge
```

The service is configured to start before `odysseus.service` so the bridge is ready when Odysseus comes up.

## Configuration

Edit the constants at the top of `claude_bridge.py`:

| Variable | Default | Description |
|---|---|---|
| `CLAUDE_BIN` | `~/.local/bin/claude` | Path to the claude CLI binary |
| `WORK_DIR` | `/home/theroachhouse` | Working directory for claude subprocess (tool access is rooted here) |
| `PERMISSION_FLAGS` | `["--dangerously-skip-permissions"]` | Flags passed to every claude invocation. Replace with `["--allowedTools", "Read Glob Grep"]` to restrict tool access. |

## Security note

`--dangerously-skip-permissions` gives Claude Code full tool access with no prompts. This is intentional for a local AI workspace where you're the only user, but dial it back to an allowlist if you're running this on a shared machine.

## License

MIT
