"""Monday's single SQLite store.

One file (data/monday.db): messages, tasks, the event log (task logs + live-event replay),
permissions, receipts, paired devices, uploaded files, settings, projects.
All access happens on the asyncio thread, so one connection is enough.
"""
import json
import sqlite3
import time
from pathlib import Path

# Each entry is one migration; PRAGMA user_version records how many ran.
MIGRATIONS = [
    """
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE projects (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, path TEXT NOT NULL,
        aliases TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY, client_id TEXT UNIQUE, role TEXT NOT NULL, kind TEXT NOT NULL,
        text TEXT NOT NULL DEFAULT '', task_id TEXT, permission_id INTEGER, meta TEXT,
        source TEXT, created_at REAL NOT NULL);
    CREATE TABLE tasks (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, prompt TEXT NOT NULL, agent TEXT NOT NULL,
        project_id INTEGER REFERENCES projects(id), status TEXT NOT NULL, current_action TEXT,
        files_changed TEXT NOT NULL DEFAULT '[]', result TEXT, error TEXT, usage TEXT,
        graphify TEXT, route TEXT, source TEXT,
        created_at REAL NOT NULL, started_at REAL, finished_at REAL);
    CREATE TABLE events (
        id INTEGER PRIMARY KEY, ts REAL NOT NULL, type TEXT NOT NULL, task_id TEXT,
        data TEXT NOT NULL);
    CREATE TABLE permissions (
        id INTEGER PRIMARY KEY, task_id TEXT, agent TEXT NOT NULL, kind TEXT NOT NULL,
        title TEXT NOT NULL, detail TEXT, project TEXT, risk TEXT NOT NULL, status TEXT NOT NULL,
        created_at REAL NOT NULL, decided_at REAL, decided_by TEXT);
    CREATE TABLE receipts (
        id INTEGER PRIMARY KEY, task_id TEXT, tool TEXT NOT NULL, status TEXT NOT NULL,
        detail TEXT, started_at REAL NOT NULL, completed_at REAL);
    CREATE TABLE devices (
        id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, name TEXT,
        created_at REAL NOT NULL, last_seen REAL);
    CREATE TABLE files (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL,
        mime TEXT, created_at REAL NOT NULL);
    CREATE INDEX events_task ON events(task_id, id);
    CREATE INDEX tasks_status ON tasks(status, created_at);
    CREATE INDEX messages_task ON messages(task_id);
    """,
    # 2: Jev decision log (latency, outcome, answers, the route policy chose) for analytics
    """
    CREATE TABLE jev_decisions (
        id INTEGER PRIMARY KEY, ts REAL NOT NULL, message_id INTEGER, status TEXT NOT NULL,
        latency_ms REAL, model TEXT, input_tokens INTEGER, output_tokens INTEGER,
        intent TEXT, confidence REAL, project TEXT, complexity REAL, destructive REAL,
        route TEXT, fallback TEXT, error TEXT, question_set TEXT, answers TEXT);
    CREATE INDEX jev_decisions_ts ON jev_decisions(ts);
    """,
    # 3: computer use. A task's plan steps (status per step), a project's own test/dev commands, and one latency trace
    # per command (client STT/TTS marks + server route/Jev/tool marks, epoch ms).
    """
    ALTER TABLE tasks ADD COLUMN steps TEXT;
    ALTER TABLE projects ADD COLUMN commands TEXT;
    CREATE TABLE latency (message_id INTEGER PRIMARY KEY, marks TEXT NOT NULL, source TEXT, updated_at REAL NOT NULL);
    """,
    # 4: the reflex layer (core/jev.py prepass + judge). One row per spoken sentence Jev judged before it was sent, and per
    # chat reply judged before it was spoken, with every answer, so the gates can be retuned from real numbers.
    """
    CREATE TABLE reflex_calls (
        id INTEGER PRIMARY KEY, ts REAL NOT NULL, purpose TEXT NOT NULL, status TEXT NOT NULL, latency_ms REAL, model TEXT,
        input_tokens INTEGER, output_tokens INTEGER, text TEXT, answers TEXT, verdict TEXT, filming INTEGER NOT NULL DEFAULT 0);
    CREATE INDEX reflex_calls_ts ON reflex_calls(ts);
    """,
    # 5: what Monday decided to keep (Phase 13). One row per event Jev classified, with who decided (jev / rule / code), what it was kept as
    # and where; a "session" memory lives here (expires_at) and the rest in the vault.
    """
    CREATE TABLE memory_log (
        id INTEGER PRIMARY KEY, ts REAL NOT NULL, source TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, confidence REAL, title TEXT, text TEXT,
        note TEXT, expires_at REAL, decided_by TEXT, model TEXT, latency_ms REAL, answers TEXT);
    CREATE INDEX memory_log_ts ON memory_log(ts);
    """,
    # 6: the owner's own organizing in the workspace's sidebar (core/side.py, 2026-10-09): groups, the owner's to-dos, and per item a
    # pin, a group, an archive date and a delete date. A deleted task is only hidden (what Monday did stays in Activity and its
    # receipts); a deleted to-do is gone.
    """
    CREATE TABLE groups (id INTEGER PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL);
    CREATE TABLE todos (id INTEGER PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL, done_at REAL,
        money INTEGER NOT NULL DEFAULT 0, jev TEXT);
    CREATE TABLE side (kind TEXT NOT NULL, ref TEXT NOT NULL, pinned_at REAL, group_id INTEGER, archived_at REAL, deleted_at REAL,
        PRIMARY KEY (kind, ref));
    """,
    # 7: the workflow recorder (core/recorder.py, 2026-10-10): a recorded workflow (its structured steps + assertions live in the
    # `workflow` JSON, editable in place) and one row per replay with its evidence-based verdict. Screenshots and other artifacts use
    # the existing files/ storage, referenced from the run's `result` JSON. No secrets in either (recorder.py skips them).
    """
    CREATE TABLE recordings (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT, target_app TEXT, created_at REAL NOT NULL, updated_at REAL,
        workflow TEXT NOT NULL);
    CREATE TABLE test_runs (
        id INTEGER PRIMARY KEY, recording_id TEXT NOT NULL, started_at REAL NOT NULL, finished_at REAL, status TEXT NOT NULL,
        passed INTEGER, failed INTEGER, skipped INTEGER, duration_ms INTEGER, result TEXT, task_id TEXT);
    CREATE INDEX test_runs_rec ON test_runs(recording_id, id);
    """,
    # 8: goals (core/goals.py, 2026-10-15): the owner's words, the group whose to-dos are the plan's steps, where it stands (status,
    # the step running, when it last moved and was last checked in on, why it paused)
    """
    CREATE TABLE goals (
        id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL, text TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
        created_at REAL NOT NULL, progress_at REAL, checkin_at REAL, step_id INTEGER, note TEXT);
    """,
    # 9: a coding task's tests (core/evidence.py, 2026-10-17, after Dotpals): the verdict on the code as the task left it (state, counts,
    # what failed and why, who ran them and when, the repair tries), shown on its card and in the notch
    """
    ALTER TABLE tasks ADD COLUMN tests TEXT;
    """,
    # 10 (2026-10-17): who asked (a bot's name, else the agent's) and whether its card may offer Always allow (router.standing)
    """
    ALTER TABLE permissions ADD COLUMN who TEXT;
    ALTER TABLE permissions ADD COLUMN always INTEGER;
    """,
    # 11 (2026-10-27, the owner's master loop): a task may wait for others (`after`: the ids that must be COMPLETED first); the
    # request that made several tasks is their group (route.group = its message id): independent parts run side by side,
    # dependent ones in order, and the last to end reports for all of them
    """
    ALTER TABLE tasks ADD COLUMN after TEXT;
    """,
    # 12 (2026-10-27, docs/adr/0009): the phone companion's paired devices: platform and app, what each may do (approve, control),
    # where it last called from, when it was revoked or rotated, and the previous secret's hash kept a short while after a
    # rotation. Hashes only: a secret is never stored
    """
    ALTER TABLE devices ADD COLUMN platform TEXT;
    ALTER TABLE devices ADD COLUMN app_version TEXT;
    ALTER TABLE devices ADD COLUMN capabilities TEXT;
    ALTER TABLE devices ADD COLUMN last_address TEXT;
    ALTER TABLE devices ADD COLUMN revoked_at REAL;
    ALTER TABLE devices ADD COLUMN rotated_at REAL;
    ALTER TABLE devices ADD COLUMN previous_hash TEXT;
    ALTER TABLE devices ADD COLUMN previous_until REAL;
    """,
    # 13 (2026-11-02, docs/adr/0026, the shared context engine, core/context.py): what a conversation is building, as a specification its
    # follow-ups extend: objective, requirements / constraints / decisions (each with the message it came from and its state), the
    # deliverable's latest version and every earlier one (message ids: the texts stay in `messages`), the tasks run for it, its project.
    # Rows beside the messages they point at, never a second store of the texts
    """
    CREATE TABLE specs (
        id INTEGER PRIMARY KEY, created_at REAL NOT NULL, updated_at REAL NOT NULL, status TEXT NOT NULL, kind TEXT NOT NULL,
        chat_since INTEGER NOT NULL, project_id INTEGER, title TEXT NOT NULL, objective TEXT NOT NULL,
        requirements TEXT NOT NULL, constraints TEXT NOT NULL, decisions TEXT NOT NULL,
        artifact_id INTEGER, versions TEXT NOT NULL, task_ids TEXT NOT NULL, summary TEXT, source INTEGER);
    CREATE INDEX specs_live ON specs(status, updated_at);
    """,
    # 14 (2026-11-03, core/notes.py, the owner's "Notch: Complete Notes Experience"): the owner's notes, written in the notch's editor and
    # by Monday ("create a note about…"). body: Markdown as the editor writes it; text: its words alone (search, snippets, a model);
    # tags: JSON; pinned; archived_at; deleted_at (a soft delete the notch can undo); source: desktop / monday / phone.
    """
    CREATE TABLE notes (
        id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '',
        tags TEXT NOT NULL DEFAULT '[]', folder TEXT, pinned INTEGER NOT NULL DEFAULT 0, archived_at REAL, deleted_at REAL,
        created_at REAL NOT NULL, updated_at REAL NOT NULL, source TEXT);
    CREATE INDEX notes_live ON notes(deleted_at, archived_at, pinned, updated_at);
    """,
    # 15 (2026-11-03, docs/adr/0029, the owner: "before doing any task, it thinks, makes a perfect to-do"): an agent's own to-do (dsh's
    # todo_write, an ACP plan update) kept on its task as JSON rows {index, total, label, status}, shown as Monday's own plans are
    """
    ALTER TABLE tasks ADD COLUMN plan TEXT;
    """,
    # (2026-11-07, docs/adr/0032) MOM's own record (core/meeting.py): one row per meeting, every finalized line as it comes (seq is unique per
    # meeting: a re-read after a crash can't double one), its voices, what was noted from it with the lines that say so. No audio here.
    """
    CREATE TABLE meetings (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL, sources TEXT NOT NULL DEFAULT '[]', devices TEXT, note_id TEXT, model TEXT,
        started_at REAL NOT NULL, ended_at REAL, seconds REAL NOT NULL DEFAULT 0, extracted_to INTEGER NOT NULL DEFAULT 0, notes_by TEXT,
        mom TEXT, mom_by TEXT, note_hash TEXT, error TEXT, updated_at REAL NOT NULL);
    CREATE TABLE meeting_speakers (
        id INTEGER PRIMARY KEY, meeting_id TEXT NOT NULL, label TEXT NOT NULL, name TEXT, basis TEXT NOT NULL, source TEXT, turns INTEGER NOT NULL DEFAULT 1, centroid TEXT);
    CREATE TABLE meeting_segments (
        id INTEGER PRIMARY KEY, meeting_id TEXT NOT NULL, seq INTEGER NOT NULL, t0 REAL NOT NULL, t1 REAL NOT NULL, at REAL NOT NULL, source TEXT NOT NULL,
        speaker_id INTEGER, text TEXT NOT NULL, lang TEXT, confidence REAL, status TEXT NOT NULL DEFAULT 'final', edited INTEGER NOT NULL DEFAULT 0,
        UNIQUE(meeting_id, seq));
    CREATE TABLE meeting_items (
        id INTEGER PRIMARY KEY, meeting_id TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, owner TEXT, due TEXT, segments TEXT NOT NULL DEFAULT '[]',
        unsure INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open', done_at REAL, todo_id INTEGER, edited INTEGER NOT NULL DEFAULT 0, by_model INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL, updated_at REAL NOT NULL);
    CREATE INDEX meetings_when ON meetings(started_at);
    CREATE INDEX meeting_segments_when ON meeting_segments(meeting_id, t0);
    CREATE INDEX meeting_items_of ON meeting_items(meeting_id, kind);
    """,
    # feedback (core/feedback.py, 2026-11-12, the owner's brief Part 8): evidence of how the work went, for learning; scoped per project
    """
    CREATE TABLE feedback (
        id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, task_id TEXT, message_id INTEGER, project_id INTEGER, agent TEXT,
        model TEXT, scope TEXT NOT NULL DEFAULT 'global', detail TEXT);
    CREATE INDEX feedback_kind ON feedback(kind, ts);
    CREATE INDEX feedback_scope ON feedback(scope, kind, id);
    """,
    # (2026-11-15, docs/adr/0036) a recording the owner gives Monday is a meeting like a recorded one (core/uploads.py): where it came from
    # (origin: live / upload), the file it was read from (media: its path and what it holds, never the file), where its reading stands
    # (stage, read_to: the second the file is read and stored up to, so a stop or a crash goes on from there), when it was held if the
    # file says (held_at), and what a model wrote for the document (head: JSON, so every output is drawn from the record, not parsed back
    # out of a document). A line can be a stretch with no words (status failed / unclear, `why` says which). What a picture shows
    # (meeting_visuals: a slide's or a shared screen's words, read on this PC) is kept apart from what was said, and an item says which
    # it rests on (basis: spoken / shown / both).
    """
    ALTER TABLE meetings ADD COLUMN origin TEXT NOT NULL DEFAULT 'live';
    ALTER TABLE meetings ADD COLUMN media TEXT;
    ALTER TABLE meetings ADD COLUMN stage TEXT;
    ALTER TABLE meetings ADD COLUMN read_to REAL NOT NULL DEFAULT 0;
    ALTER TABLE meetings ADD COLUMN held_at REAL;
    ALTER TABLE meetings ADD COLUMN head TEXT;
    ALTER TABLE meetings ADD COLUMN mom_edited INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE meeting_segments ADD COLUMN why TEXT;
    ALTER TABLE meeting_items ADD COLUMN visuals TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE meeting_items ADD COLUMN basis TEXT NOT NULL DEFAULT 'spoken';
    ALTER TABLE meeting_items ADD COLUMN priority TEXT;
    CREATE TABLE meeting_visuals (
        id INTEGER PRIMARY KEY, meeting_id TEXT NOT NULL, t0 REAL NOT NULL, t1 REAL NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
        caption TEXT, by TEXT, image TEXT, words INTEGER NOT NULL DEFAULT 0, noted INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'kept');
    CREATE INDEX meeting_visuals_of ON meeting_visuals(meeting_id, t0);
    """,
    # 2026-11-26 (docs/adr/0043): each line's voice (the engine's CAM++ reading), kept apart from the lines so who said what can be read again
    # once the whole meeting is in (meeting.recluster): the owner's MOM put every voice but one under "Speaker 1"
    """
    CREATE TABLE meeting_voices (meeting_id TEXT NOT NULL, seq INTEGER NOT NULL, voice TEXT NOT NULL, PRIMARY KEY (meeting_id, seq));
    """,
    # 2026-12-20 (Phase 8): every delivery to one of the owner's webhooks and what became of it (core/webhooks.py keeps the newest 2,000)
    """
    CREATE TABLE hook_deliveries (
        id INTEGER PRIMARY KEY, hook TEXT NOT NULL, at REAL NOT NULL, outcome TEXT NOT NULL, status INTEGER NOT NULL, event TEXT, delivery TEXT,
        run TEXT, why TEXT, preview TEXT);
    CREATE INDEX hook_deliveries_of ON hook_deliveries(hook, id);
    """,
    # 2026-12-20: the conversation a spec was made in (bots.CONV_SQL: "" the main chat's, "Scout" / "Scout/1f2e" a bot's, "room:<id>" a room's), so a
    # bot's follow-up never reaches for what another conversation made
    """
    ALTER TABLE specs ADD COLUMN conv TEXT NOT NULL DEFAULT '';
    UPDATE specs SET conv = COALESCE((SELECT COALESCE('room:' || json_extract(m.meta, '$.chatroom'), json_extract(m.meta, '$.to_bot'), '')
        FROM messages m WHERE m.id = specs.source), '');
    """,
]

