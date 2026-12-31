"""Chat AIs Monday can switch to besides Ollama: "Monday, use Claude / ChatGPT / Gemini / Grok / DeepSeek".

Two kinds, one interface (pick_model, stream):
- API providers need their own key in Monday/.env (or the environment). Keys are read server-side only, never exported
  to worker processes, never logged or returned. Models come from each provider's /models list (newest matching one,
  or <PROVIDER>_MODEL to pin), so names don't go stale.
- CLI providers (style "cli"): the owner's own installed CLI, signed in the way the owner set it up (Gemini CLI: their
  Google sign-in; Grok's CLI: their grok.com account). Monday runs the CLI; it never reads the CLI's credentials. Chat
  runs with no file, command or web tools, in an empty folder, so an answer can't see or change the owner's files;
  research may use the CLI's web search and nothing else.
Chat always has Ollama behind it as the fallback.
"""
import asyncio
import collections
import contextlib
import json
import re
import shutil
import time
import uuid
from pathlib import Path

import httpx

from .chat import writer  # noqa: F401  (providers.writer: the AI's name for the owner)
from .jev import read_env_file, setting
from .probes import tls

CLI_DIR = Path(__file__).resolve().parent.parent / "data" / "cli-chat"  # the CLIs' workspace for chat: kept empty
# Gemini CLI project settings there (its documented general.maxAttempts): it retries a 503/429 up to 10 times, logging
# only in debug mode, so an outage took 30 s+ to surface. Two attempts: one retry, then Monday says so and falls back.
GEMINI_SETTINGS = json.dumps({"general": {"maxAttempts": 2}})
CLI_NOISE = re.compile(r"true color|ripgrep|skill conflict|deprecat|loaded cached credentials|^\s*$", re.I)
CLI_TRACE = re.compile(r"^\s*at\s+\S|^\s*[{}\[\]],?\s*$|^\s+\w+:\s*\S+,?\s*$|node:internal|^Node\.js v", re.I)  # a stack frame or a dumped object's line: never the reason
NO_WORDS_S = 90  # a stream that sends lines but no words for this long has failed (providers.stream)
CLI_ERR_KEEP = 200_000  # characters of what a CLI printed that are read for its reason (the last 2000 once held only stack frames)

PROVIDERS = {
    "anthropic": {"label": "Claude", "key": "ANTHROPIC_API_KEY", "base": "https://api.anthropic.com/v1", "style": "anthropic",
                  "pick": r"^claude-", "prefer": "sonnet"},
    "openai": {"label": "ChatGPT", "key": "OPENAI_API_KEY", "base": "https://api.openai.com/v1", "style": "openai",
               "pick": r"^(gpt-\d|o\d)"},
    # The owner's Grok CLI (xAI's `grok`, also the Grok Build coding agent) and its grok.com sign-in: no API key. Its
    # models come from `grok models`. Every answer uses the owner's Grok plan ("Teal." cost $0.018 on 2026-09-30). An
    # empty --tools list leaves all 25 tools on, so chat keeps one harmless tool (its to-do list): no files, no
    # commands, no web. Not a research model: with its tools limited it couldn't search ("couldn't reach a live
    # source"), and its search sits behind a generic use_tool that could also start paid image generation.
    "xai": {"label": "Grok", "style": "cli", "dialect": "grok", "exe": "grok", "login": "run `grok login` in a terminal once",
            "chat": ["--tools", "todo_write", "--disable-web-search"], "install": "install xAI's Grok CLI and sign in (`grok login`)"},
    # The owner's Gemini CLI and its Google sign-in (no API key). It doesn't list its models: these are the aliases it
    # accepts; the reply's stats name the model that actually answered. Measured 2026-09-28: flash 7 s; pro refused
    # on the free tier (quota limit 0).
    "gemini": {"label": "Gemini", "style": "cli", "dialect": "gemini", "npm": "gemini", "models": ("flash", "flash-lite", "pro", "auto"),
               "prefer": "flash", "login": "run `gemini` in a terminal once and sign in with Google",
               "chat": ["--approval-mode", "plan"], "install": "npm install -g @google/gemini-cli",
               # research: its Google Search and page fetch run without asking (nothing else does: plan mode can't
               # approve a search headless, it waits forever). Measured 2026-09-30: google_web_search ran this way.
               "research": ["--approval-mode", "default", "--allowed-tools", "google_web_search,web_fetch"]},
    # The owner's Kilo Code CLI and its Kilo Gateway sign-in (the owner, 2026-11-10: "use other AIs like Kilo" when Ollama's cloud fails): Kilo's free router, so an
    # answer costs no credits; its "ask" agent only reads, here in the empty chat folder. The conversation goes in as a file it is given (-f).
    "kilo": {"label": "Kilo", "style": "cli", "dialect": "kilo", "npm": "kilo", "models": ("kilo/kilo-auto/free",), "prefer": "kilo/kilo-auto/free",
             "login": "run `kilo auth login` in a terminal once", "chat": ["--agent", "ask"], "install": "npm install -g @kilocode/cli"},
    # The owner's Antigravity agent CLI (`agy`: Google's successor to the Gemini CLI for individuals, whose own CLI said "no longer supported", 2026-11-10) and its Google
    # sign-in: print mode, plan mode, its sandbox; a tool that needs a permission is refused headless. The conversation goes in -p (cut to fit a command line).
    "antigravity": {"label": "Antigravity", "style": "cli", "dialect": "agy", "exe": "agy", "prefer": "gemini-helium-low",
                    "login": "run `agy` in a terminal once and sign in with Google", "chat": ["--mode", "plan", "--sandbox", "--disable-slash-commands"],
                    "install": "install Google's Antigravity and its agent CLI (`agy`)"},
    # The owner's Codex CLI and its ChatGPT sign-in (their plan; no API key): read-only, in the empty chat folder, nothing kept (--ephemeral). The conversation on stdin.
    "codex": {"label": "Codex", "style": "cli", "dialect": "codex", "exe": "codex", "models": ("default",), "prefer": "default",
              "login": "run `codex login` in a terminal once", "chat": ["--sandbox", "read-only"], "install": "install OpenAI's Codex CLI and sign in (`codex login`)"},
    "deepseek": {"label": "DeepSeek", "key": "DEEPSEEK_API_KEY", "base": "https://api.deepseek.com", "style": "openai",
                 "pick": r"^deepseek-"},
    # Mistral's own API (a free "Experiment" key from console.mistral.ai works), else its models through the owner's OpenRouter key:
    # via() picks the way (the owner, 2026-10-10: "add Mistral"). Its -latest names always exist, so nothing goes stale.
    "mistral": {"label": "Mistral", "key": "MISTRAL_API_KEY", "base": "https://api.mistral.ai/v1", "style": "openai",
                "pick": r"^mistral-(?:large|medium|small)-latest$", "prefer": "large", "via": ("openrouter", "mistralai/mistral-")},
    # A free-tier OpenRouter key (no credits) reaches only the ":free" models: openrouter_free() asks OpenRouter once per key, and
    # choose() then keeps to those (checked 2026-10-10: the owner's key is free-tier; 15 free models, none of them Mistral's).
    "openrouter": {"label": "OpenRouter", "key": "OPENROUTER_API_KEY", "base": "https://openrouter.ai/api/v1", "style": "openai",
                   "pick": r"."},
    # Free plans with a key of the owner's own that answer in about a second (2026-11-20, the owner: "make it compatible for other free AIs
    # too, rn it takes too much time to respond": OpenRouter's free models and the CLIs behind failing ones took 22-95 s). A free plan bills
    # nothing; an account upgraded to a paid plan would, as would a Gemini key from a Google project with billing on (its page says which).
    "groq": {"label": "Groq", "key": "GROQ_API_KEY", "base": "https://api.groq.com/openai/v1", "style": "openai",
             "pick": r"^(?:llama-|meta-llama/|openai/gpt-oss-|qwen/|moonshotai/)", "prefer": "llama-3.3-70b"},
    "cerebras": {"label": "Cerebras", "key": "CEREBRAS_API_KEY", "base": "https://api.cerebras.ai/v1", "style": "openai",
                 "pick": r"^(?:llama|gpt-oss|qwen|zai-glm)", "prefer": "llama-3.3-70b"},
    "gemini_api": {"label": "Gemini API", "key": "GEMINI_API_KEY", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "style": "openai", "pick": r"^(?:models/)?gemini-[\d.]+-flash(?:-lite)?$", "prefer": "gemini-3.1-flash-lite"},
    # (a stable Flash, no preview or image model, and the light one: 2026-12-26 with the owner's free key the full ones, 3.5 to 3.8, answered 0 of 17 questions, busy or
    # silent for 9 s, and this one 12 of 13, half of them within 0.7 s; when Google retires it, the newest there is)
    # The owner's FreeLLMAPI router on this PC (2026-11-21, the owner: "set this up in Monday too"): one OpenAI-style address over many free tiers.
    # Its model `auto` picks and fails over by itself, so nothing here chooses among them. The key is its dashboard's unified key; a pinned
    # FREELLMAPI_MODEL wins (pick_model). The router must be running (E:\freellmapi\start-freellmapi.cmd): probes.freellmapi says when it isn't.
    "freellmapi": {"label": "FreeLLMAPI", "key": "FREELLMAPI_API_KEY", "base": "http://127.0.0.1:3001/v1", "style": "openai", "pick": r"^auto$"},
    # Kilo's free gateway itself, the one DeepSeek Harness works on (workers.KILO_FREE), asked straight (2026-11-29): the key "anonymous" is Kilo CLI's own default
    # for its free models, not a secret of the owner's (KILO_API_KEY in .env wins). Measured that evening: one word in 1.8 s, where the Kilo CLI takes 10 s+
    "kilo_free": {"label": "Kilo (free)", "key": "KILO_API_KEY", "open_key": "anonymous", "base": "https://ai-gateway.kilo.ai/api/v1", "style": "openai",
                  "pick": r"^kilo-auto/free$", "prefer": "kilo-auto/free"},
}
ALIASES = {  # what the owner says -> (provider, model preference)
    "claude": ("anthropic", None), "anthropic": ("anthropic", None), "sonnet": ("anthropic", "sonnet"),
    "opus": ("anthropic", "opus"), "haiku": ("anthropic", "haiku"),
    "chatgpt": ("openai", None), "gpt": ("openai", None), "openai": ("openai", None),
    "grok": ("xai", None), "x": ("xai", None), "xai": ("xai", None), "x ai": ("xai", None),
    "gemini": ("gemini", None), "google": ("gemini", None), "gemini pro": ("gemini", "pro"), "gemini flash": ("gemini", "flash"),
    "deepseek": ("deepseek", None), "openrouter": ("openrouter", None), "kilo": ("kilo", None), "kilo code": ("kilo", None), "codex": ("codex", None),
    "antigravity": ("antigravity", None), "agy": ("antigravity", None),
    "mistral": ("mistral", None), "mistral ai": ("mistral", None), "le chat": ("mistral", None),
    "groq": ("groq", None), "cerebras": ("cerebras", None), "gemini api": ("gemini_api", None),
    "freellmapi": ("freellmapi", None), "free llm api": ("freellmapi", None),
}
_NOT_CHAT = re.compile(r"embed|audio|tts|whisper|image|dall-e|vision|realtime|search|transcribe|moderation|computer-use|"
                       r"instruct|codex|preview-tts|live|veo|imagen|aqa", re.I)
