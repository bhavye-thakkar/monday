# Monday

A personal AI assistant that runs on your own Windows PC, in its own window and a notch at the top of the screen. You talk or type
to it; it does the work with real tools: its own hands on the computer (apps, windows, files, the terminal, its own Chrome), a
computer-use agent (Hermes), coding agents (Claude Code, Codex, Gemini CLI, Kilo Code, Grok Build), chat models (Ollama and other
providers) and the MCP connectors you add (Firecrawl, GitHub, your own). A phone companion app pairs with the PC and sends it requests.

- **Local first.** Monday Core is a FastAPI server bound to `127.0.0.1:8765`; it answers this computer only. Your data stays in one
  SQLite file on this PC; keys stay in `app/.env` and Windows' Credential Manager, never in the window, a log or the chat.
- **Jev decides, code permits.** Every request goes to Jev (TypeSafe System One) first: what kind of request it is, which tool or agent.
  Then a deterministic permission engine rules on every single step (safe → runs, risky → asks you, forbidden → never runs). A model can
  propose; only code acts, and only after that ruling.
- **Honest.** Nothing is shown as done, online or "thinking" unless the backend reported it. Agents' claims are checked: on screen, by the
  tests, by receipts of what really happened.

```text
 You (voice · window · notch · phone)
        │
        ▼
 Monday Core (app/core, 127.0.0.1:8765) ── one database · one event bus · one API client
        │  rules → Jev decides → permission engine on every step
        ├── Monday's own hands: apps, windows, files, terminal, its own Chrome
        ├── Hermes (computer use, over ACP) · coding agents (Claude Code, Codex, …) · your own ACP engines
        ├── chat models: Ollama (free cloud models + local), Claude, ChatGPT, Gemini, Grok, DeepSeek, …
        └── MCP connectors (one hub: discovery, health, a secrets vault, per-agent access)
        │
        ▼
 Results checked (screen, tests, receipts) → the window, the notch, the phone, Monday's voice
```

## What's in this repository

```text
monday/
├── app/                         Monday itself (Python 3.14)
│   ├── core/                    Monday Core and the desktop app; each module checks itself: python -m core.<module>
│   │   ├── __main__.py, app.py      the server and its HTTP API (+ server-sent events)
│   │   ├── monday.py                the orchestrator: requests, tasks, events, receipts, crash recovery
│   │   ├── jev.py, router.py        Jev's decisions; the rules, routing and the permission engine (router.permit)
│   │   ├── executor.py              plans of Monday's own steps, each permitted, done and verified
│   │   ├── computer.py, terminal.py, chrome.py, media.py, power.py, office.py, google.py
│   │   │                            Monday's own hands: the screen and apps, the shell, its Chrome, media, power, documents, Google
│   │   ├── workers.py, agents.py, engines.py, bots.py
│   │   │                            Hermes, the coding agents, ACP engines, bots with roles
│   │   ├── mcphub.py, mcpgate.py, mcpbuild.py, mcpserver.py
│   │   │                            MCP connectors, the agents' gateway, the builder for your own servers, their runtime
│   │   ├── research.py, webfacts.py web research (search, read, cite)
│   │   ├── evidence.py, done.py, restore.py, repair.py
│   │   │                            checking agents' work, a coding task's definition of done, restore points, self-repair
│   │   ├── db.py                    the SQLite schema and its migrations (data/monday.db)
│   │   ├── desktop.py, qtwindow.py, qtnotch.py, qtisland.py, qtkit.py, qtlooks.py, notch.py, island.py, native.py
│   │   │                            the Qt desktop app: tray and supervisor, window, notch, widgets, the Core client
│   │   ├── hear.py, stt.py, speech.py, voice.py, wake.py
│   │   │                            listening (Whisper on this PC, Google), speaking, waking by sound
│   │   ├── remote.py                the phone companion's paired HTTPS listener (off until you turn it on)
│   │   └── …                        memory (Obsidian), goals, routines, vision, screen sharing, the recorder, probes
│   ├── installer/               build.py + monday.wxs: the Windows .msi setup and signed updates
│   ├── static/                  Monday's icon
│   ├── .env.example             every key Monday can read; copy it to app/.env (never committed)
│   ├── Start Monday.cmd         starts the desktop app
│   ├── LICENSE.md               MIT
│   └── README.md                the user manual: starting, what you can say, approvals, the window, voice, troubleshooting
└── mobile/                      the phone companion (Flutter): pairs with your PC's Core; never an assistant of its own
    ├── lib/                     main.dart, theme.dart, core/ (API client, models, session), ui/ (pages)
    ├── android/, ios/           the platform projects
    └── pubspec.yaml
```

