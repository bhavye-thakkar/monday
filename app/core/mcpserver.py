"""A custom MCP server of the owner's: one spec (mcp-server.json) served over MCP with the official Python SDK (docs/adr/0016).

The builder (core/mcpbuild.py) copies this file as server.py into every project it makes, and it runs on its own there: any MCP client can
start it (`python server.py`: stdio; `--http PORT`: Streamable HTTP at /mcp; `--sse PORT`: the legacy SSE transport at /sse). It imports
only the standard library, `mcp` and `jsonschema`, never Monday.

What a tool does is declared, not generated: its `kind` and `config` in the spec (KINDS). Every call's arguments are checked against the
tool's input schema, every call is bounded (TOOL_TIMEOUT_S), and nothing runs a shell: `http` reaches only the spec's base URL, `sqlite`
reads through a read-only connection unless the tool says write, `files` stays under its root, `fetch` refuses this computer's and
private addresses unless the spec allows a host, `python` runs only when the spec opts in (allow_python). A failure comes back as a tool
error (isError) the caller's model can read, and the server stays up. HTTP and SSE ask for `Authorization: Bearer <MCP_AUTH_TOKEN>` when
that variable is set.

  python server.py [--http PORT | --sse PORT] [--host HOST] [--spec PATH]   serve the spec
  python server.py --check [--spec PATH]                                    check the spec (with no spec beside it: this file's self-check)
"""
import argparse
import asyncio
import hmac
import html.parser
import importlib.util
import inspect
import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC_FILE = "mcp-server.json"
TOOL_TIMEOUT_S = 30.0
RESULT_MAX = 100_000          # characters of a result's text
FETCH_MAX = 3_000_000         # bytes of a page or a response read
ROWS_MAX = 500
FILE_MAX = 200_000            # characters of a file read
LIST_MAX = 500                # entries of a folder listed
SEARCH_FILES_MAX = 2000       # files a search reads at most
SEARCH_FILE_BYTES = 2_000_000
SEARCH_HITS_MAX = 100
LINKS_MAX = 200
WORKFLOW_STEPS_MAX = 10
KINDS = ("text", "http", "sqlite", "files", "fetch", "workflow", "python")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")   # a tool's or a prompt's name (MCP 2025-11-25's tool names)
SLUG = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
URI = re.compile(r"^[a-z][a-z0-9+.-]*://\S+$")
PLACE = re.compile(r"\{(\w+)\}")
WHOLE = re.compile(r"^\{(\w+)\}$")
ENV_REF = re.compile(r"\$\{env:([A-Z_][A-Z0-9_]*)\}")
SQL_PARAM = re.compile(r"(?<!:):(\w+)")
UA = "MondayMCP/1.0 (+a custom MCP server)"


class ToolError(Exception):
    """A tool's failure, said to the caller as a tool error (isError), never a crash."""


def fill(template, values, quote=None):
    """{name} placeholders from values (a missing one is empty). Names only: str.format would let an argument reach into attributes."""
    def one(m):
        v = values.get(m.group(1))
        v = "" if v is None else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        return quote(v) if quote else v
    return PLACE.sub(one, str(template))


def fill_deep(obj, values):
    """A body or a workflow step's arguments with {name} filled in; a value that is exactly "{name}" keeps that argument's own type."""
    if isinstance(obj, str):
        m = WHOLE.match(obj)
        return values.get(m.group(1)) if m else fill(obj, values)
    if isinstance(obj, dict):
        return {k: fill_deep(v, values) for k, v in obj.items()}
    if isinstance(obj, list):
        return [fill_deep(v, values) for v in obj]
    return obj


def env_fill(text, env=None):
    env = os.environ if env is None else env
    return ENV_REF.sub(lambda m: env.get(m.group(1), ""), str(text))


def schema_errors(schema, value):
    """What is wrong with value under schema, in words ([] = valid); the schema's own draft (2020-12 when it names none)."""
    from jsonschema.validators import validator_for
    v = validator_for(schema)(schema)
    errs = sorted(v.iter_errors(value), key=lambda e: [str(x) for x in e.absolute_path])
    return [f"{'/'.join(map(str, e.absolute_path)) or 'arguments'}: {e.message}" for e in errs][:10]


def _props(t):
    return set(((t.get("input_schema") or {}).get("properties") or {}).keys())