# OpenRouter names its chat models "...-instruct", "...-it": only what can't chat is skipped there, and its ":batch" doubles.
_NOT_CHAT_OR = re.compile(r"embed|audio|tts|whisper|image-|transcribe|moderation|safety|guard|:batch", re.I)
_SMALL = re.compile(r"mini|nano|lite|small|tiny|lightning|preview|note|omni|code|coder", re.I)  # on a free key, the bigger general models first
OPENROUTER_FREE = {}  # per OpenRouter key: whether it is free-tier (asked once)
LAST_OK = {}  # provider -> when it last answered (stream), "ollama" -> when it was last seen online (registry): the registry's last_ok_at
NOT_PROVEN = "key saved, not proven yet (Monday finds out on first use)"  # a key present is never "authenticated" (registry)
_ANTHROPIC_JSON_SCHEMA = {"type": "object", "properties": {"json": {"type": "string"}},
                          "required": ["json"], "additionalProperties": False}


_KILO_FREE_MODEL = re.compile(r"(?:/|:)free$")


def parse(chat_model):
    """'anthropic/claude-sonnet-5' -> ('anthropic', 'claude-sonnet-5'); anything else (Ollama names, 'auto') -> None. Kilo's free models
    picked through its CLI ('kilo/kilo/kilo-auto/free') are asked straight at Kilo's gateway (2026-12-01: the CLI took 9-11 s to start for
    every reply, and failed every one once Kilo refused the owner's sign-in; the gateway answers them in 1-2 s with no sign-in)."""
    prov, _, model = (chat_model or "").partition("/")
    if prov == "kilo" and _KILO_FREE_MODEL.search(model):
        return "kilo_free", model.removeprefix("kilo/")
    return (prov, model) if prov in PROVIDERS and model else None


def key_for(provider):
    c = PROVIDERS[provider]
    return (setting(c["key"]) or c.get("open_key")) if "key" in c else None  # (open_key: a service's own public key for its free models, kilo_free's)


_found = {}  # {provider: its entry}: a search of the PATH takes 10-15 ms and 600-1,400 file operations with this PC's 68 folders on it, and every answer and every
# look at the PC asked for four of them, on Core's one loop (2026-12-27)


def cli_entry(provider):
    """How to start a CLI provider: a global npm package as [node, script], or an installed executable; None when it isn't here. One that was found is
    kept while its files are there; one that wasn't is looked for each time (just installed, it is there at once)."""
    c, got = PROVIDERS[provider], _found.get(provider)
    if got and all(Path(x).exists() for x in got):
        return got
    if provider == "codex":  # (installed in its own versioned folder, not always on PATH: probes.codex_exe finds it as the coding agent's does, quickly; never kept: an
        from .probes import codex_exe  # update leaves the old version's folder)
        exe = codex_exe()
        return [exe] if exe else None
    if "npm" in c:
        from .agents import npm_entry
        got = npm_entry(c["npm"])
    else:
        got = [exe] if (exe := shutil.which(c["exe"])) else None
    _found[provider] = got
    return got


def ready(provider):
    """(True, None) when Monday can ask this AI now, else (False, what the owner can do about it)."""
    c = PROVIDERS[provider]
    if c["style"] == "cli":
        return (True, None) if cli_entry(provider) else (False, f"the {c['label']} CLI isn't installed ({c['install']})")
    return (True, None) if key_for(provider) else (False, f"add {c['key']}=<your key> to Monday\\.env on this computer "
                                                          "(it stays there, never in chat or on the screens)")


def configured():
    """{provider: True/False}: a key present (never the key) or the CLI installed."""
    vals = read_env_file()
    return {p: bool(cli_entry(p)) if c["style"] == "cli" else bool(setting(c["key"], vals) or c.get("open_key")) for p, c in PROVIDERS.items()}


def via(provider, prefer=None):
    """(provider, prefer) that reaches `provider`: itself when it is set up, else the gateway it is reachable through (Mistral's models
    through the owner's OpenRouter key), else itself, whose ready() says what to set up."""
    gw = PROVIDERS[provider].get("via")
    if gw and not ready(provider)[0] and ready(gw[0])[0]:
        return gw
    return provider, prefer


async def openrouter_free():
    """Whether the OpenRouter key is free-tier (no credits: only OpenRouter's ":free" models answer it). Asked once per key."""
    key = key_for("openrouter")
    if key not in OPENROUTER_FREE:
        async with httpx.AsyncClient(timeout=15, verify=tls()) as h:
            r = await h.get("https://openrouter.ai/api/v1/key", headers=_headers("openrouter", key))
        OPENROUTER_FREE[key] = r.status_code == 200 and bool((r.json().get("data") or {}).get("is_free_tier"))
    return OPENROUTER_FREE[key]


def choose(provider, items, prefer=None, free=False):
    """The model to use from a provider's /models list. Chat models matching its pattern; `prefer` when any match it (a vendor's
    "mistralai/..." must match: never another company's model in its place); a free-tier OpenRouter key keeps to ":free" models, the
    bigger general ones first; then the newest."""
    c = PROVIDERS[provider]
    skip = _NOT_CHAT_OR if provider in ("openrouter", "groq", "cerebras") else _NOT_CHAT  # (theirs are named "…-instruct" too)
    items = [m for m in items if re.search(c["pick"], m.get("id", "")) and not skip.search(m["id"])
             and "max_tokens" in (m.get("supported_parameters") or ["max_tokens"])]  # (no max_tokens: a model that only calls tools, HTTP 400 to every
    #                          chat; 2026-12-21/22 it was the newest of the 5 free ones the owner's OpenRouter account allows, so OpenRouter never answered)
    if free:  # its free models: ":free" ones, or any it prices at nothing (2026-10-15 it listed only "openrouter/free", a router to them)
        items = [m for m in items if m["id"].endswith(":free") or _zero(m.get("pricing"))]
    prefer = prefer or c.get("prefer")
    if prefer and any(prefer in m["id"] for m in items):
        items = [m for m in items if prefer in m["id"]]
    elif prefer and "/" in prefer:
        vendor = prefer.split("/")[0]
        raise RuntimeError(f"{c['label']} has no {'free ' if free else ''}model from {vendor} right now"
                           + (" (this key is free-tier: only OpenRouter's free models answer it; add credits, or the vendor's own key)" if free else ""))
    if not items:
        raise RuntimeError(f"{c['label']} lists no chat model I can use" + (" with a free-tier key" if free else "") + ".")
    if free:
        size = lambda m: max([float(x) for x in re.findall(r"(\d+(?:\.\d+)?)b\b", m["id"])] or [0])  # noqa: E731
        return max(items, key=lambda m: (not _SMALL.search(m["id"].split("/")[-1]), size(m), m.get("created") or 0))
    return max(items, key=lambda m: (m.get("created") or 0, str(m.get("created_at") or ""),
                                     [int(n) for n in re.findall(r"\d+", m["id"])[:3]], m["id"]))


def _zero(pricing):
    """A model's /models pricing that asks nothing for a prompt or an answer."""
    return isinstance(pricing, dict) and all(str(pricing.get(k, "x")).strip() in ("0", "0.0") for k in ("prompt", "completion"))


def _headers(provider, key):
    if PROVIDERS[provider]["style"] == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {key}"}


def json_parameters(provider):
    """Provider-specific valid-JSON request settings; callers still parse and validate the complete response."""
    style = PROVIDERS[provider]["style"]
    if style == "anthropic":
        return {"output_config": {"format": {"type": "json_schema", "schema": _ANTHROPIC_JSON_SCHEMA}}}
    if style == "openai":
        return {"response_format": {"type": "json_object"}}
    return {}