What isn't here on purpose: your data (`app/data/`), keys and certificates, browser profiles, installers, models and voice
environments, and the project's working notes. `.gitignore` keeps them on the PC.

## Requirements

### Mandatory: Monday won't start without these
Monday's start-up check (`core/probes.py`, `mandatory`) names anything missing, with the command that adds it.

| What | Why |
|---|---|
| **Windows 10 or 11, 64-bit** | Monday's own computer control, voices and OCR are Windows' (the window also runs on macOS and Linux, without them) |
| **Python 3.14, 64-bit** (python.org) | Monday Core and the desktop app |
| **Python packages:** `fastapi` `uvicorn` `pydantic` `httpx` `typesafe-sdk` `psutil` `requests` `PyYAML` `pypdf` `pillow` `cryptography` `playwright` `mcp` | Core's API and server, every call it makes, Jev, health checks, web reading, PDFs, pictures, certificates and update signatures, Monday's own Chrome, MCP |
| **On Windows:** `pywin32` and `winrt-runtime` with `winrt-Windows.Foundation`, `.Foundation.Collections`, `.Globalization`, `.Graphics.Imaging`, `.Media.Control`, `.Media.Ocr`, `.Storage.Streams` | shortcuts and windows, reading text on screen, media keys |
| **`PySide6`** (installed, or in a `pylib` folder next to `app`) | the window and the notch |
| Writable folders `app/data`, `data/logs`, `data/tmp` | made at the first start |

The complete list the Windows setup installs is `PACKAGES` in `app/installer/build.py`.

