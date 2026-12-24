"""Open a pull request for a coding task that checks out (2026-12-12, Phase 5; Dotpals' prPlan / openPr). It publishes, so it is the owner's
click every time: Monday shows what it will do first (the branch, the base, the task's files, the message), and only that click does it.
A new branch when the repository is on its base (else the branch it is on), then only the task's own files added and committed, pushed,
and `gh pr create` through the owner's signed-in GitHub CLI. Each step is reported ✓ or ✗, and the first ✗ stops the rest. Never a
force push, never another file. core/github.py stays read-only.

    plan(root, title, files, task_id, git=None, gh=…)   {"ok", "why", "base", "branch", "new_branch", "files", "ahead", "title"}
    open_pr(root, p, body, git=None, gh=None)             {"ok", "steps": [{"text", "ok", "out"}], "url"}

python -m core.pr        self-check on a throwaway repository (git only; gh is a stand-in)
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GIT_TIMEOUT_S = 60
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
BRANCH_PREFIX = "monday/"


def _run(exe, args, cwd):
    """One git or gh call -> (stdout, None) or (None, why)."""
    if Path(exe).stem.lower() == "git":  # (never a file monitor the project's own settings name; its push hooks are the owner's, and run)
        args = ("-c", "core.fsmonitor=false", *args)
    try:
        r = subprocess.run([exe, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S,
                           creationflags=NO_WINDOW, env={**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0", "NO_COLOR": "1"})
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"{Path(exe).stem} didn't answer ({type(e).__name__})"
    if r.returncode:
        return None, " ".join((r.stderr or r.stdout or f"exited {r.returncode}").split())[:200]
    return r.stdout, None


def _gh():
    from .github import gh_exe
    return gh_exe()


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", str(title or "").lower()).strip("-")[:40].rstrip("-") or "task"


def plan(root, title, files, task_id, git=None, gh=_gh):
    """What opening the PR will do, or why it can't. `files`: the task's changed files, as stored (relative to the project or the repo)."""
    gh = gh() if callable(gh) else gh
    if not gh:
        return {"ok": False, "why": "The GitHub CLI (gh) isn't installed (winget install GitHub.cli)."}
    git = git or (lambda *a: _run(shutil.which("git") or "git", a, root))
    out = lambda *a: (lambda r: r[0].strip() if r[0] is not None else None)(git(*a))  # noqa: E731
    if out("rev-parse", "--is-inside-work-tree") != "true":
        return {"ok": False, "why": "The project isn't a git repository."}
    current = out("rev-parse", "--abbrev-ref", "HEAD")
    if not current or current == "HEAD":
        return {"ok": False, "why": "The repository isn't on a branch."}
    if not out("remote", "get-url", "origin"):
        return {"ok": False, "why": "The repository has no remote called origin."}
    base = (out("symbolic-ref", "--short", "refs/remotes/origin/HEAD") or "").removeprefix("origin/") or (
        "main" if out("rev-parse", "--verify", "--quiet", "origin/main") else "master")
    prefix = out("rev-parse", "--show-prefix") or ""
    status = git("status", "--porcelain", "--untracked-files=all")[0] or ""
    dirty = {ln[3:].strip('"').split(" -> ")[-1].replace("\\", "/") for ln in status.splitlines() if len(ln) > 3}
    dirty = {d[len(prefix):] for d in dirty if d.startswith(prefix)}  # (relative to the project, as the task's are)
    want = {str(f).replace("\\", "/").removeprefix("./") for f in files or ()}  # (never lstrip: ".github/ci.yml" lost its dot)
    picked = sorted(d for d in dirty if any(d.lower() == w.lower() or d.lower().endswith("/" + w.lower()) or w.lower().endswith("/" + d.lower())
                                            for w in want))
    tail = re.sub(r"\D", "", str(task_id))[-4:] or "0"  # (the same name in the preview and when it is done)
    other, start = current.startswith(BRANCH_PREFIX) and not current.endswith(f"-{tail}"), None  # another task's PR left the project on its branch
    if other:  # (2026-12-23: this task's work was pushed into that one's PR) a branch of its own, from the base...
        if not picked:
            return {"ok": False, "why": f"The project is on another task's branch ({current}), and none of this task's changes are left to commit."}
        if out("diff", "--name-only", f"origin/{base}", "HEAD", "--", *picked):
            base = current  # ...or, when it changed what that one changed too, on top of it: its PR goes into that branch
        else:
            start = f"origin/{base}"
    ahead = int(out("rev-list", "--count", f"origin/{base}..HEAD") or 0) if not other and out("rev-parse", "--verify", "--quiet", f"origin/{base}") else 0
    if not picked and not ahead:
        return {"ok": False, "why": "There's nothing to put in a PR: none of this task's changes are left, and no commits are ahead of the base."}
    new = current == base or other
    return {"ok": True, "why": None, "base": base, "branch": f"{BRANCH_PREFIX}{slug(title)}-{tail}" if new else current,
            "new_branch": new, "start": start, "files": picked, "ahead": ahead, "title": str(title or task_id)[:120], "task": task_id}


def open_pr(root, p, body, git=None, gh=None):
    """Do it, step by step: each {"text", "ok", "out"}; the first ✗ stops the rest. The PR's body goes through a file under data/tmp."""
    git = git or (lambda *a: _run(shutil.which("git") or "git", a, root))
    gh = gh or (lambda *a: _run(_gh() or "gh", a, root))
    steps, url = [], None

    def step(text, r):
        steps.append({"text": text, "ok": r[1] is None, "out": (r[1] or (r[0] or "").strip())[:300]})
        return r[1] is None
    tmp = Path(__file__).resolve().parents[1] / "data" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    body_file = tmp / f"{p.get('task') or 'task'}-pr.md"
    try:
        ok = (not p["new_branch"] or step(f"Created the branch {p['branch']}", git("switch", "-c", p["branch"], *(["--no-track", p["start"]] if p.get("start") else []))))
        if ok and p["files"]:
            ok = step(f"Added {len(p['files'])} file{'s' if len(p['files']) != 1 else ''}", git("add", "--", *p["files"])) and \
                step("Committed them", git("commit", "-m", p["title"], "-m", f"Made through Monday ({p.get('task')}).", "--", *p["files"]))
        ok = ok and step(f"Pushed {p['branch']}", git("push", "-u", "origin", p["branch"]))
        if ok:
            body_file.write_text(body, encoding="utf-8")
            r = gh("pr", "create", "--base", p["base"], "--head", p["branch"], "--title", p["title"], "--body-file", str(body_file))
            if step("Opened the PR", r):
                url = next((w for w in (r[0] or "").split() if re.match(r"^https://\S+/pull/\d+", w)), None)
    finally:
        body_file.unlink(missing_ok=True)
    return {"ok": all(s["ok"] for s in steps) and bool(steps), "steps": steps, "url": url}