OTHER_KEYS = {  # Monday's other keys: whose, the cheapest call that needs the key, the header it goes in, whether a 401 proves it wrong
    "FISH_AUDIO_API_KEY": ("Fish Audio", "https://api.fish.audio/wallet/self/api-credit", "Authorization", True),
    "GOOGLE_TTS_API_KEY": ("Google Cloud", "https://texttospeech.googleapis.com/v1/voices?languageCode=en-IN", "X-Goog-Api-Key", True),
    "CLOUDFLARE_API_TOKEN": ("Cloudflare", "https://api.cloudflare.com/client/v4/user/tokens/verify", "Authorization", False),  # (an account's own token isn't known there)
}


async def check_key(name, value):
    """A key as its own service sees it, before Monday keeps it (2026-12-20, Phase 9): the cheapest call that needs the key, sent to that service
    alone. -> (True, "… accepted it"), (False, why) when the service says it isn't a key of its own, (None, why not known) otherwise: no
    network, a busy service, or a key Monday has no cheap way to try."""
    p, proves = next((k for k, c in PROVIDERS.items() if c.get("key") == name), None), True
    if name not in OTHER_KEYS and (not p or PROVIDERS[p].get("open_key")):  # (a service that answers everyone proves nothing)
        return None, None
    c = PROVIDERS.get(p)
    if name in OTHER_KEYS:
        label, url, header, proves = OTHER_KEYS[name]
        c = {"label": label}
    try:
        async with httpx.AsyncClient(timeout=10, verify=tls()) as h:
            r = await h.get(url, headers={header: ("Bearer " if header == "Authorization" else "") + value.strip()}) if name in OTHER_KEYS else await h.get(f"{c['base']}{'/key' if p == 'openrouter' else '/models'}", headers=_headers(p, value.strip()))  # (its /models is public)
    except (httpx.HTTPError, ValueError) as e:  # (ValueError: characters no header can carry)
        if isinstance(e, ValueError):
            return False, f"{c['label']}: that isn't a key (it has characters no key has)"
        return None, f"{c['label']} couldn't be asked ({type(e).__name__})"
    if r.status_code == 200:
        return True, f"{c['label']} accepted it"
    if not proves:
        return None, f"{c['label']} doesn't know it as a user's token (an account's own token isn't known there), so it is kept unproven"
    if r.status_code == 401 or r.status_code == 400 and re.search(r"api.?key", r.text[:2000], re.I):
        return False, f"{c['label']} says this key isn't valid"
    return None, f"{c['label']} answered HTTP {r.status_code}, so it isn't known whether the key works"


async def pick_model(provider, prefer=None):
    """<PROVIDER>_MODEL if pinned, else the newest chat model from the provider's /models list."""
    c = PROVIDERS[provider]
    pinned = setting(f"{provider.upper()}_MODEL")
    if pinned:
        return pinned
    if c["style"] == "cli":  # the CLI's own list (Grok: `grok models`, its default first), or the aliases it accepts
        models = await cli_models(provider)
        return prefer if prefer in models else c["prefer"] if c.get("prefer") in models else models[0]
    async with httpx.AsyncClient(timeout=15, verify=tls()) as h:
        r = await h.get(f"{c['base']}/models", headers=_headers(provider, key_for(provider)))
    if r.status_code != 200:
        raise RuntimeError(f"{c['label']} rejected the key or the request (HTTP {r.status_code}).")
    free = provider == "openrouter" and await openrouter_free()
    return choose(provider, r.json().get("data") or [], prefer, free)["id"].removeprefix("models/")


def parse_grok_models(text):
    """`grok models` -> its model names, the default first; RuntimeError when it isn't signed in."""
    if re.search(r"not authenticated|not (?:signed|logged) in", text, re.I):
        raise RuntimeError(f"Grok isn't signed in: {PROVIDERS['xai']['login']}.")
    names = re.findall(r"^\s*\*\s*([\w.:-]+)", text, re.M)
    default = re.search(r"default model:\s*([\w.:-]+)", text, re.I)
    names = ([default.group(1)] if default else []) + [n for n in names if not default or n != default.group(1)]
    if not names:
        raise RuntimeError(f"Grok's CLI listed no models ({text.strip()[:120]}).")
    return names


def parse_agy_models(text):
    """`agy models` ("gemini-3.8-flash-low\tGemini 3.8 Flash (Low)" a line) -> its model names, a quick one first (chat)."""
    names = [ln.split("\t", 1)[0].strip() for ln in text.splitlines() if "\t" in ln and ln.split("\t", 1)[0].strip()]
    if not names:
        raise RuntimeError(f"Antigravity's CLI listed no models ({text.strip()[:120]}).")
    return sorted(names, key=lambda n: ("flash" not in n, "low" not in n))


async def cli_models(provider):
    c = PROVIDERS[provider]
    if c.get("models"):  # (the aliases it accepts: Gemini's; Kilo's free router; Codex's plan default)
        return list(c["models"])
    from .probes import run as run_cmd
    code, out, err = await run_cmd(*cli_entry(provider), "models", timeout=30)
    return (parse_agy_models if c["dialect"] == "agy" else parse_grok_models)(f"{out or ''}{err or ''}")


def registry(ollama=None):
    """Every chat AI Monday knows, in the owner's five words (tools.STATUSES) with the reason: Ollama (Monday's cached
    health) and the providers above (FreeLLMAPI among them since 2026-11-21: the router on this PC). The coding agents are core/agents.py's.
    Since 2026-10-27 each row is also an entry of the authentication registry, in core/agents.py auth_fields' words: context (a key in
    Monday\\.env, the owner's CLI and its own sign-in, the local Ollama server, a cloud endpoint: separate, never equated), auth_status
    (a key or a CLI present is "unknown" until an answer proves it, never "authenticated"), required, checked_at, last_ok_at (LAST_OK),
    last_error, capabilities, remediation. Never a key's value: names and words only."""
    from .tools import AVAILABLE, UNAVAILABLE
    now = time.time()

    def row(key, name, ok, detail, context, auth_status, error=None, fix=None, required=False, **extra):
        return {"key": key, "name": name, "status": AVAILABLE if ok else UNAVAILABLE, "detail": detail, "context": context,
                "auth_status": auth_status, "required": required, "checked_at": now, "last_ok_at": LAST_OK.get(key), "last_error": error,
                "capabilities": "chat", "remediation": fix, **extra}
    rows = []
    if ollama is not None:
        on = ollama.get("status") == "online"
        if on:
            LAST_OK["ollama"] = now
        rows.append(row("ollama", "Ollama", on, f"{len(ollama.get('models') or [])} models; cloud first, local as fallback" if on else "its server isn't answering",
                        "local_runtime", "authenticated" if on else "connection_unavailable", None if on else "offline",
                        None if on else "Monday starts Ollama itself; if it stays down, see %LOCALAPPDATA%\\Ollama\\monday_serve.log", required=True))
    for p, c in PROVIDERS.items():
        ok, why = ready(p)
        cli = c["style"] == "cli"
        how = {"gemini": "your Gemini CLI and its Google sign-in (free tier)",
               "grok": "your Grok CLI and its grok.com sign-in (each answer uses your Grok plan)",
               "kilo": "your Kilo CLI and its Kilo Gateway sign-in (its free models)",
               "agy": "your Antigravity agent CLI and its Google sign-in",
               "codex": "your Codex CLI and its ChatGPT sign-in (your ChatGPT plan)"}.get(
            c.get("dialect"), "key set in Monday\\.env; proven on first use")
        if p == "openrouter" and ok and OPENROUTER_FREE.get(key_for(p)):
            how = "key set in Monday\\.env; free tier, so only OpenRouter's free models answer it"
        if ok and c.get("open_key") and not setting(c["key"]):  # (no key of the owner's: the service's own public one, for its free models)
            how = f"no key needed: {c['label']}'s free models, with its public key; proven on first use"
        gw = c.get("via")
        if not ok and gw and ready(gw[0])[0]:  # reachable through a gateway: `use Mistral` tries it and says if it can't
            why += f"; or through {PROVIDERS[gw[0]]['label']} with your key there, when it has a {c['label']} model that key may use"
        rows.append(row(p, c["label"], ok, how if ok else why, "cli" if cli else "api_key", "unknown" if ok else "configuration_missing",
                        None if ok else "not_installed" if cli else "key_missing",
                        (c["login"] if cli else NOT_PROVEN) if ok else (c["install"] if cli else why),  # a CLI's own sign-in word
                        key_env=c.get("key")))  # the .env name a pasted key goes to (Connections); None for a CLI's own sign-in
    return rows