### Needed for answers
| What | Why |
|---|---|
| **At least one chat model:** [Ollama](https://ollama.com) running (recommended: `ollama signin` once unlocks its free cloud models, e.g. gpt-oss:120b), or one provider key in `app/.env` | without a model Monday can still run exact commands, but it can't answer, write or plan |

### Recommended
| What | Why | Without it |
|---|---|---|
| `TYPESAFE_API_KEY` (Jev) | understands requests that aren't exact commands | the rules only, shown as "not configured" |
| Google Chrome installed | Monday's own Chrome: research, reading sites, web tasks (driven by Playwright, no extra browser download) | web reading falls back to plain HTTP |
| Hermes (a computer-use agent over ACP) + cua-driver | open-ended tasks on the desktop | Monday's own step-by-step hands only |

### Optional
- **DeepSeek Harness** (an engine Monday can hand work to: "ask DeepSeek Harness to …"): needs Node.js 24.9+ and `@deepseek-ai/dsh`;
  see [DeepSeek Harness](#deepseek-harness-optional-engine) below.
- **Coding agents:** Claude Code, Codex, Gemini CLI, Kilo Code, Grok Build (signed in with their own accounts).
- **Other AIs:** `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` / `GOOGLE_API_KEY`, `XAI_API_KEY`, `DEEPSEEK_API_KEY`,
  `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`.
- **MCP connectors** (Settings → Connectors): their keys go to Windows' Credential Manager, never to a file or the chat.
- **Google** (Docs, Drive, Calendar, Tasks, Sheets): your own OAuth client, `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`.
- **Voice:** Fish Audio (`FISH_AUDIO_API_KEY`), Google speech keys; Whisper on the PC needs its own Python environment.
- **Research rendering:** Cloudflare Browser Run (`CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`).
- **Phone across networks:** ngrok (`NGROK_AUTHTOKEN`, `NGROK_DOMAIN`); building the phone app needs Flutter 3.27+.

## Quick start (Windows)

```powershell
git clone https://github.com/bhavye-thakkar/monday.git
cd monday\app
py -3.14 -m pip install fastapi uvicorn pydantic httpx typesafe-sdk psutil requests PyYAML pypdf pillow cryptography playwright mcp PySide6 pywin32 winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Media.Control winrt-Windows.Media.Ocr winrt-Windows.Storage.Streams
copy .env.example .env
py -3.14 -m core.desktop
```

The last line opens Monday's window and starts Core in the background (`pythonw -m core.desktop` does the same without a console;
`python -m core.desktop --install` adds the Start-menu and desktop shortcuts). Put keys in `app/.env` — none is mandatory. On another
PC you can instead build the setup, `python installer/build.py` → `installer/out/Monday-<version>.msi`.

## Checking that it works

```powershell
cd monday\app
python -m core.router         # the rules, routing and permission engine
python -m core.executor       # plans, recovery after a restart, the connector fallback
python -m core.mcphub --check # MCP servers for real: stdio, HTTP, SSE, OAuth
```

Every module in `app/core` has such a self-check (`python -m core.<module>`; the Qt ones take `--check`). Monday's window also shows
each part's live status on Home and in Settings → Integrations.

## The phone companion

```powershell
cd monday\mobile
flutter pub get
flutter run
```

On the PC, Settings → Phone turns the companion's listener on (it is off by default) and shows an 8-digit pairing code. The phone keeps
a revocable device credential and reaches Core only through that listener's allow-list; Core itself stays on `127.0.0.1`.

## DeepSeek Harness (optional engine)

[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) (dsh, MIT) can be one of Monday's engines: an agent Monday hands work
to over ACP, like Hermes. Say **"ask DeepSeek Harness to …"** or **"DeepSeek Harness, …"**.

| What | Where / how |
|---|---|
| **Mandatory for it** | Node.js **24.9 or newer** (a portable copy is fine; the PC's own Node can stay older) and `@deepseek-ai/dsh` (0.2.2-alpha.2 here) |
| The copy Monday runs | `E:\monday\deepseek-harness\node` and `\dsh`, unchanged (outside git: `.gitignore` keeps it local) |
| Its model | your Ollama at `http://127.0.0.1:11434/v1` (gpt-oss:120b-cloud; `ollama signin` once). No DeepSeek key needed |
| Monday's settings for it | `monday-acp.patch.yml` (the Ollama route; DeepSeek uploads off) and `home\.env` (a placeholder key Ollama ignores) |
| The engine entry | `app/data/engines.json` → `deepseek_harness`: its own working folder (`config.cwd`) and variables (`config.env`) |
| Safety | read-only sandbox: every command or write it wants comes to you as **Approve / Deny**; it searches the web through your connectors (Monday's gateway, each call checked); no telemetry; it opens no network port; it stops when Monday stops |

To set it up on another PC, put Node 24 in `deepseek-harness\node`, run
`node\npm.cmd install @deepseek-ai/dsh@0.2.2-alpha.2 --prefix deepseek-harness\dsh`, and add the engine entry (its shape is in
`app/core/engines.py`). Without it, Monday works exactly as before.

## Security in one paragraph

Core binds loopback and refuses any other client; writes need a same-site origin, and the owner's own actions (approvals, keys,
settings) need the window's token. Every step is ruled on by `router.permit`; high-risk steps ask every time, and some never run
(reading stored credentials, turning off Windows security, wiping drives). Secrets never leave Core. Agents' processes end with Core.

## License

[MIT](app/LICENSE.md). Third-party code and assets keep their own licences.