JSON_COLS = {"meta", "data", "files_changed", "usage", "graphify", "route", "detail", "answers", "steps", "commands", "marks", "jev",
             "workflow", "result", "tests", "after", "capabilities", "requirements", "constraints", "decisions", "versions", "task_ids", "tags",
             "plan", "sources", "devices", "segments", "centroid", "media", "head", "visuals"}
ACTIVE = ("QUEUED", "STARTING", "RUNNING", "WAITING", "WAITING_FOR_PERMISSION", "WAITING_FOR_USER",
          "VERIFYING")  # VERIFYING (2026-11-12): the agent says it finished; Monday is checking the screen / the tests before "done"
ENDED = ("COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED")  # INTERRUPTED (2026-10-31): Core stopped while it ran (interrupt_orphans)
INTERRUPTED_WHY = "Monday Core stopped while this task was under way."
LATENCY_KEEP = 500
REFLEX_KEEP = 5000  # reflex_calls rows kept (the newest)


def _row(r):
    if r is None:
        return None
    d = dict(r)
    for k in JSON_COLS & d.keys():
        if isinstance(d[k], str) and d[k][:1] in ("{", "["):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    return d


def _val(v):
    return json.dumps(v) if isinstance(v, (dict, list)) else v


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.c = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("PRAGMA foreign_keys=ON")
        ver = self.c.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[ver:], start=ver + 1):
            self.c.executescript(f"BEGIN;{sql};PRAGMA user_version={i};COMMIT;")

    # -- generic helpers ---------------------------------------------------
    def one(self, sql, *args):
        return _row(self.c.execute(sql, args).fetchone())

    def all(self, sql, *args):
        return [_row(r) for r in self.c.execute(sql, args).fetchall()]

    def insert(self, table, **cols):
        keys = ",".join(cols)
        marks = ",".join("?" * len(cols))
        cur = self.c.execute(f"INSERT INTO {table} ({keys}) VALUES ({marks})",
                             [_val(v) for v in cols.values()])
        return cur.lastrowid

    def update(self, table, key, key_val, **cols):
        sets = ",".join(f"{k}=?" for k in cols)
        self.c.execute(f"UPDATE {table} SET {sets} WHERE {key}=?",
                       [_val(v) for v in cols.values()] + [key_val])

    # -- settings ----------------------------------------------------------
    def setting(self, key, default=None):
        r = self.c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_setting(self, key, value):
        self.c.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    # -- tasks -------------------------------------------------------------
    def new_task_id(self):
        year = time.strftime("%Y")
        n = self.c.execute("SELECT COUNT(*) FROM tasks WHERE id LIKE ?", (f"TASK-{year}-%",)).fetchone()[0]
        return f"TASK-{year}-{n + 1:04d}"

    def task(self, task_id):
        return self.one("SELECT t.*, p.name AS project, p.path AS project_path FROM tasks t "
                        "LEFT JOIN projects p ON p.id=t.project_id WHERE t.id=?", task_id)

    def tasks(self, statuses=None, limit=100):
        # a task the owner deleted is gone from every list (core/side.py); its receipts and events stay. Nor is a preflight's test task
        # in any list (2026-11-26: the window's Tasks page showed its "READY" tasks; the phone already left them out, remote._test)
        sql = ("SELECT t.*, p.name AS project FROM tasks t LEFT JOIN projects p ON p.id=t.project_id "
               "WHERE t.id NOT IN (SELECT ref FROM side WHERE kind='task' AND deleted_at IS NOT NULL) AND COALESCE(t.source, '') != 'preflight'")
        args = []
        if statuses:
            sql += f" AND t.status IN ({','.join('?' * len(statuses))})"
            args = list(statuses)
        return self.all(sql + " ORDER BY t.created_at DESC LIMIT ?", *args, limit)

    def interrupt_orphans(self):
        """A task can't outlive Core (its worker processes die with it). One that was active is INTERRUPTED, not FAILED (2026-10-31,
        docs/adr/0021, after DeepSeek Harness' interrupted turns): its step under way is marked "interrupted" (it may or may not have
        happened) with `asked` when it was still waiting for the owner (their yes, or their browser back), so it never acted;
        executor.recovery reads that. A permission still waiting expires. -> the ids."""
        now = time.time()
        waiting = {r["task_id"] for r in self.all("SELECT task_id FROM permissions WHERE status='PENDING'")}
        orphans = self.all(f"SELECT id, steps FROM tasks WHERE status IN ({','.join('?' * len(ACTIVE))})", *ACTIVE)
        for t in orphans:
            steps = [{**s, "status": "interrupted", "verified": None, "asked": t["id"] in waiting or s["status"] == "waiting"}
                     if s and s.get("status") in ("running", "waiting") else s for s in t.get("steps") or []]
            self.update("tasks", "id", t["id"], status="INTERRUPTED", finished_at=now, error=INTERRUPTED_WHY,
                        **({"steps": steps} if steps else {}))
        self.c.execute("UPDATE permissions SET status='EXPIRED', decided_at=? WHERE status='PENDING'", (now,))
        self.end_runs()
        return [t["id"] for t in orphans]

    def end_runs(self, recording_id=None):
        """A replay still marked running that nothing runs any more (this recording's, or at a start every one's) is INTERRUPTED (2026-12-22)."""
        self.c.execute("UPDATE test_runs SET status='INTERRUPTED', finished_at=? WHERE status='RUNNING' AND recording_id=COALESCE(?, recording_id)",
                       (time.time(), recording_id))

    # -- latency traces ------------------------------------------------------
    def mark(self, message_id, source=None, **marks):
        """Merge timing marks (epoch ms) into one command's trace. First write of a mark wins: it's when it happened."""
        if not message_id:
            return
        row = self.one("SELECT marks FROM latency WHERE message_id=?", message_id)
        cur = (row or {}).get("marks") or {}
        cur.update({k: v for k, v in marks.items() if v is not None and k not in cur})
        self.c.execute("INSERT INTO latency(message_id, marks, source, updated_at) VALUES(?,?,?,?) ON CONFLICT(message_id) DO UPDATE "
                       "SET marks=excluded.marks, source=COALESCE(latency.source, excluded.source), updated_at=excluded.updated_at",
                       (message_id, json.dumps(cur), source, time.time()))
        if message_id % 100 == 0:
            self.c.execute("DELETE FROM latency WHERE message_id < ?", (message_id - LATENCY_KEEP * 4,))

    # -- events ------------------------------------------------------------
    def events_after(self, after_id, limit=500):
        return self.all("SELECT * FROM events WHERE id>? ORDER BY id LIMIT ?", after_id, limit)

    def task_events(self, task_id, after_id=0, limit=1000):
        return self.all("SELECT * FROM events WHERE task_id=? AND id>? ORDER BY id LIMIT ?",
                        task_id, after_id, limit)
