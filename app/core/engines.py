"""Custom engines (2026-10-13, after the owner's MausBot reference): any agent that speaks ACP (the Agent Client Protocol: JSON-RPC 2.0 over
stdio, what Hermes and OpenClaw's `openclaw acp` speak) becomes a worker Monday hands work to, from one config file, data/engines.json:

    {"openclaw": {"driver": "customAcp", "displayName": "OpenClaw", "config": {"cli": "openclaw acp"}}}

The shape is MausBot's, so an entry written for it works here. Per entry: `driver` customAcp (or acp); `config.cli` the command line;
optional `config.coding` (false: it is given no code work and needs no project), `config.mcp` (true: it gets Monday's desktop-control MCP
server, as Hermes does), `config.cwd` (the folder it always works in, whatever the task's) and `config.env` (plain variables for it, never
a key). Discovery (core/agents.py) says whether the command is really here; the worker (core/workers.py AcpEngine) drives
it exactly as Hermes; "ask OpenClaw to …", "OpenClaw, …" and "… with OpenClaw" address it by its name (address()). Nothing here signs in
for an engine or bypasses its approvals: ACP's session/request_permission reaches the owner as it does for Hermes.
Self-check: python -m core.engines
"""
import json
import os
import re
import shlex
import shutil
from pathlib import Path

from . import agents, router

FILE = "engines.json"
DRIVERS = ("customacp", "acp")
# config.cwd / config.env (2026-10-31, DeepSeek Harness: its Windows sandbox rewrites its workspace's ACLs for good, so it works in a folder
# of its own, never a project or Monday's scratch; its home and switches are variables): plain settings only, never a key
ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL", re.I)
BUILTIN = {"openclaw": ("OpenClaw", "openclaw acp"),  # engines whose ACP command Monday knows: listed when installed, no entry needed
           # 2026-12-08 (Phase 4, OpenMausBot's acp/kimi.ts, droid.ts): Kimi Code and Factory's Droid, on their own sign-ins (no ACP authenticate).
           # Not Grok Build over ACP (`grok --permission-mode default agent stdio`, acp/grok.ts): tried here on grok 1.0.46 after authenticate
           # (cached_token), a one-word turn ran its hooks and MCP servers and never answered in 120 s; Grok Build stays headless (workers.py)
           "kimi": ("Kimi Code", "kimi acp"), "droid": ("Droid (Factory)", "droid exec -o acp")}


def path_for(data_dir):
    return Path(data_dir) / FILE


# The owner's Claude skills for Monday's agent (2026-11-26, the owner: "all the things that claude can do now … except the meeting one";
# Monday has MOM). DeepSeek Harness reads Claude's own SKILL.md format from DSH_HOME/skills, one folder deep, with no way to leave one
# out, so that folder is made one link per skill (a junction: nothing copied, a plugin's update seen at the next start).
# Out too (2026-12-22, TASK-2026-0706): the skills that only explain the Claude app's own screen and browser tools (mcp__computer-use__*, Claude in
# Chrome). The harness has none of those: its screen agent read 12 KB of them first, "browsers are read-only" among it, then worked out they weren't
# about its tools. What its own are and how they go is Monday's note (workers.Acp.note).
SKILL_SKIP = re.compile(r"meeting|^(?:computer-use|built-in-browser|chrome-browser)$", re.I)
KEPT_SKILLS = Path(__file__).resolve().parent.parent / "data" / "skills"  # Monday's own copy of them (keep_skills)
SKILL_MOST = 100 * 2 ** 20  # a skill bigger than this is linked, not copied


def claude_skill_roots(home=None):
    """Where the owner's Claude skills are on this PC, theirs first: ~/.claude/skills, what Claude syncs into it, each synced plugin's
    skills, each installed plugin's (the version Claude's installed_plugins.json says it uses)."""
    c = Path(home or Path.home()) / ".claude"
    roots = [c / "skills", *sorted((c / "skills" / "synced").glob("*")), *sorted((c / "plugins" / "synced").glob("*/*/skills"))]
    try:
        installed = json.loads((c / "plugins" / "installed_plugins.json").read_text(encoding="utf-8")).get("plugins") or {}
        roots += [Path(e["installPath"]) / "skills" for es in installed.values() for e in es[:1] if e.get("installPath")]
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    return roots if home else [*roots, KEPT_SKILLS]  # (last: Claude's own, newer ones win while they are there)