def words(r):
    """The steps as the owner reads them: ✓ / ✗ each, then the PR's address."""
    return "\n".join(f"{'✓' if s['ok'] else '✗'} {s['text']}" + ("" if s["ok"] else f": {s['out']}") for s in r["steps"]) + (
        f"\n{r['url']}" if r.get("url") else "")


if __name__ == "__main__":
    git_exe = shutil.which("git")
    assert git_exe, "git is needed for this check"
    with tempfile.TemporaryDirectory() as d:
        remote, work = Path(d, "remote.git"), Path(d, "work")
        g = lambda cwd, *a: _run(git_exe, a, cwd)  # noqa: E731
        assert g(d, "init", "--bare", "-b", "main", str(remote))[1] is None
        assert g(d, "init", "-b", "main", str(work))[1] is None
        for a in (("config", "user.email", "check@example.invalid"), ("config", "user.name", "Check"), ("remote", "add", "origin", str(remote))):
            g(work, *a)
        (work / "app").mkdir()
        (work / "app" / "a.py").write_text("x = 1\n")
        (work / "notes.txt").write_text("mine\n")
        g(work, "add", "-A"), g(work, "commit", "-m", "first"), g(work, "push", "-u", "origin", "main")
        g(work, "remote", "set-head", "origin", "main")
        (work / "app" / "a.py").write_text("x = 2\n")       # the task's change
        (work / "app" / "b.py").write_text("y = 1\n")       # the task's new file
        (work / "notes.txt").write_text("mine, edited\n")   # the owner's own change: never in the PR
        root = str(work / "app")
        assert plan(root, "x", [], "T-0", gh=None)["why"].startswith("The GitHub CLI"), "no gh: said, nothing done"
        assert plan(d, "x", ["a.py"], "T-0", gh="gh")["why"] == "The project isn't a git repository."
        p = plan(root, "Fix the rounding", ["a.py", "b.py", "c.py"], "TASK-1", gh="gh")
        assert p["ok"] and p["base"] == "main" and p["new_branch"] and p["branch"] == "monday/fix-the-rounding-1" and \
            p["files"] == ["a.py", "b.py"], p
        made = []
        r = open_pr(root, p, "## Done\n- tests pass", gh=lambda *a: (made.append(a), ("Creating pull request\nhttps://github.com/o/r/pull/7\n", None))[1])
        assert r["ok"] and r["url"] == "https://github.com/o/r/pull/7" and [s["ok"] for s in r["steps"]] == [True] * 5, r
        assert made[0][:5] == ("pr", "create", "--base", "main", "--head") and not list(Path(root).parents[1].glob("**/data/tmp/TASK-1-pr.md"))
        shown = g(work, "show", "--name-only", "--format=", "HEAD")[0].split()
        assert sorted(shown) == ["app/a.py", "app/b.py"], ("only the task's files committed", shown)
        assert g(work, "status", "--porcelain")[0].strip() == "M notes.txt", "the owner's own change stays as it was"
        assert g(str(remote), "rev-parse", "--verify", p["branch"])[1] is None, "pushed"
        # a step that fails stops the rest, said with why
        (work / "app" / "a.py").write_text("x = 3\n")
        p2 = plan(root, "Again", ["a.py"], "TASK-1", gh="gh")
        assert p2["ok"] and not p2["new_branch"] and p2["branch"] == p["branch"], "on this task's own branch already: that branch"
        r2 = open_pr(root, {**p2, "branch": "no/such:branch"}, "", gh=lambda *a: ("", None))
        assert not r2["ok"] and r2["steps"][-1]["text"].startswith("Pushed") and not r2["steps"][-1]["ok"] and r2["url"] is None, r2
        assert words(r).startswith("✓ Created the branch monday/fix-the-rounding-") and words(r).endswith("/pull/7"), words(r)
        # another task's PR (2026-12-23: it went onto the first task's branch, into that one's PR): a branch of its own...
        made.clear()
        ask_ = lambda *a: (made.append(a), ("https://github.com/o/r/pull/8\n", None))[1]  # noqa: E731
        (work / "app" / "a.py").write_text("x = 4\n")
        p3 = plan(root, "Round again", ["a.py"], "TASK-3", gh="gh")  # (a.py was changed in the first one too: this work stands on that one)
        assert p3["new_branch"] and p3["branch"] == "monday/round-again-3" and p3["base"] == p["branch"], p3
        r3 = open_pr(root, p3, "", gh=ask_)
        assert r3["ok"] and made[0][3] == p["branch"] and g(work, "log", "--format=%s", f"{p['branch']}..HEAD")[0].split("\n")[0] == "Round again", r3
        (work / "app" / ".github").mkdir()
        (work / "app" / ".github" / "ci.yml").write_text("on: push\n")
        p4 = plan(root, "Add checks", ["./.github/ci.yml"], "TASK-4", gh="gh")  # (nothing of the others: from the base)
        assert p4["files"] == [".github/ci.yml"] and p4["base"] == "main" and p4["branch"] == "monday/add-checks-4", p4
        r4 = open_pr(root, p4, "", gh=ask_)
        assert r4["ok"] and g(work, "log", "--format=%s", "origin/main..HEAD")[0].split("\n")[:1] == ["Add checks"] and \
            g(work, "rev-list", "--count", "origin/main..HEAD")[0].strip() == "1", r4
        assert g(work, "status", "--porcelain")[0].strip() == "M notes.txt", "the owner's own change still as it was"
    print("pr self-check: OK (the preview: base, a new branch, only the task's files; the steps ✓ each, the owner's own change left "
          "alone, a failing step stops the rest)")