def kind_problems(t, spec, base):
    """What a tool's kind needs that its config lacks."""
    k, c, cfg, out = t.get("kind"), t.get("config") or {}, spec.get("config") or {}, []
    if k not in KINDS:
        return [f"kind must be one of {', '.join(KINDS)}."]
    if not isinstance(c, dict):
        return ["config must be an object."]
    props = _props(t)

    def undeclared(*texts):
        used = {n for x in texts for n in PLACE.findall(json.dumps(x) if not isinstance(x, str) else x)}
        return [f"{{{n}}} is used but isn't a property of input_schema." for n in sorted(used - props - {"previous"})]

    if k == "text":
        if not isinstance(c.get("template"), str):
            out.append("a text tool needs config.template.")
        out += undeclared(c.get("template") or "")
    elif k == "http":
        if str(c.get("method", "GET")).upper() not in METHODS:
            out.append(f"config.method must be one of {', '.join(METHODS)}.")
        if not re.match(r"^(?:https?://[^/\s]+|\$\{env:[A-Z_][A-Z0-9_]*\})", str(c.get("base_url") or cfg.get("base_url") or "")):
            out.append("an http tool needs a base_url (config.base_url or the server's config.base_url), http:// or https://.")
        out += undeclared(c.get("path") or "", c.get("query") or {}, c.get("body") if isinstance(c.get("body"), (dict, list, str)) and c.get("body") != "args" else "")
    elif k == "sqlite":
        sql = str(c.get("sql") or "").strip()
        if not (c.get("database") or cfg.get("database")):
            out.append("a sqlite tool needs a database (config.database or the server's config.database).")
        if not sql:
            out.append("a sqlite tool needs config.sql.")
        elif not c.get("write") and not re.match(r"^(?:select|with)\b", re.sub(r"^\s*(?:--[^\n]*\n\s*)*", "", sql), re.I):
            out.append("config.sql must be a SELECT (or WITH … SELECT) unless the tool says \"write\": true.")
        out += [f":{n} is used but isn't a property of input_schema." for n in sorted(set(SQL_PARAM.findall(sql)) - props)]
    elif k == "files":
        if not (c.get("root") or cfg.get("root")):
            out.append("a files tool needs a root folder (config.root or the server's config.root).")
        if c.get("op") not in ("list", "read", "search"):
            out.append("config.op must be list, read or search.")
    elif k == "fetch":
        if c.get("op", "text") not in ("text", "links"):
            out.append("config.op must be text or links.")
        if "url" not in props:
            out.append("a fetch tool takes its address in a `url` property.")
    elif k == "workflow":
        steps = c.get("steps")
        tools = {x.get("name"): x for x in spec.get("tools") or [] if isinstance(x, dict)}
        if not isinstance(steps, list) or not 1 <= len(steps) <= WORKFLOW_STEPS_MAX:
            out.append(f"config.steps must list 1 to {WORKFLOW_STEPS_MAX} steps.")
        for i, st in enumerate(steps if isinstance(steps, list) else []):
            sub = tools.get((st or {}).get("tool"))
            if not sub or sub is t or sub.get("kind") == "workflow":
                out.append(f"step {i + 1}: names another tool of this server (not a workflow).")
            out += undeclared((st or {}).get("arguments") or {})
    elif k == "python":
        if not spec.get("allow_python"):
            out.append("python tools run your own code: the spec must say \"allow_python\": true.")
        mod = Path(str(c.get("module") or ""))
        if not c.get("module") or mod.is_absolute() or ".." in mod.parts:
            out.append("config.module must be a file inside the project (tools/<name>.py).")
        elif not (Path(base) / mod).is_file():
            out.append(f"{mod} doesn't exist yet.")
        if not re.match(r"^[A-Za-z_]\w*$", str(c.get("function", "run"))):
            out.append("config.function must be a Python function's name.")
    return out


