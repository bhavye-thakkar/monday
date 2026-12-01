"""Whiteboards (2026-11-26, the owner: "all the things that claude can do now like making a whiteboard"; their pick: "A Whiteboard page in
Monday: Monday draws boxes, arrows and notes from what you say, and you can draw and move things too. Saved with your notes").

A whiteboard is a note (core/notes.py) in the folder FOLDER, tagged TAG: its body is Markdown anyone can read (what is on the board, an arrow
as "A → B") and, last, the board itself in a ```whiteboard fence as JSON. Nothing else stores it: the notes' list, search, Undo and the phone
see it as a note; the window's Whiteboard page (core/qtwindow.py WhiteboardScreen) draws and edits it.

The board: {"v": 1, "items": [...]}, each item one of
  {"id", "kind": "note" | "box", "x", "y", "w", "h", "text", "color"}   a sticky note (filled) or a box (outlined), text inside
  {"id", "kind": "arrow", "from": <id>, "to": <id>, "text"}             an arrow between two of them, a word on it maybe
  {"id", "kind": "stroke", "points": [[x, y], ...], "color", "width"}   the owner's pen
Monday draws from what is said: a model is asked for SYSTEM's shape (nodes and edges, no positions) and `layout` places them, left to right
by how they follow each other. Self-check: python -m core.board
"""
import json
import re

FOLDER, TAG = "Whiteboards", "whiteboard"
COLORS = {"yellow": "#FDE68A", "blue": "#BFDBFE", "green": "#BBF7D0", "pink": "#FBCFE8", "purple": "#DDD6FE", "orange": "#FED7AA", "white": "#FFFFFF"}
W, H, GAP_X, GAP_Y = 190, 84, 90, 36   # a drawn note's size and the room between columns and rows
NODES_MAX, EDGES_MAX, TEXT_MAX = 40, 80, 140
FENCE = re.compile(r"```whiteboard\s*\n(.*?)\n```", re.S)

SYSTEM = (
    "You draw on a whiteboard for the user. Answer with ONE JSON object and nothing else, in this shape:\n"
    '{"title": "a short title", "nodes": [{"id": "n1", "text": "a few words", "kind": "note", "color": "yellow"}], '
    '"edges": [{"from": "n1", "to": "n2", "text": ""}]}\n'
    "Rules: at most 24 nodes; each node's text at most 8 words; kind is \"note\" (a sticky note) or \"box\" (a step, a component); "
    "color is one of yellow, blue, green, pink, purple, orange, white (use colors to group); edges point from cause to effect, step to next "
    "step, parent to child; an edge's text is a word or two, or empty. A mind map: one centre node, edges out to its branches. A flowchart: "
    "steps in order. No positions: they are placed for you.")


def prompt(what):
    return f"Draw this on the whiteboard: {what.strip()}"


def clean(spec):
    """A model's answer made safe -> {"title", "nodes", "edges"}: ids unique, texts short, colors known, edges between nodes that exist."""
    spec = spec if isinstance(spec, dict) else {}
    nodes, seen = [], set()
    for n in (spec.get("nodes") if isinstance(spec.get("nodes"), list) else [])[:NODES_MAX]:
        if not isinstance(n, dict) or not str(n.get("text") or "").strip():
            continue
        nid = str(n.get("id") or f"n{len(nodes) + 1}")[:20]
        if nid in seen:
            nid = f"n{len(nodes) + 1}x"
        seen.add(nid)
        nodes.append({"id": nid, "text": " ".join(str(n["text"]).split())[:TEXT_MAX], "kind": "box" if n.get("kind") == "box" else "note",
                      "color": n.get("color") if n.get("color") in COLORS else "yellow"})
    edges = [{"from": str(e["from"]), "to": str(e["to"]), "text": " ".join(str(e.get("text") or "").split())[:40]}
             for e in (spec.get("edges") if isinstance(spec.get("edges"), list) else [])[:EDGES_MAX]
             if isinstance(e, dict) and str(e.get("from")) in seen and str(e.get("to")) in seen and e.get("from") != e.get("to")]
    return {"title": " ".join(str(spec.get("title") or "").split())[:80], "nodes": nodes, "edges": edges}


def fallback(what):
    """No model answered: the subject itself, on a note in the middle, so the board is there to draw on."""
    return {"title": what.strip()[:80], "nodes": [{"id": "n1", "text": what.strip()[:TEXT_MAX], "kind": "note", "color": "yellow"}], "edges": []}