def _files_of(folder):
    """{relative path: (size, when it was written)} of a skill's files; no links followed, no git history."""
    out = {}
    for at, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d != ".git" and not Path(at, d).is_junction() and not Path(at, d).is_symlink()]
        for n in names:
            st = os.stat(os.path.join(at, n))
            out[os.path.relpath(os.path.join(at, n), folder)] = (st.st_size, int(st.st_mtime))
    return out


def keep_skills(folder, roots):
    """A copy of every skill in `roots` in `folder`, the new and the changed ones only -> how many were copied. For the day the owner signs out of Claude (2026-12-27: "it should
    work after i logged out of the claude too"): what Claude fetched for its account goes with the account, and a skill that is gone there stays here."""
    folder, n = Path(folder), 0
    for name, src in found_skills(roots).items():
        dst, part, old = folder / name, folder / f".{name}.part", folder / f".{name}.old"
        try:
            has = _files_of(src)
            if src.parent == folder or sum(s for s, _t in has.values()) > SKILL_MOST or dst.is_dir() and _files_of(dst) == has:
                continue
            _clear(part)
            _clear(old)
            for rel in has:
                (part / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / rel, part / rel)
            if dst.exists():
                os.replace(dst, old)  # (whole or not at all: a file of it that is open keeps the copy as it is, 2026-12-28: half of one was deleted)
            try:
                os.replace(part, dst)
            except OSError:
                if old.exists():
                    os.replace(old, dst)
                raise
            n += 1
            _clear(old)
        except OSError as e:  # (one it can't read or that is open: next time; the others go on)
            print(f"skills: {name} wasn't copied: {type(e).__name__}", flush=True)
    return n


def _target(p):
    return os.path.normcase(os.readlink(p)).removeprefix("\\\\?\\")


