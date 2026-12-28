"""The apps Composio connects (docs/adr/0060): its public list, kept a day in data/composio-apps.json, searched on the Connectors page's
Apps view, and the sign-in page of the one the owner picks. Reading the list needs no account and sends nothing of the owner's.

    python -m core.apps     self-check
"""
import json
import os
import re
import time
import urllib.parse
from pathlib import Path

SOURCE = "https://docs.composio.dev/toolkits.md"
KEEP_S, MAX, SHOWN = 86400, 4 * 1024 * 1024, 300  # read again after; the biggest list taken; how many one answer holds
CONNECT = "COMPOSIO_MANAGE_CONNECTIONS"
EVERYDAY = ("GMAIL", "GOOGLECALENDAR", "GOOGLEDRIVE", "WHATSAPP", "SLACK", "NOTION", "GITHUB", "OUTLOOK", "MICROSOFT_TEAMS", "GOOGLESHEETS", "LINKEDIN", "YOUTUBE", "SPOTIFY",
            "TODOIST", "DISCORD", "TRELLO", "CANVA", "INSTAGRAM", "DROPBOX", "GOOGLEDOCS")  # what stands first while nothing is searched
_ROW = re.compile(r"\| \[(.+?)\]\([^)]*\) \| `([A-Z0-9_-]{1,80})` \| (\d{1,6}) \| \d+ \| (.*?) \|")


def parse(md):
    """[{"name", "slug", "tools", "auth"}] of the list's table: names are plain text, a row it can't read is left out."""
    out = {}
    for m in map(_ROW.match, md.splitlines()):
        name = m and " ".join(re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", " ", m[1]).split())[:120]
        if name:
            out[m[2]] = {"name": name, "slug": m[2], "tools": int(m[3]),
                         "auth": "none" if "NO_AUTH" in m[4] else "page" if re.search(r"OAUTH|SAML", m[4]) else "key"}
    return list(out.values())


class Apps:
    def __init__(self, data_dir, transport=None):
        self.path, self.transport = Path(data_dir) / "composio-apps.json", transport  # (transport: the checks' httpx.MockTransport)
        self.rows, self.read_at, self.error = [], None, None
        try:
            d = json.loads(self.path.read_text("utf-8"))
            self.rows, self.read_at = d["rows"], d["read_at"]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    async def read(self, force=False):
        """The list read again when it is older than a day; the kept one stays, with why, when that fails."""
        if not force and self.read_at and time.time() - self.read_at < KEEP_S:
            return
        import httpx

        from .probes import tls
        try:
            async with httpx.AsyncClient(verify=tls(), timeout=httpx.Timeout(20, connect=10), transport=self.transport, follow_redirects=False) as h, h.stream("GET", SOURCE) as r:
                if r.status_code != 200:
                    raise ValueError(f"it answered {r.status_code}")
                got = b""
                async for part in r.aiter_bytes():
                    got += part
                    if len(got) > MAX:
                        raise ValueError("it is far bigger than it should be")
            rows = parse(got.decode("utf-8", "replace"))
            if not rows:
                raise ValueError("there is no app in it (its page has changed)")
        except (httpx.HTTPError, ValueError) as e:
            self.error = f"Composio's list couldn't be read: {e or type(e).__name__}."
            return
        self.rows, self.read_at, self.error = rows, time.time(), None
        tmp = self.path.with_suffix(".tmp")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"read_at": self.read_at, "rows": rows}, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)

    def search(self, q=""):
        """(the apps matching every word, how many there are): its very name first, then a name that starts so, then the ones with most tools
        (nothing searched: everyday ones first)."""
        q = " ".join(q.lower().split())
        flat = q.replace(" ", "")
        hits = [r for r in self.rows if all(w in f"{r['name']} {r['slug']}".lower() for w in q.split()) or (flat and flat in r["slug"].lower())]
        first = {} if q else {s: i for i, s in enumerate(EVERYDAY)}
        hits.sort(key=lambda r: (first.get(r["slug"], 99), r["name"].lower() != q, not r["name"].lower().startswith(q), r["slug"].endswith("_MCP"), -r["tools"]))
        return hits[:SHOWN], len(hits)


def connector(hub):
    """(id, state) of the owner's Composio connector, (None, None) without one."""
    from .mcphub import composio
    sid = next((s for s, cfg in hub.servers_cfg.items() if composio(cfg)), None)
    return (sid, hub.view(sid)["state"]) if sid else (None, None)


def connect_url(result):
    """The sign-in page in Composio's answer, wherever it stands in it: https and Composio's own address only, else None."""
    def walk(x):
        if isinstance(x, str) and x.lstrip()[:1] in ("{", "["):
            try:
                x = json.loads(x)
            except ValueError:
                return
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("redirect_url", "connect_link", "redirectUrl") and isinstance(v, str):
                    yield v
                else:
                    yield from walk(v)
        elif isinstance(x, list):
            for v in x:
                yield from walk(v)
    for url in walk([result.get("structured"), result.get("text")]):
        u = urllib.parse.urlsplit(url)
        if u.scheme == "https" and not u.username and (u.hostname == "composio.dev" or str(u.hostname).endswith(".composio.dev")):
            return url
    return None


