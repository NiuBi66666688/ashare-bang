# AShareBang (A股帮)

[![CI](https://github.com/NiuBi66666688/ashare-bang/actions/workflows/ci.yml/badge.svg)](https://github.com/NiuBi66666688/ashare-bang/actions/workflows/ci.yml)

**A local-first AI agent for the Chinese A-share market.** Twenty domain tools sit on a local engine; the model decides which tool to call and how to explain the result, but never produces a number itself. Order placement is gated by A0–A4 authorisation levels. Quotes, screening, portfolios, diagnostics, backtesting, a strategy marketplace and paper trading live in one Windows application, with every byte of your data staying on your own machine.

[中文](README.md) · [Download](../../releases/latest) · [Setup](SETUP.md) · [Release notes](RELEASE_NOTES.md)

![AShareBang main window](assets/screenshots/dashboard.png)

First launch puts the optional setup at the top. All three steps can be skipped: bring your own model API, your own data source, your own broker. Quotes, screening, portfolios and backtesting work without configuring anything.

---

## Two ways in, one engine

| Mode | Fits | What happens |
|---|---|---|
| Panels | When you know what you want | Seven tabs, direct manipulation, the model is never involved |
| Chat | When you would rather describe it | Plain language in, the agent calls one of 20 MCP tools |

Both routes hit the same local engine, so the numbers are identical — the model takes no part in any calculation. It only decides which tool to call and how to present the result.

This is not a chat box bolted onto a desktop app: the agent can read your portfolio, run a backtest, screen by your strategy and fire conditional alerts. When an action would place an order, the A0–A4 authorisation level decides how far it may go.

## What it does

| Module | Description |
|---|---|
| Daily board | Ranking by change, turnover and turnover rate, refreshed every 60 seconds |
| Strategy screening | Filter by strategy, excluding limit-up and near-limit-up names that cannot actually be bought |
| Portfolio | Live market value, unrealised and realised P&L, cost basis and stop-loss levels |
| Stock diagnostics | Moving averages, MACD, volume-price structure and stop levels, computed from the live price rather than the previous close |
| Strategies | Built-in demo strategy, imported strategy packs, licence-token validation |
| Alerts | Conditional orders on price, change and indicator triggers, scheduled locally |
| Data sources | Multi-source health view with automatic degradation when a source fails |

---

## Screenshots

### Strategies and marketplace

![Strategy page](assets/screenshots/strategy.png)

Built-in strategies, third-party packs from the marketplace and your own strategy notes (YAML contract plus Markdown description) are managed on one page. A strategy describes its formula and parameters — it never executes arbitrary code.

### Daily board

The three cards at the top are optional one-time setup. Below them sit the daily recommendation shortcut and financial automation: pre-open auction, intraday scans and post-close reviews scheduled as local tasks.

---

## Architecture

```
┌──────────────────────────────────────────────────┐
│ Electron desktop shell (AShareBang branding)     │
│  ├─ client plugin: ashare-panel                  │
│  │    7 tabs: board / screening / portfolio /    │
│  │            diagnostics / strategy / alerts /  │
│  │            data sources                        │
│  └─ server plugin: ashare-tools                  │
│        └─ MCP client ──┐                         │
└────────────────────────┼─────────────────────────┘
                         │ HTTP / JSON-RPC (127.0.0.1)
┌────────────────────────▼─────────────────────────┐
│ Python engine                                    │
│  panel_server   HTTP JSON API                    │
│  mcp_server     MCP JSON-RPC (tool registry)     │
│  ├─ datasource   Sina L1 / iFinD / akshare       │
│  ├─ strategy     screening, backtest, packs      │
│  ├─ ledger       SQLite portfolio and P&L        │
│  ├─ execution    paper matching, alerts, recon   │
│  ├─ finrag       retrieval with [E1] citations   │
│  └─ core         DPAPI credentials, config       │
└──────────────────────────────────────────────────┘
```

The shell only renders and dispatches. All business rules, data access and credential handling live in the local Python engine — so the UI can be replaced, the engine can be tested on its own, and secrets never enter the renderer.

---

## Tech stack

**Desktop runtime**

- Electron shell built on [DeepSeek Harness](https://github.com/deepseek-ai) (MIT)
- Cordis plugin framework — client plugins inject sidebar entries and tabs; server plugins register tools and prompts
- Node.js, ES modules

**Service layer**

- Python 3.12+
- Local HTTP JSON API (`panel_server`), bound to 127.0.0.1 only
- MCP (Model Context Protocol) JSON-RPC service (`mcp_server`) exposing engine capabilities as agent tools

**Data**

- SQLite in WAL mode for the ledger, conditional orders, strategies and the RAG index
- pandas / numpy for cleaning, indicators and backtesting
- Layered file cache with per-source TTL

**Market data**

- Sina Finance L1 (about 0.2 s per symbol, 60 s cache)
- Tonghuashun iFinD over MCP, degrading automatically to the free L1 feed when rate-limited
- akshare for historical daily bars

**AI**

- Multiple providers side by side: Zhipu, Qwen, Tencent Hunyuan, DeepSeek, or any OpenAI-compatible endpoint
- FinRAG: local retrieval with `[E1]` evidence numbering and conflict detection
- Agent guardrails injected through the system prompt: never compute a figure yourself, never promise returns, and always answer about a stock in five sections — strategy, data, conclusion, risk, disclaimer

**Security**

- Windows DPAPI for credentials (`ctypes` + `crypt32.CryptProtectData`), keys bound to the current Windows user
- Credential files at mode 0600, written through a temp file and atomic replace
- No cloud upload; the release pipeline scans for local paths, addresses and tokens and fails the build on a hit

**Packaging**

- NSIS 3.11 installer: per-user install, silent install and uninstall, custom uninstall data prompt
- ASAR read and rewrite implemented in plain Python
- One-command build, release preflight, and automated clean-machine acceptance

---

## Getting started

### Installer (recommended)

1. Download `AShareBang-*-setup.exe` from [Releases](../../releases/latest)
2. Run it — no administrator rights needed, it installs into the current user profile
3. Quotes, screening, portfolios, diagnostics and backtesting work immediately

Chat features need your own model service: open settings, pick a provider, fill in base URL, model name and API key.

### From source

Requires Node.js 20+, Python 3.12+ and Windows 10/11.

```powershell
pip install -r requirements.txt
```

See [SETUP.md](SETUP.md) for the runtime and profile configuration.

---

## Tests

```powershell
pip install -r requirements-dev.txt
python -m pytest tests -q
```

Covers limit-up thresholds, bar preprocessing, MA20 signal generation and backtest accounting. CI runs the suite on Windows against Python 3.12 and 3.13.

---

## Known limitations

- The bundled strategy is a MA20 trend demo, intended to show the workflow
- Live trading needs a local broker bridge (see `examples/broker_bridge_qmt.py`); paper trading is the default
- The installer is not code-signed yet, so Windows SmartScreen may warn on first run

---

## Disclaimer

This is a research aid, not investment advice. The bundled strategy is a demonstration; past backtest results do not predict future returns.

---

## License

Project code is released under the [MIT licence](LICENSE), Copyright (c) 2026 AShareBang Open Source Contributors.

The desktop shell is built on DeepSeek Harness (MIT); its licence text is in [LICENSE-DSH.txt](LICENSE-DSH.txt). Modifications to upstream artefacts and third-party component notices are documented in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