def _plugin(root):
    """The name of the plugin this skills folder belongs to, "" for one of the owner's own."""
    try:
        return re.sub(r"[^\w.-]+", "-", str(json.loads((Path(root).parent / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("name") or ""))
    except (OSError, ValueError, AttributeError):
        return ""


def found_skills(roots):
    """{name: its folder}: every skill in `roots` (a folder holding SKILL.md; the first root with a name wins, another plugin's own skill of that name is "<plugin>-<name>",
    2026-12-28: "/marketing:competitive-brief" ran product management's; meeting skills stay out, and a copy that was cut off: ".x.part")."""
    want = {}
    for root in roots:
        try:
            for d in sorted(Path(root).iterdir()):
                name = d.name
                if name.startswith(".") or SKILL_SKIP.search(name) or not (d / "SKILL.md").is_file():
                    continue
                if name in want:
                    if not _plugin(root) or (d / "SKILL.md").read_bytes() == (want[name] / "SKILL.md").read_bytes():
                        continue
                    name = f"{_plugin(root)}-{name}"
                want.setdefault(name, d)
        except OSError:
            continue
    return want


def _clear(p):
    """rmtree that takes read-only files too (a git checkout's, a plugin's)."""
    def again(fn, path, _e):
        os.chmod(path, 0o700)
        fn(path)
    if os.path.lexists(p):
        shutil.rmtree(p, onexc=again)


def link_skills(folder, roots):
    """`folder` made one link per skill found in `roots` (a folder holding SKILL.md; the first root with a name wins; meeting skills stay
    out) -> the names linked. Only links are ever removed (one whose skill is gone or moved); a real folder put there is left alone."""
    if os.name != "nt":  # ponytail: junctions are Windows'; the harness runs on this PC only. Symlinks when it runs elsewhere
        return []
    import _winapi
    want = found_skills(roots)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for p in folder.iterdir():
        if p.is_junction() and (p.name not in want or _target(p) != os.path.normcase(str(want[p.name]))):
            os.rmdir(p)  # (removes the link, never what it points to)
    for name, src in want.items():
        p = folder / name
        if not os.path.lexists(p):
            try:
                _winapi.CreateJunction(str(src), str(p))
            except OSError:
                want.pop(name, None)
    return sorted(n for n in want if (folder / n).is_junction())


# Slash commands in Monday's Chat, as in Claude Code (the owner, 2026-12-03: "add it like a slash command … like we do in the claude"): "/rea …" or
# "/skill-name …" gives the request to Monday's agent, which has those skills (link_skills), with the one named.
SLASH = re.compile(r"/(?:(?P<p>[\w.-]+):)?(?P<n>[\w.-]+)(?:\s+(?P<r>.+))?", re.S)  # ("/ponytail:ponytail-review" as Claude names a plugin's)
SLASH_SHORT = {"rea": "reverse-engineer-anything"}
SLASH_AGENT = "deepseek_harness"
SLASH_LIST = ("/", "/help", "/skills")  # these alone: Monday says which there are


def slash(text, engines, roots=None):
    """'/rea what is in x.exe' -> (agent, the request with its skill), None when it is no skill's name (an ordinary sentence)."""
    m = SLASH.fullmatch((text or "").strip())
    if not m or SLASH_AGENT not in engines:
        return None
    n = SLASH_SHORT.get(m["n"].lower(), m["n"])
    have = {k.lower(): k for k in found_skills(claude_skill_roots() if roots is None else roots)}
    n = have.get(f"{m['p']}-{n}".lower()) or have.get(n.lower())
    if not n:
        return None
    return SLASH_AGENT, f"Use your skill “{n}”: read its SKILL.md first and follow it. " + (m["r"] or "Say what it does and what you need from me to start.").strip()


def slash_help(engines, roots=None):
    """What "/" alone answers."""
    if SLASH_AGENT not in engines:
        return "Slash commands need Monday's agent (DeepSeek Harness), and it isn't set up here."
    names = sorted(found_skills(claude_skill_roots() if roots is None else roots), key=str.lower)
    short = "".join(f"/{k} … ({v})\n" for k, v in SLASH_SHORT.items() if v in names)
    return f"Type / and a skill's name, then what you want. My agent does it with that skill.\n{short}{len(names)} skills: " + ", ".join(f"/{n}" for n in names)


def argv_of(cli):
    """'openclaw acp' -> the real program and its arguments ([node, script, 'acp'] for an npm shim), or None when the program isn't here."""
    try:
        words = shlex.split(cli, posix=False) if cli else []
    except ValueError:
        return None
    if not words:
        return None
    head = words[0].strip('"')
    exe = agents.npm_entry(head) or ([shutil.which(head)] if shutil.which(head) else None) or ([head] if Path(head).is_file() else None)
    return (list(exe) + [w.strip('"') for w in words[1:]]) if exe else None


def load(data_dir, builtin=True):
    """({key: {"key", "name", "cli", "argv" (None when not installed), "coding", "mcp", "source"}}, errors) from data/engines.json, plus
    the BUILTIN engines that are installed."""
    out, errors, p = {}, [], path_for(data_dir)
    raw = {}
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8")) or {}
        except ValueError as e:
            errors.append(f"{p.name}: {e}")
    for key, ent in (raw.items() if isinstance(raw, dict) else []):
        k = re.sub(r"[^a-z0-9_]+", "_", str(key).lower()).strip("_")
        if not k or not isinstance(ent, dict):
            continue
        if str(ent.get("driver", "")).lower() not in DRIVERS:
            errors.append(f"{key}: driver {ent.get('driver')!r} isn't supported (customAcp)")
            continue
        cfg = ent.get("config") or {}
        cli = str(cfg.get("cli") or "").strip()
        if not cli:
            errors.append(f"{key}: config.cli is missing")
            continue
        env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
        bad = [n for n in env if not ENV_NAME.match(str(n)) or SECRET_NAME.search(str(n))]
        if bad:  # (a key belongs in Monday's .env or the vault, never in this plain file)
            errors.append(f"{key}: config.env can't hold {', '.join(map(str, bad))} (names A-Z0-9_, and no secrets here)")
            continue
        out[k] = {"key": k, "name": str(ent.get("displayName") or key).strip()[:40], "cli": cli, "argv": argv_of(cli),
                  "coding": cfg.get("coding", True) is not False, "mcp": bool(cfg.get("mcp")), "source": p.name,
                  "think": bool(cfg.get("think")),  # a planning turn of its own before the work (workers.AcpEngine, docs/adr/0029)
                  "cwd": str(cfg["cwd"]) if cfg.get("cwd") else None, "env": {str(n): str(v) for n, v in env.items()}}
    if builtin:
        for k, (name, cli) in BUILTIN.items():
            if k not in out:
                argv = argv_of(cli)
                if argv:
                    out[k] = {"key": k, "name": name, "cli": cli, "argv": argv, "coding": True, "mcp": False, "source": "built in",
                              "cwd": None, "env": {}, "think": False}
    return out, errors


def save(data_dir, key, name, cli, coding=True, mcp=False, cwd=None, env=None):
    """Add or replace one entry in data/engines.json (MausBot's shape; other entries untouched). -> the key."""
    k = re.sub(r"[^a-z0-9_]+", "_", str(key or name).lower()).strip("_")
    if not k or k in router.AGENT_NAMES and k not in (load(data_dir)[0]):
        raise ValueError("Pick another key: that one is a built-in agent's.")
    if not str(cli or "").strip():
        raise ValueError("The engine's command line can't be empty.")
    p = path_for(data_dir)
    raw = {}
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8")) or {}
        except ValueError:
            raw = {}
    # a re-save that doesn't name them (the window's Add engine has no folder or variables) keeps the engine's own: dropping them sent
    # DeepSeek Harness back to Monday's scratch folder (its sandbox rewrites a folder's ACLs) and out of read-only (2026-11-01 audit)
    old = (raw.get(k) or {}).get("config") or {}
    cwd = old.get("cwd") if cwd is None else cwd
    env = old.get("env") if env is None else env
    if any(not ENV_NAME.match(str(n)) or SECRET_NAME.search(str(n)) for n in (env or {})):
        raise ValueError("An engine's variables are plain settings (names A-Z0-9_): a key goes in Monday's .env, never here.")
    keep = {n: v for n, v in old.items() if n not in ("cli", "coding", "mcp", "cwd", "env")}  # (think, and anything else written by hand: a re-save that doesn't name it keeps it)
    raw[k] = {"driver": "customAcp", "displayName": str(name or key).strip()[:40] or k,
              "config": {**keep, "cli": str(cli).strip(), **({"coding": False} if not coding else {}), **({"mcp": True} if mcp else {}),
                         **({"cwd": str(cwd)} if cwd else {}), **({"env": dict(env)} if env else {})}}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return k


def remove(data_dir, key):
    p = path_for(data_dir)
    raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if key not in raw:
        raise KeyError(f"No engine called {key} in {p.name}.")
    raw.pop(key)
    p.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def register(engines):
    """Every engine as an agent the router names and the coding-agent choice may pick (router.AGENT_NAMES, router.CODING_AGENTS, agents.CUSTOM)."""
    for k in list(agents.CUSTOM):  # an entry that went away is no agent any more
        if k not in engines:
            router.AGENT_NAMES.pop(k, None)
            if k in router.CODING_AGENTS:
                router.CODING_AGENTS.remove(k)
    for k, e in engines.items():
        router.AGENT_NAMES[k] = e["name"]
        if e["coding"] and k not in router.CODING_AGENTS:
            router.CODING_AGENTS.append(k)
    agents.CUSTOM = dict(engines)


def address(text, engines):
    """'ask OpenClaw to fix the tests' / 'OpenClaw, fix the tests' / 'fix the tests with OpenClaw' -> (key, 'fix the tests'), else None."""
    t = (text or "").strip()
    for k, e in engines.items():
        n = re.escape(e["name"])
        m = (re.match(rf"^(?:please\s+)?(?:ask|tell|have|get|use|let)\s+{n}\s+(?:to\s+)?(?P<r>.+)$", t, re.I)
             or re.match(rf"^{n}\s*[,:]\s*(?P<r>.+)$", t, re.I)
             or re.match(rf"^(?P<r>.+?)\s+(?:with|using|via|through)\s+{n}\s*[.!]?$", t, re.I))
        if m:
            return k, m["r"].strip(" .!")
    return None


if __name__ == "__main__":  # python -m core.engines
    import sys
    import tempfile
    assert argv_of("python -c pass")[1:] == ["-c", "pass"] and argv_of("python -c pass")[0], "a program on PATH, with its arguments"
    assert argv_of("no-such-program-xyz acp") is None and argv_of("") is None
    with tempfile.TemporaryDirectory() as d:
        eng, errs = load(d, builtin=False)
        assert eng == {} and errs == []
        path_for(d).write_text(json.dumps({"openclaw": {"driver": "customAcp", "displayName": "OpenClaw", "config": {"cli": "openclaw acp"}},
                                           "py": {"driver": "customAcp", "displayName": "Py Agent", "config": {"cli": "python -c pass", "coding": False}},
                                           "bad": {"driver": "python", "config": {"cli": "x"}}, "none": {"driver": "acp", "config": {}}}), encoding="utf-8")
        eng, errs = load(d, builtin=False)
        assert set(eng) == {"openclaw", "py"} and len(errs) == 2, (eng, errs)
        assert eng["py"]["argv"] and not eng["py"]["coding"] and eng["openclaw"]["name"] == "OpenClaw", eng
        assert eng["openclaw"]["argv"] is None or eng["openclaw"]["argv"][-1] == "acp", "installed or not, the shape holds"
        save(d, "my_bot", "My Bot", "python -c pass", coding=True, mcp=True)
        eng, _ = load(d, builtin=False)
        assert eng["my_bot"]["mcp"] and eng["my_bot"]["coding"] and json.loads(path_for(d).read_text())["my_bot"]["driver"] == "customAcp"
        assert eng["my_bot"]["cwd"] is None and eng["my_bot"]["env"] == {}, "no folder or variables of its own unless it says"
        save(d, "own", "Own Place", "python -c pass", coding=False, cwd=d, env={"DSH_HOME": d, "DSH_PERMISSION_MODE": "read-only"})
        eng, _ = load(d, builtin=False)
        assert eng["own"]["cwd"] == d and eng["own"]["env"] == {"DSH_HOME": d, "DSH_PERMISSION_MODE": "read-only"} and not eng["own"]["coding"]
        save(d, "own", "Own Place", "python -c pass", coding=False)  # the window's re-save: no folder or variables in it
        eng, _ = load(d, builtin=False)
        assert eng["own"]["cwd"] == d and eng["own"]["env"]["DSH_PERMISSION_MODE"] == "read-only", "a re-save keeps its folder and variables"
        raw = json.loads(path_for(d).read_text())
        raw["own"]["config"]["think"] = True
        path_for(d).write_text(json.dumps(raw), encoding="utf-8")
        save(d, "own", "Own Place", "python -c pass", coding=False)
        assert load(d, builtin=False)[0]["own"]["think"], "a re-save keeps its planning turn (think)"
        try:
            save(d, "leaky", "Leaky", "python -c pass", env={"DEEPSEEK_API_KEY": "sk-x"})
            raise AssertionError("a key never goes into engines.json")
        except ValueError:
            pass
        raw = json.loads(path_for(d).read_text())
        raw["hand"] = {"driver": "customAcp", "config": {"cli": "python -c pass", "env": {"MY_TOKEN": "x"}}}
        path_for(d).write_text(json.dumps(raw), encoding="utf-8")
        eng, errs = load(d, builtin=False)
        assert "hand" not in eng and any("MY_TOKEN" in e for e in errs), "one written by hand with a secret is refused, said"
        remove(d, "hand")
        remove(d, "own")
        remove(d, "my_bot")
        assert "my_bot" not in load(d, builtin=False)[0]
        try:
            save(d, "hermes", "Hermes", "x")
            raise AssertionError("a built-in agent's key must be refused")
        except ValueError:
            pass
        before = list(router.CODING_AGENTS)
        register(eng)
        assert router.AGENT_NAMES["py"] == "Py Agent" and "openclaw" in router.CODING_AGENTS and "py" not in router.CODING_AGENTS, "coding: false stays out of code work"
        assert address("ask Py Agent to tidy the desk", eng) == ("py", "tidy the desk") and address("OpenClaw, fix the tests.", eng) == ("openclaw", "fix the tests")
        assert address("fix the tests with OpenClaw", eng) == ("openclaw", "fix the tests") and address("open Notepad", eng) is None
        register({})
        assert list(router.CODING_AGENTS) == before and "py" not in router.AGENT_NAMES, "gone from the config: gone as an agent"
        # the owner's Claude skills linked into the harness's skills folder (2026-11-26): meeting ones out, theirs first, links only
        h = Path(d) / "h"
        for p in ("skills/graphify", "skills/synced/acct/pptx", "plugins/synced/acct/engineering/skills/debug",
                  "plugins/synced/acct/legal/skills/meeting-briefing", "skills/synced/acct/computer-use", "plugins/synced/acct/dup/skills/graphify", "plugins/cache/m/pony/1.0/skills/ponytail"):
            (h / ".claude" / p).mkdir(parents=True)
            (h / ".claude" / p / "SKILL.md").write_text("---\nname: x\ndescription: y\n---\n", encoding="utf-8")
        (h / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": {"pony@m": [
            {"installPath": str(h / ".claude/plugins/cache/m/pony/1.0")}]}}), encoding="utf-8")
        roots, out = claude_skill_roots(h), Path(d) / "dsh" / "skills"
        has = {SLASH_AGENT: {}}  # the slash commands (2026-12-03)
        assert slash("/debug the login page\nit loops", has, roots) == (SLASH_AGENT, "Use your skill “debug”: read its SKILL.md first and follow it. the login page\nit loops")
        assert slash("/engineering:Debug", has, roots)[1].endswith("need from me to start.") and slash("/debug x", {}, roots) is None
        for _no in ("/nothing here", "/meeting-briefing x", "/", "open /debug", "/debug/x.py is broken", "", None):
            assert slash(_no, has, roots) is None, ("an ordinary sentence, or a skill kept out", _no)
        (h / ".claude/skills/reverse-engineer-anything").mkdir()
        (h / ".claude/skills/reverse-engineer-anything/SKILL.md").write_text("x", encoding="utf-8")
        assert "“reverse-engineer-anything”" in slash("/rea what is in x.exe", has, roots)[1] and "/rea … (" in slash_help(has, roots) and "/pptx" in slash_help(has, roots)
        shutil.rmtree(h / ".claude/skills/reverse-engineer-anything")
        assert "/rea" not in slash_help(has, roots) and "isn't set up" in slash_help({}, roots)
        if os.name == "nt":
            (out / "mine").mkdir(parents=True)  # a real folder of the owner's: never touched
            _gone = Path(d) / "gone"
            _gone.mkdir()
            __import__("_winapi").CreateJunction(str(_gone), str(out / "old"))  # a link to a skill no longer found: removed
            got = link_skills(out, roots)
            assert got == ["debug", "graphify", "ponytail", "pptx"], ("every skill but the meeting one, once", got)
            assert _target(out / "graphify") == os.path.normcase(str(h / ".claude/skills/graphify")), "the owner's own skill wins a name"
            assert (out / "mine").is_dir() and not (out / "mine").is_junction() and not os.path.lexists(out / "old") and _gone.is_dir()
            assert link_skills(out, roots) == got and (out / "debug" / "SKILL.md").is_file(), "run again: the same, read through the link"
            kept = Path(d) / "kept"  # Monday's own copy, for the day Claude is signed out
            assert keep_skills(kept, roots) == 4 and keep_skills(kept, roots) == 0 and sorted(p.name for p in kept.iterdir()) == got, sorted(p.name for p in kept.iterdir())
            (h / ".claude/plugins/synced/acct/engineering/skills/debug/more.md").write_text("new", encoding="utf-8")
            assert keep_skills(kept, roots) == 1 and (kept / "debug" / "more.md").read_text() == "new", "only what changed is copied again"
            _pm, _ro = h / ".claude/plugins/synced/acct/product", kept / "debug" / "more.md"  # another plugin's skill of the same name; a read-only file; a file that is open
            (_pm / "skills/debug").mkdir(parents=True)
            (_pm / ".claude-plugin").mkdir()
            (_pm / ".claude-plugin/plugin.json").write_text('{"name": "product"}', encoding="utf-8")
            (_pm / "skills/debug/SKILL.md").write_text("the product's", encoding="utf-8")
            roots = claude_skill_roots(h)
            assert "“product-debug”" in slash("/product:debug x", has, roots)[1] and "“debug”" in slash("/engineering:debug x", has, roots)[1] and "“debug”" in slash("/debug x", has, roots)[1]
            shutil.rmtree(_pm)
            roots = claude_skill_roots(h)
            os.chmod(_ro, 0o400)
            (h / ".claude/plugins/synced/acct/engineering/skills/debug/more.md").write_text("newer", encoding="utf-8")
            with open(kept / "debug" / "SKILL.md"):
                assert keep_skills(kept, roots) == 0 and _ro.read_text() == "new", "open elsewhere: the copy stays whole"
            (kept / ".half.part").mkdir(exist_ok=True)
            (kept / ".half.part" / "SKILL.md").write_text("x", encoding="utf-8")
            assert keep_skills(kept, roots) == 1 and _ro.read_text() == "newer" and not [k for k in found_skills([kept]) if k.startswith(".")]
            shutil.rmtree(h / ".claude/plugins/synced")
            assert keep_skills(kept, [*roots, kept]) == 0 and link_skills(out, [*roots, kept]) == got, "signed out: every skill is still there"
            assert _target(out / "debug") == os.path.normcase(str(kept / "debug")) and slash("/debug x", has, [*roots, kept])[0] == SLASH_AGENT
            assert claude_skill_roots()[-1] == KEPT_SKILLS
            assert link_skills(out, roots[:1]) == ["graphify"] and (kept / "debug").is_dir(), \
                "a skill gone from the roots: its link goes, the skill itself stays"
    print("engines self-check: OK", f"(built in: {', '.join(BUILTIN)})")
    sys.exit(0)