async def connect(hub, slug):
    """The page where the owner signs in to one app -> {"url"}, or {"connected": True} when it is already; ValueError says why not."""
    sid, state = connector(hub)
    if state != "connected":
        raise ValueError("Sign in to Composio first.")
    r = await hub.call(sid, CONNECT, {"toolkits": [slug.lower()]}, "owner")
    if not r["ok"]:
        raise ValueError(str(r.get("text") or "Composio didn't answer.")[:400])
    url = connect_url(r)
    if url:
        return {"url": url}
    if re.search(r'"?(?:status|connection_status)"?\s*:\s*"?active', f"{json.dumps(r.get('structured'))} {r.get('text')}", re.I):
        return {"connected": True}
    raise ValueError("Composio gave no sign-in page for it. Connect it on Composio's own site, then ask again.")


def _selfcheck():
    import asyncio
    import tempfile
    import types

    import httpx
    md = ("| Toolkit | Slug | Tools | Triggers | Auth | Managed App |\n|---|---|---|---|---|---|\n| [Gmail](/toolkits/gmail.md) | `GMAIL` | 63 | 2 | OAUTH2, S2S_OAUTH2 | Yes |\n"
          "| [<b>Gmail</b> MCP](/toolkits/gmail_mcp.md) | `GMAIL_MCP` | 99 | 0 | DCR_OAUTH | No |\n| [Google\x07 Calendar](/toolkits/googlecalendar.md) | `GOOGLECALENDAR` | 50 | 6 | OAUTH2 | Yes |\n"
          "| [Broken](/toolkits/b.md) | nothing | x |\n| [_1Password](/toolkits/_1password.md) | `_1PASSWORD` | 6 | 0 | API_KEY | — |\n| [Weather](/toolkits/w.md) | `WEATHER` | 1 | 0 | NO_AUTH | — |\n")
    rows = parse(md)
    assert [(r["name"], r["auth"]) for r in rows] == [("Gmail", "page"), ("<b>Gmail</b> MCP", "page"), ("Google Calendar", "page"), ("_1Password", "key"), ("Weather", "none")], rows
    answer = {"r": httpx.Response(200, text=md)}
    seen = []

    def reply(req):
        seen.append(str(req.url))
        return answer["r"]
    with tempfile.TemporaryDirectory() as td:
        a = Apps(td, httpx.MockTransport(reply))
        asyncio.run(a.read())
        asyncio.run(a.read())
        assert seen == [SOURCE] and len(Apps(td).rows) == 5 and not a.error, "read once a day, kept"
        assert [r["slug"] for r in a.search("gmail")[0]] == ["GMAIL", "GMAIL_MCP"] and a.search("google calendar")[1] == 1 and a.search("zzz") == ([], 0)
        assert a.search("googlecalendar")[1] == 1 and a.search("")[0][0]["slug"] == "GMAIL" and a.search("")[1] == 5, a.search("")
        for bad, why in ((httpx.Response(404), "404"), (httpx.Response(302, headers={"location": "https://evil.example/"}), "302"),
                         (httpx.Response(200, content=b"x" * (MAX + 1)), "bigger"), (httpx.Response(200, text="<html>new page</html>"), "no app")):
            answer["r"] = bad
            asyncio.run(a.read(force=True))
            assert why in a.error and len(a.rows) == 5, (why, a.error)
        assert set(seen) == {SOURCE}, "never another address"
    good = "https://connect.composio.dev/link/lk_1"
    assert connect_url({"structured": {"data": {"results": {"gmail": {"redirect_url": good}}}}}) == good == connect_url({"text": json.dumps({"a": [{"redirect_url": good}]})})
    for bad in ("http://connect.composio.dev/x", "https://composio.dev.evil.com/x", "javascript:alert(1)", "https://a@evil.com/composio.dev", "https://composio.dev@evil.com/"):
        assert connect_url({"structured": {"redirect_url": bad}}) is None, bad

    async def call(sid, name, args, who):
        assert (sid, name, args, who) == ("c", CONNECT, {"toolkits": ["gmail"]}, "owner")
        return said
    hub = types.SimpleNamespace(servers_cfg={"n": {"url": "https://mcp.notion.com/mcp"}, "c": {"url": "https://connect.composio.dev/mcp"}}, view=lambda s: {"state": state}, call=call)
    state, said = "connected", {"ok": True, "text": "", "structured": {"redirect_url": good}}
    assert connector(hub) == ("c", "connected") and asyncio.run(connect(hub, "GMAIL")) == {"url": good}
    said = {"ok": True, "text": '{"gmail": {"status": "ACTIVE"}}'}
    assert asyncio.run(connect(hub, "GMAIL")) == {"connected": True}
    for state, said, why in (("auth_required", {}, "Sign in"), ("connected", {"ok": False, "text": "No such app"}, "No such app"), ("connected", {"ok": True, "text": "hm"}, "no sign-in page")):
        try:
            asyncio.run(connect(hub, "GMAIL"))
            raise AssertionError(why)
        except ValueError as e:
            assert why in str(e), e
    print("apps self-check: OK (the list read, searched and kept through a bad answer; only Composio's own sign-in pages)")


if __name__ == "__main__":
    _selfcheck()