def transcript(messages):
    """Ollama-style messages as one prompt for a CLI: the system text, then the conversation, the owner's turn last."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [f"{'Owner' if m['role'] == 'user' else 'Monday'}: {m['content']}" for m in messages if m["role"] in ("user", "assistant")]
    return f"{system}\n\nThe conversation so far (the owner's latest message is last):\n\n" + "\n\n".join(turns)


def cli_error(label, stderr, failure=None):
    """A CLI's failure in plain words: a quota (with its limit and retry time), a sign-in, else its last real line."""
    text = f"{failure or ''}\n{stderr}"
    if re.search(r"\b503\b|overloaded|service unavailable", text, re.I) and not re.search(r"\b429\b|quota", text, re.I):
        return f"{label}'s service is overloaded right now (HTTP 503); try again in a minute."
    if re.search(r"\b429\b|quota|resource[_\s]exhausted|rate[\s-]?limit", text, re.I):
        lim, mdl = re.search(r"limit:\s*(\d+)", text), re.search(r"model:\s*([\w.-]+)", text)
        wait = re.search(r"retry in\s*([\d.]+)\s*s", text, re.I)
        what = f" for {mdl.group(1)}" if mdl else ""
        if re.search(r"daily quota|per\s*day", text, re.I):  # the day's allowance is gone: a retry in seconds won't help
            return f"{label}'s daily free quota{what} is used up" + (f" ({lim.group(1)} requests a day)" if lim else "") + "; it resets tomorrow."
        return (f"{label} refused it: quota reached{what}" + (f" (limit {lim.group(1)})" if lim else "")
                + (f"; retry in {float(wait.group(1)):.0f}s" if wait else "") + ".")
    gone = re.search(r"[^.\n:]*no longer supported[^.\n]*\.?", text, re.I)  # (2026-11-10 Gemini's CLI: "This client is no longer supported for Gemini Code Assist
    if gone:                                                                #  for individuals", said under "Error authenticating": not a sign-in a login fixes)
        return f"{label}: {gone.group(0).strip()}"
    if re.search(r"set an auth method", text, re.I):  # signed in, but no way of signing in chosen (2026-10-15: oauth_creds.json, no settings.json)
        return f"{label}'s CLI has no sign-in method chosen: run `gemini` in a terminal once and choose “Login with Google”."
    if re.search(r"api[_\s]?key|not\s+(?:signed|logged)\s+in|login|authenticat|oauth|credential", text, re.I):
        login = next((c["login"] for c in PROVIDERS.values() if c["label"] == label and c.get("login")), "sign in with its CLI")
        return f"{label} isn't signed in: {login}."
    lines = [ln.strip() for ln in text.splitlines() if not CLI_NOISE.search(ln) and not CLI_TRACE.search(ln)]
    said = next((ln for ln in reversed(lines) if re.search(r"error|failed|cannot|unable|denied|invalid|not found", ln, re.I)), lines[-1] if lines else "")
    return f"{label}: {(said or 'the CLI failed without saying why')[:200]}"


REPLY_AS = "Reply to the owner's latest message as Monday."


AGY_PROMPT_MAX = 24_000  # characters of the conversation Antigravity is given on its command line (Windows takes 32,767): its head (the system text) and its end


def fit_prompt(text, limit=AGY_PROMPT_MAX, last=""):
    """A conversation cut to fit a command line: the start (the system text) and the end, the middle left out and said so, then how the owner's
    latest message (`last`) began: a file or web pages after it may have put the question itself in the gap (2026-12-23). ponytail: a cut, not a summary."""
    if len(text) <= limit:
        return text
    out = f"{text[:limit // 4]}\n\n[…{len(text) - limit:,} characters in the middle are left out here…]\n\n{text[-(limit * 3 // 4):]}"
    return out + (f"\n\nThe owner's latest message began: “{last.strip()[:1500]}”. Answer that. If what it asks may be in the part left out, say so." if last.strip() else "")


def cli_argv(provider, entry, model, research, prompt_file=None, prompt=None, last=""):
    """The command line for one headless answer. Gemini reads the conversation on stdin; Grok and Kilo from a prompt file; Antigravity on its command line."""
    c = PROVIDERS[provider]
    mode = c["research"] if research and c.get("research") else c["chat"]
    if c["dialect"] == "agy":
        return [*entry, "-p", fit_prompt(prompt or REPLY_AS, last=last), "--output-format", "stream-json", *mode, "--model", model]
    if c["dialect"] == "grok":
        return [*entry, "--prompt-file", str(prompt_file), "--output-format", "streaming-json", "-m", model, *mode, "--cwd", str(CLI_DIR)]
    if c["dialect"] == "kilo":  # (the message first: -f takes a list, and a message after it was read as a file, "File not found", 2026-11-10)
        return [*entry, "run", REPLY_AS, "--format", "json", *mode, "-m", model, "--dir", str(CLI_DIR), "-f", str(prompt_file)]
    if c["dialect"] == "codex":  # (the conversation on stdin: "-")
        return [*entry, "exec", "--json", *mode, "--skip-git-repo-check", "--ephemeral", "-C", str(CLI_DIR), *(["-m", model] if model not in (None, "default") else []), "-"]
    return [*entry, "-o", "stream-json", *mode, "-m", model, "-p", REPLY_AS]


def cli_event(dialect, ev, info=None):
    """One JSON line of a CLI's stream -> (a piece of the answer or None, a failure or None). Fills `info` (model,
    usage, cost). Formats captured from gemini 0.61 (2026-09-28) and grok 1.0.44 (2026-09-30)."""
    t, info = ev.get("type") or ev.get("event"), info if info is not None else {}
    if dialect == "agy":  # agy -p … --output-format stream-json (2026-11-10): "step_update" {step_type agent_response, text_delta}, then "result" {status, response, usage}
        if t == "step_update":
            s = ev.get("step_update") or {}
            if s.get("step_type") == "agent_response" and s.get("text_delta"):
                return s["text_delta"], None
        elif t == "result":
            r = ev.get("result") or {}
            u = r.get("usage") or {}
            info["usage"] = {k: u.get(k) for k in ("input_tokens", "output_tokens") if u.get(k) is not None}
            if r.get("status") not in (None, "SUCCESS"):
                e = r.get("error")
                return None, str((e.get("message") if isinstance(e, dict) else e) or f"Antigravity stopped: {r.get('status')}")
        elif t == "error":
            e = ev.get("error")
            return None, str((e.get("message") if isinstance(e, dict) else e) or ev.get("message") or "the CLI reported an error")
        return None, None
    if dialect == "codex":  # codex exec --json (2026-11-10): item.completed {agent_message text}, turn.completed {usage}, turn.failed / error
        if t == "item.completed" and (ev.get("item") or {}).get("type") == "agent_message":
            return (ev["item"].get("text") or None), None
        if t == "turn.completed":
            u = ev.get("usage") or {}
            info["usage"] = {k: u.get(k) for k in ("input_tokens", "output_tokens") if u.get(k) is not None}
        elif t in ("turn.failed", "error"):
            e = ev.get("error")
            return None, str((e.get("message") if isinstance(e, dict) else e) or ev.get("message") or "the CLI reported an error")
        return None, None
    if dialect == "kilo":  # kilo run --format json: "text" {part: {text}} once a part is whole, "step_finish" {part: {tokens, cost}}, "error" {error: {data: {message}}}
        if t == "text":
            return ((ev.get("part") or {}).get("text") or None), None
        if t == "tool_use":
            return "\n", None
        if t == "step_finish":
            p = ev.get("part") or {}
            tok = p.get("tokens") or {}
            info["usage"] = {k: tok.get(n) for k, n in (("input_tokens", "input"), ("output_tokens", "output")) if tok.get(n) is not None}
            if p.get("cost") is not None:
                info["usage"]["cost_usd"] = p["cost"]
        elif t == "error":
            e = ev.get("error") or {}
            return None, str((e.get("data") or {}).get("message") or e.get("message") or e.get("name") or "the CLI reported an error")
        return None, None
    if dialect == "grok":
        if t == "text":
            return ev.get("data") or None, None
        if t == "tool_call":  # what it said before a step and after it: separate lines, not "…sentence.I couldn't…"
            return "\n", None
        if t == "usage":
            u = ev.get("usage") or {}
            info["usage"] = {k: u.get(k) for k in ("input_tokens", "output_tokens") if u.get(k) is not None}
        elif t == "end":
            if ev.get("total_cost_usd") is not None:
                info.setdefault("usage", {})["cost_usd"] = ev["total_cost_usd"]
            if ev.get("stopReason") not in (None, "end_turn"):
                return None, f"Grok stopped: {ev.get('stopReason')}"
        elif t == "error":
            return None, str(ev.get("message") or ev.get("data") or ev.get("error") or "the CLI reported an error")
        return None, None
    if t == "init":
        info["model"] = ev.get("model")
    elif t == "message" and ev.get("role") == "assistant" and ev.get("content"):
        return ev["content"], None
    elif t == "error" and ev.get("severity") == "error":
        return None, ev.get("message")
    elif t == "result":
        info["usage"] = {k: v for k, v in (ev.get("stats") or {}).items() if k in ("input_tokens", "output_tokens", "total_tokens", "duration_ms")}
        if ev.get("status") not in (None, "success"):
            e = ev.get("error")
            return None, e.get("message") if isinstance(e, dict) else str(e or "the CLI reported an error")
    return None, None


async def _cli_stream(provider, model, messages, timeout, info, research=False):
    """The owner's CLI, headless (cli_argv): in an empty folder, with Monday's worker environment; chat without file,
    command or web tools, research with its web search. Yields the answer as it arrives; fills `info` with the model
    and usage from the CLI's own stats."""
    c, entry = PROVIDERS[provider], cli_entry(provider)
    if not entry:
        raise RuntimeError(ready(provider)[1])
    CLI_DIR.mkdir(parents=True, exist_ok=True)
    if c["dialect"] == "gemini":
        cfg = CLI_DIR / ".gemini" / "settings.json"
        if not cfg.exists() or cfg.read_text(encoding="utf-8") != GEMINI_SETTINGS:
            cfg.parent.mkdir(exist_ok=True)
            cfg.write_text(GEMINI_SETTINGS, encoding="utf-8")
    prompt, pf = transcript(messages), None
    if c["dialect"] in ("grok", "kilo"):  # its prompt comes from a file (a long conversation won't fit a command line)
        pf = CLI_DIR / f"prompt-{uuid.uuid4().hex}.txt"
        pf.write_text(f"{prompt}\n\n{REPLY_AS}", encoding="utf-8")
    whole = f"{prompt}\n\n{REPLY_AS}"
    stdin = None if pf or c["dialect"] == "agy" else whole if c["dialect"] == "codex" else prompt
    last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    if c["dialect"] == "agy" and len(whole) > AGY_PROMPT_MAX:
        info["cut"] = len(whole) - AGY_PROMPT_MAX  # (the reply says so: monday.chat)
    try:
        got = False
        async for piece in _cli_run(provider, cli_argv(provider, entry, model, research, pf, whole if c["dialect"] == "agy" else None, last), stdin, timeout, info):
            got = got or bool(piece.strip())
            yield piece
        if not got and c["dialect"] in ("kilo", "codex", "agy"):  # (its stream said nothing Monday can read: the next AI answers, not an empty reply)
            raise RuntimeError(f"{c['label']} gave no answer.")
    finally:
        if pf:
            pf.unlink(missing_ok=True)