def validate(spec, base=HERE):
    """Problems with a spec, in words ([] = it can be served)."""
    from jsonschema.exceptions import SchemaError
    from jsonschema.validators import validator_for
    if not isinstance(spec, dict):
        return ["The spec must be a JSON object."]
    p = []
    if not SLUG.match(str(spec.get("slug") or "")):
        p.append("slug: lowercase letters, digits, - or _, starting with a letter (at most 64).")
    if not str(spec.get("name") or "").strip():
        p.append("name: give the server a name.")
    if not isinstance(spec.get("config", {}), dict):
        p.append("config must be an object.")
    for i, e in enumerate(spec.get("env") or []):
        if not isinstance(e, dict) or not ENV_NAME.match(str(e.get("name") or "")):
            p.append(f"env[{i}]: a variable's name in capitals (A-Z, 0-9, _).")
    tools, names = spec.get("tools") or [], set()
    if not isinstance(tools, list):
        p.append("tools must be a list.")
        tools = []
    for i, t in enumerate(tools):
        w = f"tools[{i}]" + (f" {t.get('name')}" if isinstance(t, dict) and t.get("name") else "")
        if not isinstance(t, dict):
            p.append(f"{w}: must be an object.")
            continue
        n = str(t.get("name") or "")
        if not NAME.match(n):
            p.append(f"{w}: a name of 1-128 letters, digits, _ - or .")
        elif n in names:
            p.append(f"{w}: another tool has this name.")
        names.add(n)
        if not str(t.get("description") or "").strip():
            p.append(f"{w}: say what it does: models choose tools by their descriptions.")
        for key in ("input_schema", "output_schema"):
            s = t.get(key)
            if s is None and key == "output_schema":
                continue
            if not isinstance(s, dict) or s.get("type") != "object":
                p.append(f"{w}: {key} must be a JSON Schema with \"type\": \"object\".")
                continue
            try:
                validator_for(s).check_schema(s)
            except SchemaError as e:
                p.append(f"{w}: {key} isn't a valid JSON Schema: {e.message}")
        if isinstance(t.get("timeout_s"), (int, float)) and not 0 < t["timeout_s"] <= 600:
            p.append(f"{w}: timeout_s between 0 and 600 seconds.")
        p += [f"{w}: {x}" for x in kind_problems(t, spec, base)]
    uris = set()
    for i, r in enumerate(spec.get("resources") or []):
        w = f"resources[{i}]"
        if not isinstance(r, dict) or not URI.match(str(r.get("uri") or "")):
            p.append(f"{w}: a uri like notes://readme.")
            continue
        if r["uri"] in uris:
            p.append(f"{w}: another resource has this uri.")
        uris.add(r["uri"])
        if r.get("kind", "text") not in ("text", "file", "sqlite_schema"):
            p.append(f"{w}: kind must be text, file or sqlite_schema.")
        if r.get("kind") == "file" and not r.get("path"):
            p.append(f"{w}: a file resource needs a path.")
    pnames = set()
    for i, pr in enumerate(spec.get("prompts") or []):
        w = f"prompts[{i}]"
        if not isinstance(pr, dict) or not NAME.match(str(pr.get("name") or "")):
            p.append(f"{w}: a name of 1-128 letters, digits, _ - or .")
            continue
        if pr["name"] in pnames:
            p.append(f"{w}: another prompt has this name.")
        pnames.add(pr["name"])
        args = {a.get("name") for a in pr.get("arguments") or [] if isinstance(a, dict)}
        if not isinstance(pr.get("template"), str) or not pr["template"].strip():
            p.append(f"{w}: a template (the message it makes).")
        else:
            p += [f"{w}: {{{n}}} isn't one of its arguments." for n in sorted(set(PLACE.findall(pr["template"])) - args)]
    return p


# -- what each kind does -------------------------------------------------------------------------------------------------------------
def public_url(url, allow=()):
    """url if it may be fetched: http(s), and not this computer or a private network unless its host is allowed. Raises ToolError."""
    u = urllib.parse.urlsplit(str(url))
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ToolError("Only http:// and https:// addresses can be fetched.")
    if u.hostname in allow:
        return url
    try:  # ponytail: resolved once here and again by urllib (a DNS answer that changes in between isn't caught); pin the address if it matters
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ToolError(f"{u.hostname} wasn't found.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise ToolError(f"Refused: {u.hostname} is this computer or a private network.")
    return url


class _Checked(urllib.request.HTTPRedirectHandler):
    """Redirects followed only where the first address could go: a public page can't bounce a fetch onto this computer."""

    def __init__(self, check):
        super().__init__()
        self.check = check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.check(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url, method="GET", headers=None, data=None, timeout=TOOL_TIMEOUT_S, check=None):
    """(status, content type, text) of one request; a 4xx/5xx is a ToolError with what the server said."""
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": UA, **(headers or {})})
    opener = urllib.request.build_opener(_Checked(check or (lambda u: u)))
    try:
        with opener.open(req, timeout=timeout) as r:
            body = r.read(FETCH_MAX)
            ctype = r.headers.get("content-type", "")
            status = r.status
    except urllib.error.HTTPError as e:
        raise ToolError(f"HTTP {e.code} from {urllib.parse.urlsplit(url).hostname}: {e.read(500).decode('utf-8', 'replace').strip()}")
    except urllib.error.URLError as e:
        raise ToolError(f"Couldn't reach {urllib.parse.urlsplit(url).hostname}: {e.reason}")
    charset = re.search(r"charset=([\w-]+)", ctype)
    return status, ctype, body.decode(charset.group(1) if charset else "utf-8", "replace")


class _Page(html.parser.HTMLParser):
    """A page's readable text (headings and list items marked as in markdown), its title and its links."""
    SKIP = {"script", "style", "noscript", "template", "svg", "head", "iframe"}
    BLOCK = {"p", "div", "br", "li", "tr", "section", "article", "header", "footer", "pre", "table", "ul", "ol", "main", "nav", "aside",
             "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "form", "dd", "dt"}

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.out, self.links, self.title = base, [], [], ""
        self._skip, self._in_title, self._href, self._atext = 0, False, None, []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.out.append("\n")
        if not self._skip and re.match(r"^h[1-6]$", tag):
            self.out.append("#" * int(tag[1]) + " ")
        if not self._skip and tag == "li":
            self.out.append("- ")
        if tag == "a":
            self._href, self._atext = dict(attrs).get("href"), []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False
        if tag == "a" and self._href and not self._href.startswith(("javascript:", "mailto:", "#")):
            self.links.append({"url": urllib.parse.urljoin(self.base, self._href), "text": " ".join("".join(self._atext).split())[:200]})
            self._href = None
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, d):
        if self._in_title:
            self.title += d
        if self._skip:
            return
        self.out.append(d)
        if self._href is not None:
            self._atext.append(d)

    def text(self):
        lines = [" ".join(l.split()) for l in "".join(self.out).splitlines()]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(l for l in lines if l not in ("#", "##", "###", "-")).strip())


