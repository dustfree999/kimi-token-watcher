# Kimi Code Token Watcher

[![CI](https://github.com/dustfree999/kimi-token-watcher/actions/workflows/ci.yml/badge.svg)](https://github.com/dustfree999/kimi-token-watcher/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/dustfree999/kimi-token-watcher)](https://github.com/dustfree999/kimi-token-watcher/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[简体中文](README.md) | **English**

> **Unofficial community project**: Not affiliated with Moonshot AI / Kimi. All usage data stays on your machine and is never uploaded.

A zero-dependency, local-first token usage and cost dashboard for **Kimi Code CLI** (with optional multi-source tracking for **ZCode**, **DSH**, and **Copilot (OAI)**). A lightweight Python 3.10+ backend incrementally tails `~/.kimi-code/sessions/**/agents/*/wire.jsonl`, aggregates `usage.record` / `llm.request` / `turn.ended` events into a local SQLite database (`data.db`), and serves a vanilla JavaScript SPA on `127.0.0.1:8787`.

**100% local by default**: binds strictly to `127.0.0.1:8787`, no telemetry, no account required. The only outbound request is the manual **Sync Online Catalog** button in Settings (fetches public pricing data from `models.dev` on user click).

## Features

- **7 Dedicated Views**: Overview, Live Events, Model Analytics, Session Analytics, History (90-day retention), Cost Analytics, and Settings
- **Multi-Source Support with Strict Isolation**: Track **Kimi Code** alongside **ZCode** (`~/.zcode` SQLite), **DSH** (`~/.dsh/sessions` zstd JSONL, including v4), and **Copilot (OAI)** (`oai-compatible-copilot` VS Code plugin logs). External sources are stored in isolated `by_source` slots so Kimi quota totals are never polluted; switch between **All** or any individual source in the top bar
- **Live Event Stream**: Refreshes every 2 seconds with server-side pagination (10 / 20 / 50 per page), main/sub-agent & model filters, and expandable prompt/response previews
- **Failure Tracking**: Captures failed `turn.ended` turns with error codes and messages, searchable in Model Details
- **Cost Estimation & Built-in Pricing Catalog**: Global defaults + per-model overrides (CNY / 1M tokens), built-in `models.dev` catalog with cache-write pricing and segment-aware model matching; manual user overrides always win
- **Time Range Filtering**: Today / 7 Days / 30 Days / Custom date range (up to 366 days), synced across all views
- **5 Built-in UI Themes**: Dark (default), Light, Warm Minimal, Tactical Terminal, and Night Glass — charts and badges adapt automatically via CSS variables
- **Alerts & CSV Export**: Daily spend / failure threshold notifications (30-minute cooldown), auto-expiring dismissible collector alerts (24h TTL), and one-click UTF-8 BOM CSV export (daily / by-model)

## Screenshots

| View | Description |
|---|---|
| ![Overview](docs/screenshots/overview.png) | Overview: KPIs, hourly/daily trend, model breakdown, and top sessions |
| ![Models](docs/screenshots/models.png) | Model Analytics: per-model usage, cost, and failed calls |
| ![Cost](docs/screenshots/cost.png) | Cost Analytics: cost trends and model spend share |
| ![History](docs/screenshots/history.png) | History: 90-day daily trends and breakdown table |

## Quick Start

### Option 1: Download Release (Recommended)

Download the latest `kimi-token-watcher-vX.Y.Z.zip` from [GitHub Releases](https://github.com/dustfree999/kimi-token-watcher/releases), extract it, and run:

- **Windows**: Double-click `启动.bat` (binds port first, then opens your browser automatically), or run:
  ```bash
  python server.py --open
  ```
- **macOS / Linux**:
  ```bash
  python3 server.py --open
  ```
- Open **http://127.0.0.1:8787** in your browser.

### Option 2: Run from Source

```bash
git clone https://github.com/dustfree999/kimi-token-watcher.git
cd kimi-token-watcher
python3 server.py --open
```

**Requirements**: Python **3.10+** standard library only (`http.server`, `sqlite3`, `threading`).
**Optional**:
- `pip install zstandard` if you want to collect **DSH** `.jsonl.zstd` logs
- Set `"oaicopilot.logLevel": "info"` (or higher) in VS Code to collect **Copilot (OAI)** logs
- Missing optional sources are skipped gracefully without affecting Kimi Code or ZCode.

### Try Demo Mode (No Kimi Data Needed)

```bash
python tests/gen_demo.py demo_sessions
python server.py --dir demo_sessions --open
```

## Architecture

| Module | Responsibility |
|---|---|
| `server.py` | CLI entry point, `ThreadingHTTPServer`, `/api/usage`, `/api/events`, and same-origin `POST /api/open` |
| `state.py` | Shared state (`STATE` / `LOCK` / `DIRTY` / `SEEN_*`) and dirty-checked WAL SQLite persistence (`data.db`) |
| `aggregate.py` | Daily/hourly/model/session/scope aggregation and isolated `by_source` slots |
| `collector.py` | Incremental `wire.jsonl` scanner (2s poll), 3-layer deduplication, boot replay, and unified 30s persistence loop |
| `collector_zcode.py` | Incremental ZCode SQLite (`model_usage`) collector with rowid reset guard |
| `collector_dsh.py` | Streaming DSH zstd JSONL collector (`session*.jsonl.zstd`) |
| `collector_oai.py` | Incremental VS Code `oai-compatible-copilot` log collector |

The frontend is a build-free vanilla JS SPA: `index.html` + `js/` (`utils.js`, `data.js`, `pricing-catalog.js`, `render.js`, `charts.js`, `views.js`, `main.js`) + `css/`.

Database schema, deduplication lifecycle, and query examples are documented in [docs/DATABASE.md](docs/DATABASE.md) (Chinese).

## CLI Flags & HTTP API

| Flag | Description | Default |
|---|---|---|
| `--port` | Local listen port | `8787` |
| `--dir` | Kimi Code sessions root | `~/.kimi-code/sessions` |
| `--zcode-db` | ZCode SQLite database path | `~/.zcode/cli/db/db.sqlite` |
| `--dsh-dir` | DSH sessions directory | `~/.dsh/sessions` |
| `--oai-dir` | Copilot (OAI) log directory | `~/.copilot/oaicopilot/logs` |
| `--open` | Open default browser once the server is listening | Off (enabled in `启动.bat`) |

| Endpoint | Description |
|---|---|
| `GET /` | Dashboard UI (`index.html`) |
| `GET /api/usage` | Aggregated JSON payload (`days`, `week`, `month`, `recent`, `fails`, `rates`, `prices`, `sources`) |
| `GET /api/events` | Server-paginated event stream (`?from&to&source&scope&model&page&size`) |
| `POST /api/open` | Open the active data directory in the OS file manager (Windows / macOS / Linux; requires same-origin + `X-Kimi-Watcher: 1` header) |

## Development & Tests

Run the automated regression suite (all Python tests isolate `state.DB_FILE` to a temp directory and never touch `data.db`):

```bash
python -B -X utf8 tests/verify_fixes.py
python -B -X utf8 tests/verify_oai.py
python -B -X utf8 tests/verify_error_lifecycle.py
python -B -X utf8 tests/verify_zcode_replay.py
python -B -X utf8 tests/verify_stability.py
node tests/verify_pricing.mjs
```

Optional Playwright E2E smoke test:

```bash
python tests/gen_demo.py demo_sessions
python server.py --port 8799 --dir demo_sessions
node tests/e2e.mjs http://127.0.0.1:8799
```

## Notes & Disclaimer

- **Internal log formats**: `wire.jsonl` and third-party CLI logs are internal formats and may change across upstream releases.
- **Estimated cost**: Cost figures are local estimates based on public pricing tables and do not represent official billing.
- **Local-only**: No usage data leaves your machine.

## License

[MIT](LICENSE) © 白泽

See [README.md](README.md#更新日志) for the full version changelog (`v1.0.0` – `v1.2.1`).