async def _cli_run(provider, argv, stdin_text, timeout, info):
    from .probes import OWN_KEYS, worker_env
    from .workers import kill_tree
    c = PROVIDERS[provider]
    proc = await asyncio.create_subprocess_exec(  # (its own key only, when the owner set one in Windows' environment: probes.OWN_KEYS)
        *argv, cwd=str(CLI_DIR), env=worker_env(keep=OWN_KEYS.get(c["dialect"], ())), stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1 << 24)  # a web page read can be one long line
    if stdin_text is not None:
        proc.stdin.write(stdin_text.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()
    err, failure, deadline = [], None, time.monotonic() + timeout

    async def drain():
        async for line in proc.stderr:
            err.append(line.decode("utf-8", "replace"))
            if re.search(r"\b429\b|\b503\b|quota|resource[_\s]exhausted", err[-1], re.I):
                kill_tree(proc)  # the CLI would retry for a minute: say "quota"/"overloaded" now (chat then falls back)
    reader = asyncio.create_task(drain())
    try:
        while True:
            raw = await asyncio.wait_for(proc.stdout.readline(), max(0.1, deadline - time.monotonic()))
            if not raw:
                break
            line = raw.decode("utf-8", "replace").strip()
            try:
                ev = json.loads(line[line.index("{"):]) if "{" in line else None
            except ValueError:
                ev = None
            if not isinstance(ev, dict):
                continue
            piece, bad = cli_event(c["dialect"], ev, info)
            if piece:
                yield piece
            failure = bad or failure
    except asyncio.TimeoutError:
        kill_tree(proc)
        raise RuntimeError(f"{c['label']} didn't answer within {timeout}s.")
    code = await proc.wait()
    await asyncio.wait_for(reader, 5)
    if failure or code:
        raise RuntimeError(cli_error(c["label"], "".join(err)[-CLI_ERR_KEEP:], failure))


_JSON_AT = re.compile(r'\{\s*"')
_JSON_SAYS = re.compile(r'"(?:message|error)"\s*:\s*"((?:[^"\\]|\\.)*)')  # (its closing quote may be cut off: an error is kept to its first characters)


def plain_error(error, most=160):
    """`error` with a service's raw JSON told by its own `message` alone (2026-12-22: the owner was shown 700 characters of FreeLLMAPI's). Its words
    past `most` go at the first bracket or sentence end: FreeLLMAPI's advice names "quotas" whatever failed, and router.dropped read it as one."""
    e, out, at = str(error or ""), "", 0
    while m := _JSON_AT.search(e, at):
        try:
            end = m.start() + json.JSONDecoder().raw_decode(e[m.start():])[1]
        except ValueError:  # (cut short)
            end = len(e)
        said = _JSON_SAYS.search(e, m.start(), end)
        words = " ".join(re.sub(r"\\[nrt]", " ", said[1]).replace('\\"', '"').split()) if said else ""
        if len(words) > most:
            words = re.split(r"\s\(|(?<=\w)\.\s", words)[0][:most]
        out, at = out + e[at:m.start()] + words, end
    return (out + e[at:]).strip().rstrip(":")


# Where a router of free tiers may have sent a question and the answer isn't one for the owner (FreeLLMAPI names the route in x-routed-via): a safety filter
# ("Safety: Safe / Categories: None" was a reply, 2026-11-29) or AI Horde, strangers' own computers with tiny and role-play models (its "auto" goes there
# once Kilo's and OVH's limits are used up, 2026-12-23). ponytail: by then the question was sent; AI Horde switched off in the router itself is what keeps it home
_NOT_AN_ANSWER = re.compile(r"^aihorde/|guard", re.I)


# Gemini's small model answers in 0.5-1 s, or not at all: on 2026-12-30 five of ten short questions hung, and each was answered within 2 s when asked again
AGAIN_S, AGAIN_MOST, AGAIN_A_MINUTE = 1.5, 3, 8  # no word in this long (a second more for every 8,000 characters to read): asked again, so often; not when this many were asked in the last minute (its free limit is 15)
_asked_at = collections.deque(maxlen=AGAIN_A_MINUTE)


async def _first_to_begin(make, every, most=AGAIN_MOST):
    """The same question put again every `every` s while none has begun to answer: the pieces of the first that begins, and the others are left. A refusal ends it (HTTP 4xx
    comes again); an overloaded service (5xx) is asked again at once. Raises the last failure when none begins."""
    async def begin(g):
        return await anext(g, None)
    waiting, why, asked = {}, None, 0
    try:
        while waiting or asked < most:
            if asked < most and (not asked or len(_asked_at) < AGAIN_A_MINUTE or time.monotonic() - _asked_at[0] > 60):
                g = make()
                waiting[asyncio.ensure_future(begin(g))], asked = g, asked + 1
                _asked_at.append(time.monotonic())
            elif not waiting:
                break
            done, _ = await asyncio.wait(waiting, timeout=every if asked < most else None, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                g = waiting.pop(t)
                try:
                    piece = t.result()
                except Exception as e:
                    why, asked = e, most if re.search(r"HTTP 4\d\d", str(e)) else asked
                    continue
                for other in waiting:
                    other.cancel()
                async with contextlib.aclosing(g):  # (left in the middle, it is closed at once)
                    if piece is not None:
                        yield piece
                        async for piece in g:
                            yield piece
                return
        raise why or RuntimeError("no answer")
    finally:
        for t in waiting:
            t.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)


async def stream(provider, model, messages, timeout=180, info=None, research=False, json_mode=False):
    """Yield text pieces of one streamed reply (_stream); Gemini's small model is asked again while it says nothing (_first_to_begin)."""
    ask = lambda: _stream(provider, model, messages, timeout, info, research, json_mode)  # noqa: E731
    pieces = _first_to_begin(ask, AGAIN_S + sum(len(str(m.get("content") or "")) for m in messages) / 8000) if provider == "gemini_api" and "-lite" in model else ask()
    async with contextlib.aclosing(pieces):
        async for piece in pieces:
            yield piece


async def _stream(provider, model, messages, timeout=180, info=None, research=False, json_mode=False):
    """Yield text pieces of one streamed reply. `messages` are Ollama-style dicts (system/user/assistant). `info`, when
    given, receives what the provider reports about the reply (a CLI: its model, token usage and cost). `research`: a
    CLI with web search may use it (Gemini, Grok). `json_mode` requests the provider's JSON response format when it has one;
    CLI output is still validated by the caller and is never treated as a tool call unless it parses as a complete object."""
    c, key = PROVIDERS[provider], key_for(provider)
    if c["style"] == "cli":
        async for piece in _cli_stream(provider, model, messages, timeout, info, research):
            yield piece
        LAST_OK[provider] = time.time()  # (it answered: the registry's last_ok_at)
        return
    if not key:
        raise RuntimeError(f"no {c['key']} configured")
    if c["style"] == "anthropic":
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        body = {"model": model, "max_tokens": 8192, "stream": True, "system": system,  # (2048 cut a detailed research answer off in the middle)
                "messages": [m for m in messages if m["role"] in ("user", "assistant")]}
        if json_mode:
            body.update(json_parameters(provider))
        url = f"{c['base']}/messages"
    else:
        n = next((i for i, m in enumerate(messages) if m["role"] != "system"), len(messages))
        if n > 1:  # the notes behind the first, in one: some models take one system message only (OVH's Qwen3.8 answered HTTP 400 seven times on 2026-12-23)
            messages = [{"role": "system", "content": "\n\n".join(m["content"] for m in messages[:n])}] + messages[n:]
        body = {"model": model, "stream": True, "messages": messages}
        if provider == "openrouter" and model.endswith(":free"):  # busy or gone: OpenRouter goes on to its router over the free ones by itself
            body["models"] = [model, "openrouter/free"]
        if json_mode:
            body.update(json_parameters(provider))
        url = f"{c['base']}/chat/completions"
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10), verify=tls()) as h:
        async with h.stream("POST", url, json=body, headers={**_headers(provider, key), "Content-Type": "application/json"}) as r:
            if r.status_code != 200:
                detail = plain_error((await r.aread())[:4000].decode(errors="replace"))[:200]
                raise RuntimeError(f"{c['label']} HTTP {r.status_code}: {detail}")
            via = r.headers.get("x-routed-via") or ""
            if _NOT_AN_ANSWER.search(via):  # (before any word: the next AI is asked)
                raise RuntimeError(f"{c['label']} sent it to {via}, which isn't for chat")
            said = time.monotonic()
            async for line in r.aiter_lines():
                # ponytail: keep-alives and reasoning-only chunks reset httpx's read timeout while no words come (2026-11-30: a reply
                # waited 20 min 33 s on a free model); words are what count. A model that thinks longer than this is cut: raise it if so.
                if time.monotonic() - said > NO_WORDS_S:
                    raise RuntimeError(f"{c['label']}: no words for {NO_WORDS_S} s")
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    j = json.loads(data)
                except ValueError:
                    continue
                if j.get("type") == "error" or j.get("error"):
                    raise RuntimeError(f"{c['label']}: {plain_error(data)[:200]}")
                piece = ((j.get("delta") or {}).get("text") if c["style"] == "anthropic"
                         else ((j.get("choices") or [{}])[0].get("delta") or {}).get("content"))
                if piece:
                    said = time.monotonic()
                    yield piece
    LAST_OK[provider] = time.time()  # (it answered: the key is proven; the registry's last_ok_at)