class Runtime:
    """The spec's tools, resources and prompts, run."""

    def __init__(self, spec, base=HERE):
        self.spec, self.base = spec, Path(base)
        self.config = spec.get("config") or {}
        self.tools = {t["name"]: t for t in spec.get("tools") or []}

    def _cfg(self, t, key):
        return (t.get("config") or {}).get(key) or self.config.get(key)

    def _path(self, value):
        p = Path(env_fill(value)).expanduser()
        return p if p.is_absolute() else (self.base / p)

    @staticmethod
    def annotations(t):
        """What a kind does, as MCP's hints, under the spec's own (the owner's word wins on their server)."""
        k, c = t.get("kind"), t.get("config") or {}
        method = str(c.get("method", "GET")).upper()
        read = k in ("text", "files", "fetch") or (k == "sqlite" and not c.get("write")) or (k == "http" and method == "GET")
        rewrites = bool(re.search(r"\b(?:delete|update|replace|drop|truncate|alter)\b", str(c.get("sql") or ""), re.I))  # (an INSERT only adds)
        hints = {"read_only_hint": read, "destructive_hint": (k == "sqlite" and bool(c.get("write")) and rewrites) or (k == "http" and method == "DELETE"),
                 "idempotent_hint": read or (k == "http" and method in ("PUT", "DELETE")), "open_world_hint": k in ("http", "fetch")}
        return {**hints, **(t.get("annotations") or {})}

    def tool_list(self):
        import mcp_types as types
        return [types.Tool(name=t["name"], title=t.get("title"), description=t.get("description"), input_schema=t["input_schema"],
                           output_schema=t.get("output_schema"), annotations=types.ToolAnnotations(**self.annotations(t)))
                for t in self.tools.values()]

    async def call(self, name, args):
        """One tools/call: checked, bounded, answered (a tool error is a result with isError, never an exception)."""
        import mcp_types as types

        def error(text):
            return types.CallToolResult(content=[types.TextContent(text=text)], is_error=True)
        t = self.tools.get(name)
        if t is None:
            return error(f"This server has no tool called {name}.")
        errs = schema_errors(t["input_schema"], args)
        if errs:
            return error("Invalid arguments: " + "; ".join(errs))
        limit, started = float(t.get("timeout_s") or TOOL_TIMEOUT_S), time.monotonic()
        try:
            text, data = await asyncio.wait_for(self.run(t, args), limit)
        except asyncio.TimeoutError:
            return self._said(name, started, error(f"{name} took longer than {limit:g} s and was stopped."))
        except ToolError as e:
            return self._said(name, started, error(str(e)))
        except Exception as e:  # a bug in a python tool or a library: the caller reads it, the server goes on
            return self._said(name, started, error(f"{name} failed: {type(e).__name__}: {e}"))
        if t.get("output_schema"):
            data = data if isinstance(data, dict) else {"result": text}
            bad = schema_errors(t["output_schema"], data)
            if bad:
                return self._said(name, started, error("The result didn't match the tool's output schema: " + "; ".join(bad)))
            return self._said(name, started, types.CallToolResult(
                content=[types.TextContent(text=json.dumps(data, ensure_ascii=False)[:RESULT_MAX])], structured_content=data))
        return self._said(name, started, types.CallToolResult(content=[types.TextContent(text=(text or "")[:RESULT_MAX] or "(nothing)")],
                                                              structured_content=data if isinstance(data, dict) else None))

    @staticmethod
    def _said(name, started, result):
        print(f"{time.strftime('%H:%M:%S')} {name}: {'error' if result.is_error else 'ok'} in {round((time.monotonic() - started) * 1000)} ms",
              file=sys.stderr, flush=True)
        return result

    async def run(self, t, args):
        """-> (text, structured data or None)."""
        k, c = t["kind"], t.get("config") or {}
        if k == "text":
            return fill(c["template"], args), None
        if k == "http":
            return await asyncio.to_thread(self._http, t, c, args)
        if k == "sqlite":
            return await asyncio.to_thread(self._sqlite, t, c, args)
        if k == "files":
            return await asyncio.to_thread(self._files, t, c, args)
        if k == "fetch":
            return await asyncio.to_thread(self._fetch, c, args)
        if k == "workflow":
            return await self._workflow(c, args)
        if k == "python":
            return await self._python(c, args)
        raise ToolError(f"Unknown kind {k}.")

    def _http(self, t, c, args):
        base = env_fill(self._cfg(t, "base_url")).rstrip("/")
        if not re.match(r"^https?://[^/\s]+", base):
            raise ToolError("This server's base address isn't set (its .env, or the variable Monday passes).")
        method = str(c.get("method", "GET")).upper()
        url = base + fill(c.get("path") or "", args, quote=lambda v: urllib.parse.quote(v, safe=""))
        query = {k: fill(v, args) for k, v in (c.get("query") or {}).items()}
        query = {k: v for k, v in query.items() if v != ""}
        if query:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query)
        headers = {k: env_fill(v) for k, v in {**(self.config.get("headers") or {}), **(c.get("headers") or {})}.items()}
        headers = {k: v for k, v in headers.items() if v.strip() and v.strip().lower() not in ("bearer", "token", "basic")}  # (a token not set: not sent)
        body = c.get("body")
        data = None
        if method != "GET" and body is not None:
            data = json.dumps(args if body == "args" else fill_deep(body, args), ensure_ascii=False).encode()
            headers.setdefault("Content-Type", "application/json")
        host = urllib.parse.urlsplit(base).netloc

        def same_host(u):
            if urllib.parse.urlsplit(u).netloc != host:
                raise ToolError(f"Refused a redirect away from {host}.")
            return u
        status, ctype, text = _get(url, method, headers, data, float(t.get("timeout_s") or TOOL_TIMEOUT_S), check=same_host)
        if "json" in ctype:
            try:
                data = json.loads(text)
                return json.dumps(data, ensure_ascii=False, indent=1), data if isinstance(data, dict) else {"items": data}
            except ValueError:
                pass
        return text, None

    def _sqlite(self, t, c, args):
        db = self._path(self._cfg(t, "database"))
        if not db.is_file():
            raise ToolError(f"The database {db.name} isn't there.")
        write, sql = bool(c.get("write")), str(c["sql"])
        con = sqlite3.connect(f"{db.as_uri()}?mode={'rw' if write else 'ro'}", uri=True, timeout=5)
        try:
            if not write:
                con.execute("PRAGMA query_only = ON")  # (and the connection is read-only: two locks on one door)
            cur = con.execute(sql, {n: args.get(n) for n in SQL_PARAM.findall(sql)})
            if write:
                con.commit()
                return f"{cur.rowcount} row(s) changed.", {"changed": cur.rowcount}
            cols = [d[0] for d in cur.description or []]
            rows = [dict(zip(cols, r)) for r in cur.fetchmany(ROWS_MAX)]
            return json.dumps(rows, ensure_ascii=False, default=str, indent=1), {"rows": rows, "count": len(rows)}
        except sqlite3.Error as e:
            raise ToolError(f"The database said: {e}")
        finally:
            con.close()

    def _inside(self, root, rel):
        p = (root / str(rel or "")).resolve()
        if p != root and root not in p.parents:
            raise ToolError("Refused: that is outside the folder this server may read.")
        return p

    def _files(self, t, c, args):
        root = self._path(self._cfg(t, "root")).resolve()
        if not root.is_dir():
            raise ToolError(f"The folder {root} isn't there.")
        op = c["op"]
        if op == "list":
            p = self._inside(root, args.get("path"))
            if not p.is_dir():
                raise ToolError("That isn't a folder.")
            items = [{"name": x.name, "type": "folder" if x.is_dir() else "file", "size": x.stat().st_size if x.is_file() else None}
                     for x in sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))[:LIST_MAX]]
            return "\n".join(f"{i['name']}{'/' if i['type'] == 'folder' else ''}" for i in items) or "(empty)", {"items": items}
        if op == "read":
            p = self._inside(root, args.get("path"))
            if not p.is_file():
                raise ToolError("That isn't a file.")
            return p.read_text("utf-8", "replace")[:FILE_MAX], None
        q = str(args.get("query") or "").lower()
        if not q:
            raise ToolError("Say what to search for.")
        hits, seen = [], 0
        for p in sorted(root.rglob(str(args.get("glob") or "*"))):
            if not p.is_file() or p.stat().st_size > SEARCH_FILE_BYTES:
                continue
            seen += 1
            if seen > SEARCH_FILES_MAX or len(hits) >= SEARCH_HITS_MAX:
                break
            try:
                lines = p.read_text("utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue  # (a binary file)
            for n, line in enumerate(lines, 1):
                if q in line.lower():
                    hits.append({"path": str(p.relative_to(root)), "line": n, "text": line.strip()[:300]})
                    if len(hits) >= SEARCH_HITS_MAX:
                        break
        return "\n".join(f"{h['path']}:{h['line']}: {h['text']}" for h in hits) or "Nothing found.", {"hits": hits}

    def _fetch(self, c, args):
        allow = tuple(c.get("allow_hosts") or ())
        url = public_url(args["url"], allow)
        _status, ctype, text = _get(url, check=lambda u: public_url(u, allow))
        page = _Page(url)
        if "html" in ctype or text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
            page.feed(text)
            page.close()
        else:
            page.out = [text]
        if c.get("op", "text") == "links":
            seen, links = set(), []
            for l in page.links:
                if l["url"] not in seen and l["url"].startswith(("http://", "https://")):
                    seen.add(l["url"])
                    links.append(l)
            links = links[:LINKS_MAX]
            return "\n".join(f"{l['text'] or '(no text)'}: {l['url']}" for l in links) or "No links.", {"links": links}
        title = " ".join(page.title.split())
        return (f"# {title}\n\n" if title else "") + page.text()[:RESULT_MAX], None

    async def _workflow(self, c, args):
        prev, done = "", []
        for st in c["steps"]:
            sub = self.tools[st["tool"]]
            a = fill_deep(st.get("arguments") or {}, {**args, "previous": prev})
            errs = schema_errors(sub["input_schema"], a)
            if errs:
                raise ToolError(f"Step {len(done) + 1} ({sub['name']}) got invalid arguments: " + "; ".join(errs))
            prev, _ = await self.run(sub, a)
            done.append({"tool": sub["name"], "result": prev[:2000]})
        return prev, {"steps": done}

    async def _python(self, c, args):
        if not self.spec.get("allow_python"):
            raise ToolError("This server's spec doesn't allow python tools.")
        path = self.base / c["module"]
        mod_spec = importlib.util.spec_from_file_location(f"mcp_tool_{path.stem}", path)
        mod = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(mod)
        fn = getattr(mod, c.get("function", "run"))
        r = await fn(**args) if inspect.iscoroutinefunction(fn) else await asyncio.to_thread(fn, **args)
        if isinstance(r, (dict, list)):
            return json.dumps(r, ensure_ascii=False, default=str, indent=1), r if isinstance(r, dict) else {"items": r}
        return "" if r is None else str(r), None

    # -- resources and prompts ---------------------------------------------------------------------------------------------------------
    def resource_list(self):
        import mcp_types as types
        return [types.Resource(uri=r["uri"], name=r.get("name") or r["uri"], description=r.get("description"),
                               mime_type=r.get("mime_type") or "text/plain") for r in self.spec.get("resources") or []]

    def read(self, uri):
        r = next((x for x in self.spec.get("resources") or [] if x.get("uri") == uri), None)
        if r is None:
            raise ToolError(f"No resource {uri}.")
        k = r.get("kind", "text")
        if k == "file":
            p = self._path(r["path"])
            return p.read_text("utf-8", "replace")[:FILE_MAX] if p.is_file() else f"({p.name} isn't there)"
        if k == "sqlite_schema":
            db = self._path(self.config.get("database") or r.get("database") or "")
            if not db.is_file():
                return "(no database yet)"
            con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
            try:
                return "\n\n".join(s for (s,) in con.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name")) or "(empty)"
            finally:
                con.close()
        return str(r.get("text") or "")

    def prompt_list(self):
        import mcp_types as types
        return [types.Prompt(name=p["name"], description=p.get("description"),
                             arguments=[types.PromptArgument(name=a["name"], description=a.get("description"), required=bool(a.get("required")))
                                        for a in p.get("arguments") or []]) for p in self.spec.get("prompts") or []]

    def prompt(self, name, args):
        import mcp_types as types
        p = next((x for x in self.spec.get("prompts") or [] if x.get("name") == name), None)
        if p is None:
            raise ToolError(f"No prompt {name}.")
        missing = [a["name"] for a in p.get("arguments") or [] if a.get("required") and not (args or {}).get(a["name"])]
        if missing:
            raise ToolError(f"The prompt {name} needs: {', '.join(missing)}.")
        return types.GetPromptResult(description=p.get("description"), messages=[
            types.PromptMessage(role="user", content=types.TextContent(text=fill(p["template"], args or {})))])


def build(spec, base=HERE):
    """The SDK's low-level Server for the spec: only the parts the spec has, so its capabilities say what it really offers."""
    import mcp_types as types
    from mcp.server.lowlevel import Server
    from mcp.shared.exceptions import MCPError
    rt = Runtime(spec, base)

    def invalid(e):
        return MCPError(code=types.INVALID_PARAMS, message=str(e))

    async def list_tools(_ctx, _params):
        return types.ListToolsResult(tools=rt.tool_list())

    async def call_tool(_ctx, params):
        return await rt.call(params.name, params.arguments or {})

    async def list_resources(_ctx, _params):
        return types.ListResourcesResult(resources=rt.resource_list())

    async def read_resource(_ctx, params):
        try:
            text = await asyncio.to_thread(rt.read, str(params.uri))
        except ToolError as e:
            raise invalid(e)
        r = next(x for x in spec.get("resources") or [] if x.get("uri") == str(params.uri))
        return types.ReadResourceResult(contents=[types.TextResourceContents(uri=str(params.uri), mime_type=r.get("mime_type") or "text/plain", text=text)])

    async def list_prompts(_ctx, _params):
        return types.ListPromptsResult(prompts=rt.prompt_list())

    async def get_prompt(_ctx, params):
        try:
            return rt.prompt(params.name, params.arguments or {})
        except ToolError as e:
            raise invalid(e)

    handlers = {}
    if spec.get("tools"):
        handlers.update(on_list_tools=list_tools, on_call_tool=call_tool)
    if spec.get("resources"):
        handlers.update(on_list_resources=list_resources, on_read_resource=read_resource)
    if spec.get("prompts"):
        handlers.update(on_list_prompts=list_prompts, on_get_prompt=get_prompt)
    server = Server(spec["slug"], version=str(spec.get("version") or "0.1.0"), title=spec.get("name"), description=spec.get("description"),
                    instructions=spec.get("instructions"), get_tool_input_schema=lambda n: (rt.tools.get(n) or {}).get("input_schema"), **handlers)
    server.runtime = rt
    return server


# -- transports ------------------------------------------------------------------------------------------------------------------------
def bearer(app, token):
    """The ASGI app behind `Authorization: Bearer <token>` (none set: open, as on stdio)."""
    if not token:
        return app
    want = f"Bearer {token}".encode()

    async def guarded(scope, receive, send):
        if scope["type"] == "http" and not hmac.compare_digest(dict(scope.get("headers") or []).get(b"authorization", b""), want):
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b'Bearer realm="mcp"')]})
            await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
            return
        await app(scope, receive, send)
    return guarded