def layout(spec):
    """Nodes and edges -> a board: each node in the column of the longest chain of arrows leading to it (a node in a loop where it was first
    reached), the column's nodes one under another, centred on the tallest column. ponytail: no crossing reduction; add one when boards grow."""
    ids = [n["id"] for n in spec["nodes"]]
    ins = {i: [e["from"] for e in spec["edges"] if e["to"] == i] for i in ids}
    col, state = {}, {}

    def depth(i):
        if i in col:
            return col[i]
        if state.get(i) == "busy":  # (a loop: this way in doesn't count)
            return -1
        state[i] = "busy"
        col[i] = 1 + max([depth(p) for p in ins[i]] or [-1])
        return col[i]
    for i in ids:
        depth(i)
    cols = {}
    for i in ids:
        cols.setdefault(col[i], []).append(i)
    tallest = max((len(v) for v in cols.values()), default=0)
    at = {}
    for c, members in cols.items():
        top = (tallest - len(members)) * (H + GAP_Y) / 2
        for k, i in enumerate(members):
            at[i] = (c * (W + GAP_X), top + k * (H + GAP_Y))
    items = [{"id": n["id"], "kind": n["kind"], "x": at[n["id"]][0], "y": at[n["id"]][1], "w": W, "h": H, "text": n["text"], "color": n["color"]}
             for n in spec["nodes"]]
    items += [{"id": f"a{k + 1}", "kind": "arrow", "from": e["from"], "to": e["to"], "text": e["text"]} for k, e in enumerate(spec["edges"])]
    return {"v": 1, "items": items}


def to_body(title, board):
    """The note's Markdown: the title, what is on the board in words (search and the phone read it), then the board as JSON."""
    things = {i["id"]: i.get("text") or "" for i in board.get("items") or [] if i.get("kind") in ("note", "box")}
    lines = [f"# {title or 'Whiteboard'}", ""]
    lines += [f"- {t}" for t in things.values() if t]
    lines += [f"- {things.get(i['from'], '?')} → {things.get(i['to'], '?')}" + (f": {i['text']}" if i.get("text") else "")
              for i in board.get("items") or [] if i.get("kind") == "arrow"]
    strokes = sum(1 for i in board.get("items") or [] if i.get("kind") == "stroke")
    if strokes:
        lines.append(f"- {strokes} drawing{'s' if strokes != 1 else ''} by hand")
    return "\n".join(lines) + "\n\n```whiteboard\n" + json.dumps(board, separators=(",", ":")) + "\n```\n"


def of_body(body):
    """The board kept in a note's body -> it, or an empty board (a note without one, or one edited by hand past reading)."""
    m = FENCE.search(body or "")
    try:
        b = json.loads(m.group(1)) if m else None
    except ValueError:
        b = None
    return b if isinstance(b, dict) and isinstance(b.get("items"), list) else {"v": 1, "items": []}


def summary(board):
    """'5 notes, 4 arrows' for a reply."""
    n = sum(1 for i in board["items"] if i["kind"] in ("note", "box"))
    a = sum(1 for i in board["items"] if i["kind"] == "arrow")
    return f"{n} note{'s' if n != 1 else ''}" + (f", {a} arrow{'s' if a != 1 else ''}" if a else "")


if __name__ == "__main__":  # python -m core.board
    s = clean({"title": "  Launch  plan ", "nodes": [{"id": "a", "text": "Idea"}, {"id": "b", "text": "Build", "kind": "box", "color": "blue"},
                                                     {"id": "c", "text": "Ship", "color": "neon"}, {"id": "b", "text": "Again"}, {"text": ""}, "junk"],
               "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c", "text": "then"}, {"from": "c", "to": "zz"}, {"from": "a", "to": "a"}]})
    assert [n["id"] for n in s["nodes"]] == ["a", "b", "c", "n4x"] and s["title"] == "Launch plan" and s["nodes"][2]["color"] == "yellow", s
    assert s["edges"] == [{"from": "a", "to": "b", "text": ""}, {"from": "b", "to": "c", "text": "then"}], "edges only between nodes that exist, never to itself"
    assert clean(None) == {"title": "", "nodes": [], "edges": []} and clean({"nodes": "x", "edges": 5})["nodes"] == []
    b = layout(s)
    pos = {i["id"]: (i["x"], i["y"]) for i in b["items"] if i["kind"] != "arrow"}
    assert pos["a"][0] < pos["b"][0] < pos["c"][0] and pos["n4x"][0] == pos["a"][0], ("a chain left to right; a loose note in the first column", pos)
    assert pos["a"][1] != pos["n4x"][1] and len([i for i in b["items"] if i["kind"] == "arrow"]) == 2
    loop = layout(clean({"nodes": [{"id": "x", "text": "x"}, {"id": "y", "text": "y"}], "edges": [{"from": "x", "to": "y"}, {"from": "y", "to": "x"}]}))
    assert len(loop["items"]) == 4, "a loop lays out (no endless recursion)"
    body = to_body("Launch plan", b)
    assert body.startswith("# Launch plan\n\n- Idea\n- Build") and "- Build → Ship: then" in body and "```whiteboard\n" in body
    assert of_body(body) == b and of_body("# no board") == {"v": 1, "items": []} and of_body("```whiteboard\n{bad\n```") == {"v": 1, "items": []}
    b["items"].append({"id": "s1", "kind": "stroke", "points": [[0, 0], [5, 5]], "color": "#E5484D", "width": 3})
    assert "- 1 drawing by hand" in to_body("x", b) and summary(b) == "4 notes, 2 arrows"
    assert layout(fallback("Q3 goals"))["items"][0]["text"] == "Q3 goals" and summary(layout(fallback("x"))) == "1 note"
    print("board self-check: OK (a model's nodes cleaned, laid out left to right, loops safe; kept in a note readable as words; read back)")