if __name__ == "__main__":  # python -m core.providers  -> offline self-check
    assert parse("anthropic/claude-sonnet-5") == ("anthropic", "claude-sonnet-5")
    assert parse("openrouter/x-ai/grok-4") == ("openrouter", "x-ai/grok-4")
    assert parse("gpt-oss:120b-cloud") is None and parse("auto") is None
    assert parse("kilo/kilo/kilo-auto/free") == ("kilo_free", "kilo-auto/free") and parse("kilo/kilo/nvidia/x:free") == ("kilo_free", "nvidia/x:free") \
        and parse("kilo/kilo/anthropic/claude-sonnet-5") == ("kilo", "kilo/anthropic/claude-sonnet-5"), "Kilo's free models by its gateway, the rest by its CLI"
    assert PROVIDERS["anthropic"]["style"] == "anthropic" and PROVIDERS["deepseek"]["style"] == "openai"
    assert json_parameters("anthropic")["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert json_parameters("deepseek") == {"response_format": {"type": "json_object"}}
    assert ALIASES["x"] == ("xai", None) and ALIASES["claude"][0] == "anthropic"
    import tempfile  # where a CLI is: searched once while it is there, and each time when it isn't
    _asked, _real, _kept = [], shutil.which, dict(_found)
    with tempfile.TemporaryDirectory() as _d:
        (_exe := Path(_d) / "grok.exe").write_bytes(b"MZ")
        shutil.which = lambda n, *a, **k: _asked.append(n) or (str(_exe) if _exe.exists() else None)
        try:
            _found.clear()
            assert [cli_entry("xai") for _ in range(3)] == [[str(_exe)]] * 3 and _asked == ["grok"], _asked
            _exe.unlink()
            assert cli_entry("xai") is None and not ready("xai")[0] and len(_asked) == 3, "uninstalled: noticed at once"
            _exe.write_bytes(b"MZ")
            assert cli_entry("xai") == [str(_exe)] and len(_asked) == 4, "installed again: there at once"
        finally:
            shutil.which = _real
            _found.clear()
            _found.update(_kept)
    assert not _NOT_CHAT.search("claude-sonnet-5") and _NOT_CHAT.search("text-embedding-3-large")
    # (2026-12-22) a service's raw JSON is told by its own message; cut short, twice in one line, or with none
    _far = ('turn failed: 502: {"message":"All 2 routed attempt(s) failed with upstream provider errors (error x1) (stopped early: retry time budget 45s '
            'exceeded). Most of these failures are provider-side (stale models, exhausted credits or quotas), but some providers also rejected the request","type":"provider_error"}')
    assert plain_error(_far) == "turn failed: 502: All 2 routed attempt(s) failed with upstream provider errors" == plain_error(_far[:200]), plain_error(_far)
    assert plain_error('A: {"error":{"message":"busy","code":429}}; B: {"error":"no \\"credits\\"\\n"}.') == 'A: busy; B: no "credits".', "each told, the rest kept"
    assert plain_error('X HTTP 500: {"code":5}') == "X HTTP 500" and plain_error("Kilo didn't answer within 30s.") == "Kilo didn't answer within 30s." and plain_error(None) == ""
    # (2026-12-20) a key asked of its own service before it is kept: yes, no, or not known; sent to that service alone, in a header
    _real_client, _asked = httpx.AsyncClient, []

    def _service(req):
        _asked.append((req.url.host, req.url.path, req.headers.get("authorization") or req.headers.get("x-api-key")))
        key = (_asked[-1][2] or "").removeprefix("Bearer ")
        return httpx.Response({"good": 200, "bad": 401, "geo": 403, "google": 400}.get(key, 500), text='{"error": "API key not valid"}' if key == "google" else "{}")
    httpx.AsyncClient = lambda **k: _real_client(transport=httpx.MockTransport(_service))
    try:
        _ck = lambda n, v: asyncio.run(check_key(n, v))  # noqa: E731
        assert _ck("OPENAI_API_KEY", "good") == (True, f"{PROVIDERS['openai']['label']} accepted it") and _asked == [("api.openai.com", "/v1/models", "Bearer good")], _asked
        assert _ck("ANTHROPIC_API_KEY", "bad")[0] is False and _asked[-1] == ("api.anthropic.com", "/v1/models", "bad")
        assert _ck("OPENROUTER_API_KEY", "bad")[0] is False and _asked[-1][1] == "/api/v1/key", "its model list answers anyone"
        assert _ck("GEMINI_API_KEY", "google")[0] is False and _ck("OPENAI_API_KEY", "geo")[0] is None and "403" in _ck("OPENAI_API_KEY", "geo")[1]
        assert _ck("FISH_AUDIO_API_KEY", "good") == (True, "Fish Audio accepted it") and _asked[-1] == ("api.fish.audio", "/wallet/self/api-credit", "Bearer good")
        assert _ck("FISH_AUDIO_API_KEY", "bad")[0] is False and _ck("CLOUDFLARE_API_TOKEN", "bad")[0] is None and _ck("CLOUDFLARE_API_TOKEN", "good")[0] is True
        assert _ck("GOOGLE_TTS_API_KEY", "x")[0] is None and _asked[-1][0] == "texttospeech.googleapis.com" and _asked[-1][2] is None, "its key in its own header, never the address"
        _n = len(_asked)
        assert _ck("KILO_API_KEY", "bad") == (None, None) and _ck("TYPESAFE_API_KEY", "x") == (None, None) and len(_asked) == _n, "nothing to ask: not sent anywhere"
        assert _ck("OPENAI_API_KEY", "pasted\nwrong “key”")[0] is False and len(_asked) == _n
    finally:
        httpx.AsyncClient = _real_client
    # Gemini's small model hangs now and then (2026-12-30): asked again while it says nothing, the first that begins is the answer, the others are left
    async def _hangs():
        begun, left, closed = [], [], []

        def make(*ways):
            async def one(way):
                try:
                    if way == "hang":
                        await asyncio.sleep(30)
                    if isinstance(way, Exception):
                        raise way
                    for p in way:
                        yield p
                except asyncio.CancelledError:
                    left.append(way)
                    raise
                finally:
                    closed.append(way)
            it = iter(ways)
            return lambda: begun.append(1) or one(next(it))
        said = lambda *ways: _all(_first_to_begin(make(*ways), 0.05))  # noqa: E731

        async def _all(g):
            return "".join([p async for p in g])
        _asked_at.clear()
        t0 = time.monotonic()
        assert await said(["a", "b"]) == "ab" and len(begun) == 1, "it answers: asked once"
        assert await said("hang", ["c", "d"]) == "cd" and len(begun) == 3 and left == ["hang"], (begun, left)
        assert await said(RuntimeError("Gemini HTTP 503: busy"), ["e"]) == "e" and time.monotonic() - t0 < 5
        g, closed[:] = _first_to_begin(make(["h", "i"]), 0.05), []
        assert await anext(g) == "h" and not closed
        await g.aclose()
        assert closed == [["h", "i"]], "stopped in the middle: its connection is closed at once"
        begun.clear()
        try:
            await said(RuntimeError("Gemini HTTP 429: quota"), ["f"])
            raise AssertionError("a refusal is said, not asked again")
        except RuntimeError as e:
            assert "429" in str(e) and len(begun) == 1
        _asked_at.extend([time.monotonic()] * AGAIN_A_MINUTE)
        begun.clear()
        try:
            await asyncio.wait_for(said("hang", ["g"]), 0.4)
            raise AssertionError("many asked this minute: the free limit isn't used up by asking again")
        except asyncio.TimeoutError:
            assert len(begun) == 1, begun
        _asked_at.clear()
    asyncio.run(_hangs())
    # Gemini is the owner's CLI and its Google sign-in: no key, read-only, the conversation as one prompt
    assert PROVIDERS["gemini"]["style"] == "cli" and key_for("gemini") is None and ALIASES["gemini pro"] == ("gemini", "pro")
    assert asyncio.run(pick_model("gemini")) == "flash" and asyncio.run(pick_model("gemini", "pro")) == "pro"
    t = transcript([{"role": "system", "content": "You are Monday."}, {"role": "user", "content": "hi"},
                    {"role": "assistant", "content": "Hello."}, {"role": "user", "content": "capital of France?"}])
    assert t.startswith("You are Monday.") and t.endswith("Owner: capital of France?") and "Monday: Hello." in t
    quota = ('Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 0, '
             'model: gemini-3.1-pro\nPlease retry in 7.299322488s.", "code": 429')
    assert cli_error("Gemini", quota) == "Gemini refused it: quota reached for gemini-3.1-pro (limit 0); retry in 7s.", cli_error("Gemini", quota)
    daily = "[API Error: You have exhausted your daily quota on this model.] limit: 20, model: gemini-3.8-flash\nPlease retry in 15.4s. 429"
    assert cli_error("Gemini", daily) == "Gemini's daily free quota for gemini-3.8-flash is used up (20 requests a day); it resets tomorrow."
    assert "isn't signed in" in cli_error("Gemini", "Error: GEMINI_API_KEY environment variable not found")
    unset = "Please set an Auth method in your C:\\Users\\x\\.gemini\\settings.json or specify one of the following environment variables before running: GEMINI_API_KEY"
    assert "no sign-in method chosen" in cli_error("Gemini", unset), "signed in but no method chosen is said as that, not as signed out"
    assert choose("openrouter", [{"id": "openrouter/free", "pricing": {"prompt": "0", "completion": "0"}},
                                 {"id": "openai/gpt-6", "pricing": {"prompt": "0.000002", "completion": "0.00001"}}], free=True)["id"] == "openrouter/free", \
        "a free-tier key: a model priced at nothing counts as free (2026-10-15: no ':free' ids were listed)"
    _zero_priced = {"prompt": "0", "completion": "0"}
    assert choose("openrouter", [{"id": "scaledown/toolcall-fast:free", "created": 9, "pricing": _zero_priced, "supported_parameters": ["tool_choice", "tools"]},
                                 {"id": "z-ai/glm-5.3:free", "created": 1, "pricing": _zero_priced, "supported_parameters": ["max_tokens", "tools"]}],
                  free=True)["id"] == "z-ai/glm-5.3:free", "a model that only calls tools is never the one that writes (2026-12-22)"
    assert cli_error("Gemini", "Warning: True color (24-bit) support not detected.\nSomething broke") == "Gemini: Something broke"
    assert cli_error("Gemini", "at async GeminiChat.streamWithRetries {\n  status: 503\n}") == \
        "Gemini's service is overloaded right now (HTTP 503); try again in a minute."
    trace = "\n".join(["    at process.processTicksAndRejections (node:internal/process/task_queues:105:5)"] * 40)
    assert cli_error("Gemini", 'Attempt 1 failed with status 503. Retrying with backoff... _ApiError: {"error":{"code":503}}\n' + trace) == \
        "Gemini's service is overloaded right now (HTTP 503); try again in a minute.", "the reason is above the stack trace, however long that is"
    assert cli_error("Gemini", "Error: the model returned no candidates\n" + trace + "\n  code: 'ERR_X',\n}\nNode.js v22.17.0") == \
        "Gemini: Error: the model returned no candidates", "never a stack frame, a dumped object or Node's version line"
    assert cli_error("Gemini", trace) == "Gemini: the CLI failed without saying why"
    assert cli_error("Gemini", "Error: ECONNRESET\n" + trace) == "Gemini: Error: ECONNRESET", "a one-word reason is still the reason"
    assert "google_web_search" in " ".join(PROVIDERS["gemini"]["research"]), "research may search the web, and only that"
    # Grok: the owner's grok CLI and its grok.com sign-in; events and model list as the real CLI printed them
    assert PROVIDERS["xai"]["style"] == "cli" and key_for("xai") is None and ALIASES["grok"] == ("xai", None)
    assert parse_grok_models("You are logged in with grok.com.\n\nDefault model: grok-4.7\n\nAvailable models:\n  * grok-4.7 (default)\n") == ["grok-4.7"]
    try:
        parse_grok_models("You are not authenticated.\n\nDefault model: grok-4.7")
        raise AssertionError("signed out must be said, not answered")
    except RuntimeError as e:
        assert "grok login" in str(e)
    info = {}
    evs = [{"type": "available_commands", "tools": ["todo_write"]}, {"type": "thought", "data": "The user wants ok."},
           {"type": "text", "data": "o"}, {"type": "text", "data": "k"},
           {"type": "usage", "usage": {"input_tokens": 158, "output_tokens": 27}},
           {"type": "end", "stopReason": "end_turn", "total_cost_usd": 0.0345}]
    out = [cli_event("grok", ev, info) for ev in evs]
    assert "".join(p for p, _ in out if p) == "ok" and not any(f for _, f in out), out
    assert info["usage"] == {"input_tokens": 158, "output_tokens": 27, "cost_usd": 0.0345}, info
    assert cli_event("grok", {"type": "end", "stopReason": "cancelled"})[1] == "Grok stopped: cancelled"
    a = cli_argv("xai", ["grok"], "grok-4.7", False, "p.txt")
    assert a[1:3] == ["--prompt-file", "p.txt"] and "--disable-web-search" in a and "todo_write" in a and "run_terminal_command" not in a, a
    assert cli_argv("xai", ["grok"], "grok-4.7", True, "p.txt") == a, "Grok isn't a research model: research asks it like chat"
    assert cli_argv("gemini", ["node", "g.js"], "flash", False)[-2:] == ["-p", REPLY_AS] and "plan" in cli_argv("gemini", ["n"], "flash", False)
    assert cli_event("gemini", {"type": "message", "role": "assistant", "content": "Paris."}) == ("Paris.", None)
    assert cli_error("Grok", "You are not authenticated.") == "Grok isn't signed in: run `grok login` in a terminal once."
    # Kilo and Codex (the owner, 2026-11-10: the other AIs before any model on this PC), from their real output that day
    k = cli_argv("kilo", ["node", "kilo"], "kilo/kilo-auto/free", False, "p.txt")
    assert k[:4] == ["node", "kilo", "run", REPLY_AS] and k[-2:] == ["-f", "p.txt"] and "--agent" in k and k[k.index("--agent") + 1] == "ask", \
        ("the message before -f: -f takes a list, and read the message as a file", k)
    assert cli_event("kilo", {"type": "text", "part": {"type": "text", "text": "Hello."}}) == ("Hello.", None)
    assert cli_event("kilo", {"type": "error", "error": {"name": "APIError", "data": {"message": "Your authentication token is invalid. Please sign in again.",
                                                                                      "statusCode": 401}}}) == (None, "Your authentication token is invalid. Please sign in again.")
    assert cli_error("Kilo", "", "Your authentication token is invalid. Please sign in again.") == "Kilo isn't signed in: run `kilo auth login` in a terminal once."
    x = cli_argv("codex", ["codex.exe"], "default", False)
    assert x[:3] == ["codex.exe", "exec", "--json"] and "read-only" in x and "--ephemeral" in x and x[-1] == "-" and "-m" not in x, x
    assert "-m" in cli_argv("codex", ["codex.exe"], "gpt-5.5", False), "a model only when one is pinned"
    info = {}
    assert cli_event("codex", {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "hello from codex"}}, info) == ("hello from codex", None)
    cli_event("codex", {"type": "turn.completed", "usage": {"input_tokens": 18338, "output_tokens": 8}}, info)
    assert info["usage"] == {"input_tokens": 18338, "output_tokens": 8} and cli_event("codex", {"type": "turn.failed", "error": {"message": "usage limit"}})[1] == "usage limit"
    assert cli_error("Gemini", "Error authenticating: IneligibleTierError: This client is no longer supported for Gemini Code Assist for individuals. To continue") == \
        "Gemini: This client is no longer supported for Gemini Code Assist for individuals.", "a retired client isn't a sign-in a login fixes"
    assert ALIASES["kilo"] == ("kilo", None) and ALIASES["codex"] == ("codex", None) and ALIASES["antigravity"] == ("antigravity", None)
    # Antigravity's agent CLI (agy), from its real output that day
    a = cli_argv("antigravity", ["agy.exe"], "gemini-3.8-flash-low", False, None, "Owner: hi\n\n" + REPLY_AS)
    assert a[:2] == ["agy.exe", "-p"] and a[2].endswith(REPLY_AS) and "stream-json" in a and "plan" in a and "--sandbox" in a and a[-2:] == ["--model", "gemini-3.8-flash-low"], a
    big = fit_prompt("S" * 30_000 + "THE END")
    assert len(big) < AGY_PROMPT_MAX + 100 and big.startswith("S") and big.endswith("THE END"), "a long conversation fits a command line: its start and its end"
    long = transcript([{"role": "system", "content": "S" * 9_000}, {"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"},
                       {"role": "user", "content": "What does clause 7 say?\n\n" + "file " * 10_000}])
    big = fit_prompt(long, last="What does clause 7 say?\n\n" + "file " * 10_000)  # (2026-12-23: the question itself fell in the gap)
    assert len(big) < AGY_PROMPT_MAX + 3_000 and "What does clause 7 say?" in big[-2_500:] and f"{len(long) - AGY_PROMPT_MAX:,} characters" in big, big[-400:]
    info = {}
    assert cli_event("agy", {"event": "step_update", "step_update": {"step_type": "agent_response", "state": "ACTIVE", "text_delta": "hello from"}}, info) == ("hello from", None)
    assert cli_event("agy", {"event": "result", "result": {"status": "SUCCESS", "response": "hello\n", "usage": {"input_tokens": 15169, "output_tokens": 4}}}, info) == (None, None)
    assert info["usage"] == {"input_tokens": 15169, "output_tokens": 4} and cli_event("agy", {"event": "result", "result": {"status": "FAILED", "error": {"message": "quota"}}})[1] == "quota"
    assert parse_agy_models("Fetching available models...\ngemini-3.8-flash-high\tGemini 3.8 Flash (High)\ngemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n"
                            "claude-sonnet-4-6\tClaude Sonnet 4.6 (Thinking)")[0] == "gemini-3.8-flash-low", "a quick model first"
    # Mistral: its own API, or through OpenRouter; a free-tier OpenRouter key only reaches ":free" models, and never another vendor's
    assert ALIASES["mistral"] == ("mistral", None) and PROVIDERS["mistral"]["via"][0] == "openrouter"
    listed = [{"id": "mistralai/mistral-large-4-0", "created": 3}, {"id": "nvidia/nemotron-3-ultra-550b-a55b:free", "created": 2},
              {"id": "liquid/lfm-2.5-2.6b:free", "created": 4}, {"id": "nvidia/nemotron-3.5-lightning:free", "created": 6},
              {"id": "openai/text-embedding-3:free", "created": 5}, {"id": "mistralai/mistral-medium-3-5:batch", "created": 9}]
    assert choose("openrouter", listed, "mistralai/mistral-")["id"] == "mistralai/mistral-large-4-0", "a paid key: the vendor's own model"
    assert choose("openrouter", listed, free=True)["id"] == "nvidia/nemotron-3-ultra-550b-a55b:free", "free: the bigger general model"
    try:
        choose("openrouter", listed, "mistralai/mistral-", free=True)
        raise AssertionError("no free Mistral model must be said, not replaced by another vendor's")
    except RuntimeError as e:
        assert "no free model from mistralai" in str(e) and "free-tier" in str(e)
    assert choose("mistral", [{"id": "mistral-large-latest"}, {"id": "mistral-embed"}, {"id": "mistral-small-latest", "created": 9}])["id"] == "mistral-large-latest"
    # 2026-11-20, the fast free plans: each picks a chat model from its own list, never a guard, speech or preview one
    groq = [{"id": "llama-3.3-70b-versatile", "created": 1}, {"id": "llama-3.1-8b-instant", "created": 2}, {"id": "whisper-large-v3", "created": 9},
            {"id": "meta-llama/llama-guard-4-12b", "created": 9}, {"id": "meta-llama/llama-4-scout-17b-16e-instruct", "created": 8}]
    assert choose("groq", groq)["id"] == "llama-3.3-70b-versatile", "Groq: its 70B, as preferred"
    assert choose("groq", groq[1:])["id"] == "meta-llama/llama-4-scout-17b-16e-instruct", "without it: the newest chat model, never the guard"
    assert choose("cerebras", [{"id": "llama3.1-8b", "created": 5}, {"id": "llama-3.3-70b", "created": 1}, {"id": "qwen-3-32b", "created": 9}])["id"] == "llama-3.3-70b"
    gem = [{"id": "models/gemini-2.5-flash"}, {"id": "models/gemini-2.5-flash-lite"}, {"id": "models/gemini-3.0-flash"}, {"id": "models/gemini-2.5-pro"},
           {"id": "models/gemini-3.0-flash-preview-11-2026"}, {"id": "models/gemini-2.5-flash-image"}, {"id": "models/text-embedding-004"}]
    assert choose("gemini_api", gem)["id"] == "models/gemini-3.0-flash", "the light one isn't there: the newest stable Flash"
    assert choose("gemini_api", gem + [{"id": "models/gemini-3.1-flash-lite"}, {"id": "models/gemini-3.1-flash-lite-preview"}, {"id": "models/gemini-3.8-flash"}])["id"] \
        == "models/gemini-3.1-flash-lite", "the one that answers on a free key"
    assert {ALIASES[w][0] for w in ("groq", "cerebras", "gemini api")} == {"groq", "cerebras", "gemini_api"}
    real_key = key_for
    for keys, want in (({"OPENROUTER_API_KEY"}, ("openrouter", "mistralai/mistral-")), ({"MISTRAL_API_KEY", "OPENROUTER_API_KEY"}, ("mistral", None)),
                       (set(), ("mistral", None))):
        key_for = lambda p, _k=keys: "k" if PROVIDERS[p].get("key") in _k else None  # noqa: E731
        assert via("mistral") == want, (keys, via("mistral"))
    key_for = real_key
    reg = {r["key"]: r for r in registry({"status": "offline"})}
    assert reg["ollama"]["status"] == "unavailable" and "freellmapi" in reg and "gemini" in reg
    assert all(r["status"] in ("available", "unavailable") and r["detail"] for r in reg.values()), "every row says why"
    # the authentication registry (2026-10-27): contexts kept apart, a key present is unknown until it answers, never a key's value
    from .agents import AUTH_STATUSES, CONTEXTS
    assert (reg["ollama"]["context"], reg["ollama"]["auth_status"], reg["ollama"]["last_error"], reg["ollama"]["required"]) == \
        ("local_runtime", "connection_unavailable", "offline", True) and reg["ollama"]["last_ok_at"] is None, reg["ollama"]
    assert reg["freellmapi"]["context"] == "api_key" and reg["freellmapi"]["key_env"] == "FREELLMAPI_API_KEY", reg["freellmapi"]
    assert ALIASES["freellmapi"][0] == ALIASES["free llm api"][0] == "freellmapi" and choose("freellmapi", [{"id": "fusion"}, {"id": "auto"}])["id"] == "auto"
    assert reg["gemini"]["context"] == "cli" and reg["gemini"]["key_env"] is None and (
        reg["gemini"]["remediation"] == PROVIDERS["gemini"]["login"] if reg["gemini"]["status"] == "available" else reg["gemini"]["last_error"] == "not_installed")
    assert all(r["auth_status"] in AUTH_STATUSES and r["context"] in CONTEXTS and r["checked_at"] and r["capabilities"] == "chat"
               and not r["required"] or r["key"] == "ollama" for r in reg.values()), reg
    key_for = lambda p: "sk-NEVER-SHOWN" if "key" in PROVIDERS[p] else None  # noqa: E731  (every API key present)
    reg = {r["key"]: r for r in registry({"status": "online", "models": [{"name": "m"}]})}
    assert (reg["anthropic"]["context"], reg["anthropic"]["auth_status"], reg["anthropic"]["remediation"], reg["anthropic"]["last_error"]) == \
        ("api_key", "unknown", NOT_PROVEN, None) and reg["anthropic"]["last_ok_at"] is None, "a key present isn't proven"
    assert reg["ollama"]["auth_status"] == "authenticated" and reg["ollama"]["last_ok_at"] and reg["ollama"]["remediation"] is None
    assert "NEVER-SHOWN" not in json.dumps(list(reg.values())), "never a key's value in a row"
    key_for = lambda p: None  # noqa: E731
    reg = {r["key"]: r for r in registry()}
    assert (reg["anthropic"]["auth_status"], reg["anthropic"]["last_error"]) == ("configuration_missing", "key_missing") and \
        reg["anthropic"]["remediation"].startswith("add ANTHROPIC_API_KEY=") and "ollama" not in reg, reg["anthropic"]
    assert reg["freellmapi"]["last_error"] == "key_missing" and reg["freellmapi"]["remediation"].startswith("add FREELLMAPI_API_KEY="), reg["freellmapi"]
    # an answer proves a key: the registry's last_ok_at (the stream read as the provider sends it, through a stand-in transport)
    key_for = lambda p: "k"  # noqa: E731
    _real_client = httpx.AsyncClient

    async def _sse(request):
        return httpx.Response(200, text='data: {"type":"content_block_delta","delta":{"text":"Hi"}}\n\ndata: [DONE]\n')
    httpx.AsyncClient = lambda **k: _real_client(transport=httpx.MockTransport(_sse))
    try:
        async def _answer():
            return [p async for p in stream("anthropic", "claude-x", [{"role": "user", "content": "hi"}])]
        assert asyncio.run(_answer()) == ["Hi"] and LAST_OK.get("anthropic"), LAST_OK
        assert next(r for r in registry() if r["key"] == "anthropic")["last_ok_at"] == LAST_OK["anthropic"]
        seen = []

        sent = []

        async def _oai(request):  # Groq's answer, OpenAI's stream format, to its own address with the owner's key
            seen.append((str(request.url), request.headers.get("authorization")))
            sent.append(json.loads(request.content)["messages"])
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Hi"}}]}\n\ndata: [DONE]\n')
        httpx.AsyncClient = lambda **k: _real_client(transport=httpx.MockTransport(_oai))

        async def _groq():
            return [p async for p in stream("groq", "llama-3.3-70b-versatile", [{"role": "user", "content": "hi"}])]
        assert asyncio.run(_groq()) == ["Hi"] and seen[0] == ("https://api.groq.com/openai/v1/chat/completions", "Bearer k"), seen

        async def _free():  # the owner's router on this PC: plain http on loopback, the same stream
            return [p async for p in stream("freellmapi", "auto", [{"role": "user", "content": "hi"}])]
        assert asyncio.run(_free()) == ["Hi"] and seen[-1] == ("http://127.0.0.1:3001/v1/chat/completions", "Bearer k"), seen

        async def _noted():
            return [p async for p in stream("groq", "m", [{"role": "system", "content": "a"}, {"role": "system", "content": "b"}, {"role": "user", "content": "q"}])]
        assert asyncio.run(_noted()) == ["Hi"] and sent[-1] == [{"role": "system", "content": "a\n\nb"}, {"role": "user", "content": "q"}] and \
            sent[0] == [{"role": "user", "content": "hi"}], ("one system message, whatever notes ride along", sent[-1])

        for _via, _ok in (("ovh/Qwen3Guard-Gen-8B", False), ("aihorde/koboldcpp/Llama-3.2-1B-Instruct", False), ("kilo/kilo-auto/free", True), ("ovh/gpt-oss-120b", True)):
            httpx.AsyncClient = lambda **k: _real_client(transport=httpx.MockTransport(lambda request: httpx.Response(  # noqa: B023
                200, headers={"x-routed-via": _via}, text='data: {"choices":[{"delta":{"content":"Safety: Safe"}}]}\n\ndata: [DONE]\n')))
            try:
                assert asyncio.run(_free()) == ["Safety: Safe"] and _ok, _via
            except RuntimeError as e:
                assert not _ok and _via in str(e), (_via, e)

        async def _thinking(request):  # lines, but no words (reasoning-only chunks, keep-alives): cut, never waited on for 20 min
            return httpx.Response(200, text='data: {"choices":[{"delta":{"reasoning_content":"hmm"}}]}\n\n' * 3 + "data: [DONE]\n")
        httpx.AsyncClient = lambda **k: _real_client(transport=httpx.MockTransport(_thinking))
        NO_WORDS_S, _kept_s = 0, NO_WORDS_S
        try:
            asyncio.run(_groq())
            raise AssertionError("a stream with no words must fail")
        except RuntimeError as e:
            assert "no words" in str(e), e
        finally:
            NO_WORDS_S = _kept_s
    finally:
        httpx.AsyncClient, key_for = _real_client, real_key
    print("providers self-check: OK,", ", ".join(c["label"] for c in PROVIDERS.values()))