def _local_security(host):
    from mcp.server.transport_security import TransportSecuritySettings
    if host in ("127.0.0.1", "localhost", "::1"):  # (the SDK's own default for a loopback server: no DNS rebinding from a web page)
        return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
                                         allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"])
    return None


async def serve_stdio(server):
    from mcp.server.stdio import stdio_server
    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())


def serve_http(server, host, port, token=None):
    import uvicorn
    app = server.streamable_http_app(host=host, transport_security=_local_security(host))
    uvicorn.run(bearer(app, token), host=host, port=port, log_level="warning")


def serve_sse(server, host, port, token=None):
    import uvicorn
    from mcp.server.sse import SseServerTransport
    from starlette.applications import Starlette
    from starlette.responses import Response
    from starlette.routing import Mount, Route
    sse = SseServerTransport("/messages/", security_settings=_local_security(host))

    async def stream(request):
        async with sse.connect_sse(request.scope, request.receive, request._send) as (r, w):
            await server.run(r, w, server.create_initialization_options())
        return Response()
    app = Starlette(routes=[Route("/sse", stream, methods=["GET"]), Mount("/messages/", app=sse.handle_post_message)])
    uvicorn.run(bearer(app, token), host=host, port=port, log_level="warning")


def load_env(path):
    """KEY=VALUE lines of the project's .env, under what the environment already has (a client's own values win)."""
    try:
        for line in Path(path).read_text("utf-8").splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and ENV_NAME.match(k.strip()) and not line.lstrip().startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="A custom MCP server: serves mcp-server.json over MCP.")
    ap.add_argument("--spec", help=f"the spec (default: {SPEC_FILE} beside this file)")
    ap.add_argument("--http", type=int, metavar="PORT", help="Streamable HTTP at http://HOST:PORT/mcp")
    ap.add_argument("--sse", type=int, metavar="PORT", help="the legacy SSE transport at http://HOST:PORT/sse")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--check", action="store_true", help="check the spec and exit")
    a = ap.parse_args(argv)
    path = Path(a.spec) if a.spec else HERE / SPEC_FILE
    if a.check and not a.spec and not path.exists():
        return _self_check()
    try:
        spec = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as e:
        print(f"Can't read {path}: {e}", file=sys.stderr)
        return 2
    problems = validate(spec, path.parent)
    if a.check:
        print("\n".join(problems) if problems else f"OK: {spec.get('name')} ({len(spec.get('tools') or [])} tools, "
              f"{len(spec.get('resources') or [])} resources, {len(spec.get('prompts') or [])} prompts)")
        return 1 if problems else 0
    if problems:
        print("The spec has problems:\n" + "\n".join(problems), file=sys.stderr)
        return 2
    load_env(path.parent / ".env")
    server = build(spec, path.parent)
    token = os.environ.get("MCP_AUTH_TOKEN") or None
    if a.http:
        serve_http(server, a.host, a.http, token)
    elif a.sse:
        serve_sse(server, a.host, a.sse, token)
    else:
        import anyio
        anyio.run(serve_stdio, server)
    return 0


def _self_check():
    """The runtime's rules without a transport (the transports and every template, run for real: python -m core.mcpbuild --check)."""
    import tempfile
    spec = {"slug": "t", "name": "T", "tools": [
        {"name": "hello", "description": "Greets", "kind": "text", "config": {"template": "Hi {name}!"},
         "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
        {"name": "both", "description": "Two steps", "kind": "workflow", "config": {"steps": [
            {"tool": "hello", "arguments": {"name": "{who}"}}, {"tool": "hello", "arguments": {"name": "again, {previous}"}}]},
         "input_schema": {"type": "object", "properties": {"who": {"type": "string"}}, "required": ["who"]}}]}
    assert validate(spec) == [], validate(spec)
    bad = {"slug": "Bad Slug", "name": "", "tools": [{"name": "x y", "kind": "nope", "input_schema": {"type": "string"}},
                                                     {"name": "q", "description": "d", "kind": "sqlite", "config": {"sql": "DELETE FROM t"},
                                                      "input_schema": {"type": "object"}}]}
    words = "\n".join(validate(bad))
    for w in ("slug:", "name:", "a name of 1-128", "kind must be", "\"type\": \"object\"", "must be a SELECT", "needs a database"):
        assert w in words, (w, words)
    assert "isn't a property" in "\n".join(validate({**spec, "tools": [{**spec["tools"][0], "config": {"template": "{nobody}"}}]}))
    assert fill("{a}/{b.__class__}", {"a": 1}) == "1/{b.__class__}", "names only, never attributes"
    assert fill_deep({"n": "{n}", "s": "x{n}"}, {"n": 3}) == {"n": 3, "s": "x3"}, "a whole placeholder keeps its type"
    rt = Runtime(spec)
    r = asyncio.run(rt.call("hello", {"name": "Ada"}))
    assert not r.is_error and r.content[0].text == "Hi Ada!"
    r = asyncio.run(rt.call("hello", {}))
    assert r.is_error and "required" in r.content[0].text, "arguments checked against the schema"
    r = asyncio.run(rt.call("both", {"who": "Ada"}))
    assert r.content[0].text == "Hi again, Hi Ada!!", r.content[0].text
    assert Runtime.annotations({"kind": "sqlite", "config": {"write": True, "sql": "DELETE FROM t WHERE id = :id"}})["destructive_hint"] is True
    w = Runtime.annotations({"kind": "sqlite", "config": {"write": True, "sql": "INSERT INTO t (n) VALUES (:n)"}})
    assert w["destructive_hint"] is False and w["read_only_hint"] is False, "an INSERT changes data but destroys nothing"
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "x.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE t (n TEXT)")
        con.execute("INSERT INTO t VALUES ('a')")
        con.commit()
        con.close()
        (Path(d) / "inside.txt").write_text("needle here", "utf-8")
        sq = Runtime({"config": {"database": str(db), "root": d}, "tools": [
            {"name": "q", "kind": "sqlite", "config": {"sql": "SELECT n FROM t WHERE n = :n"}, "input_schema": {"type": "object"}},
            {"name": "sneak", "kind": "sqlite", "config": {"sql": "DELETE FROM t"}, "input_schema": {"type": "object"}},
            {"name": "read", "kind": "files", "config": {"op": "read"}, "input_schema": {"type": "object"}},
            {"name": "find", "kind": "files", "config": {"op": "search"}, "input_schema": {"type": "object"}},
            {"name": "get", "kind": "fetch", "config": {}, "input_schema": {"type": "object"}}]}, d)
        assert asyncio.run(sq.call("q", {"n": "a"})).structured_content == {"rows": [{"n": "a"}], "count": 1}
        r = asyncio.run(sq.call("sneak", {}))
        assert r.is_error and "readonly" in r.content[0].text.replace("-", "").lower(), "a read-only tool can't write, whatever its SQL"
        assert asyncio.run(sq.call("read", {"path": "inside.txt"})).content[0].text == "needle here"
        r = asyncio.run(sq.call("read", {"path": "..\\..\\Windows\\win.ini" if os.name == "nt" else "../../etc/passwd"}))
        assert r.is_error and "outside the folder" in r.content[0].text, "a files tool stays under its root"
        assert asyncio.run(sq.call("find", {"query": "NEEDLE"})).structured_content["hits"][0]["line"] == 1
        for url in ("http://127.0.0.1:8765/api/status", "http://localhost/", "http://10.0.0.5/", "file:///c:/x"):
            r = asyncio.run(sq.call("get", {"url": url}))
            assert r.is_error and ("Refused" in r.content[0].text or "Only http" in r.content[0].text), (url, r.content[0].text)
    page = _Page("https://example.com/a/")
    page.feed("<html><head><title>T</title><script>x()</script></head><body><h1>Head</h1><p>One <a href='b'>link</a></p>"
              "<ul><li>item</li></ul></body></html>")
    assert page.title == "T" and page.text() == "# Head\n\nOne link\n\n- item" and page.links == [{"url": "https://example.com/a/b", "text": "link"}], page.text()
    print(f"mcpserver self-check: OK ({len(KINDS)} kinds; arguments checked, SQL read-only, files kept under their root, private addresses refused)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
