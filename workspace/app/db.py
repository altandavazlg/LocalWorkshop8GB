"""SQLite storage. Every finished step is saved at once, so a crash loses at most one step."""
import contextlib
import json
import sqlite3
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT, created REAL NOT NULL,
  updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role TEXT NOT NULL, kind TEXT NOT NULL, model TEXT, tag TEXT,
  content TEXT NOT NULL DEFAULT '', thinking TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL, note TEXT, meta TEXT NOT NULL DEFAULT '{}',
  run_id TEXT, step INTEGER, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS messages_by_conversation ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  topic_id INTEGER NOT NULL, plan TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS files (
  id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  name TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, note TEXT,
  approved INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pages (
  file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  number INTEGER NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL,
  text TEXT NOT NULL DEFAULT '', edited INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (file_id, number));
"""
# One entry per change of the tables, oldest first. Never edit an entry that was released: add one.
CHANGES = [
    SCHEMA,
    "ALTER TABLE files ADD COLUMN page_range TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE files ADD COLUMN reader TEXT NOT NULL DEFAULT 'auto'",
    "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # A project is a conversation without messages: its files are used by all chats in it.
    "ALTER TABLE conversations ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0;"
    "ALTER TABLE conversations ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat';"
    "ALTER TABLE conversations ADD COLUMN project_id TEXT REFERENCES conversations(id)"
    " ON DELETE SET NULL",
]
# status of messages and runs: running, complete, stopped (by the user), interrupted (program
# closed or crashed), error. Status of files: reading, ready, stopped, interrupted, error.

DEFAULTS = {"name_chats": True,       # the small model names new conversations
            "keep_summary": True,     # and sums up a discussion before its parts are deleted
            "improve_prompts": False,  # and rewrites every prompt before it is sent
            "notify": True,           # a message from Windows when a video is ready
            "look_for_updates": True}


def new_id():
    return uuid.uuid4().hex[:16]


class DB:
    def __init__(self, path):
        self.con = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.execute("PRAGMA journal_mode = WAL")
        self._upgrade(path)

    def _upgrade(self, path):
        """Bring conversations from an earlier version up to date, after making a copy."""
        have = self.con.execute("PRAGMA user_version").fetchone()[0]
        if have > len(CHANGES):
            self.con.close()
            raise RuntimeError("These conversations were saved by a newer version of the program. "
                               "Update the program to open them.")
        fresh = not self.con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        if have == len(CHANGES):
            return
        if not fresh:
            with contextlib.closing(sqlite3.connect(f"{path}.before-{len(CHANGES)}")) as copy:
                self.con.backup(copy)
        for number, change in enumerate(CHANGES[have:], have + 1):
            self.con.executescript(f"BEGIN; {change}; PRAGMA user_version = {number}; COMMIT;")

    def close(self):
        self.con.close()

    def all(self, sql, *args):
        return [self._row(r) for r in self.con.execute(sql, args)]

    def one(self, sql, *args):
        r = self.con.execute(sql, args).fetchone()
        return self._row(r) if r else None

    def run(self, sql, *args):
        return self.con.execute(sql, args)

    @staticmethod
    def _row(row):
        d = dict(row)
        for key in ("meta", "plan"):
            if key in d:
                d[key] = json.loads(d[key])
        return d

    def recover(self):
        """Whatever still says 'running' at startup was cut off by a crash or a shutdown."""
        self.run("UPDATE messages SET status='interrupted' WHERE status='running'")
        self.run("UPDATE runs SET status='interrupted' WHERE status='running'")
        self.run("UPDATE files SET status='interrupted' WHERE status='reading'")
        self.run("UPDATE pages SET status='waiting' WHERE status='reading'")

    # settings: only what the user changed is saved, so better defaults reach everyone else
    def settings(self):
        saved = {r["key"]: json.loads(r["value"]) for r in self.all("SELECT * FROM settings")}
        return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}

    def set_settings(self, changes):
        for key, value in changes.items():
            self.run("INSERT OR REPLACE INTO settings VALUES (?,?)", key, json.dumps(value))
        return self.settings()

    # conversations
    def create_conversation(self, model, project=None, kind="chat", title="New conversation"):
        cid, now = new_id(), time.time()
        self.run("INSERT INTO conversations (id, title, model, created, updated, kind, project_id)"
                 " VALUES (?,?,?,?,?,?,?)", cid, title, model, now, now, kind, project)
        return self.conversation(cid)

    def conversation(self, cid):
        return self.one("SELECT * FROM conversations WHERE id=?", cid)

    def conversations(self):
        return self.all("SELECT * FROM conversations ORDER BY updated DESC")

    def touch(self, cid, model=None):
        self.run("UPDATE conversations SET updated=?, model=COALESCE(?, model) WHERE id=?",
                 time.time(), model, cid)

    # messages
    def add_message(self, cid, role, kind, content="", *, model=None, status="complete",
                    run_id=None, step=None):
        cur = self.run("INSERT INTO messages (conversation_id, role, kind, model, content, status,"
                       " run_id, step, created) VALUES (?,?,?,?,?,?,?,?,?)",
                       cid, role, kind, model, content, status, run_id, step, time.time())
        return self.message(cur.lastrowid)

    def message(self, mid):
        return self.one("SELECT * FROM messages WHERE id=?", mid)

    def messages(self, cid):
        return self.all("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", cid)

    def update_message(self, mid, **fields):
        self._update("messages", "id", mid, fields)
        return self.message(mid)

    # runs
    def create_run(self, cid, topic_id, plan):
        rid = new_id()
        self.run("INSERT INTO runs VALUES (?,?,?,?,?,?)", rid, cid, topic_id, json.dumps(plan),
                 "running", time.time())
        return self.one("SELECT * FROM runs WHERE id=?", rid)

    def last_run(self, cid):
        return self.one("SELECT * FROM runs WHERE conversation_id=? ORDER BY topic_id DESC LIMIT 1",
                        cid)

    # files
    def create_file(self, fid, cid, name, kind, status, ready=0, reader="auto"):
        self.run("INSERT INTO files (id, conversation_id, name, kind, status, note, approved,"
                 " active, created, page_range, reader) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 fid, cid, name, kind, status, None, ready, ready, time.time(), "", reader)
        return self.file(fid)

    def file(self, fid):
        return self.one("SELECT * FROM files WHERE id=?", fid)

    def files(self, cid):
        return self.all("SELECT f.*, (SELECT COUNT(*) FROM pages p WHERE p.file_id=f.id) AS pages,"
                        " (SELECT COUNT(*) FROM pages p WHERE p.file_id=f.id AND p.status='done')"
                        " AS pages_done FROM files f WHERE conversation_id=? ORDER BY created", cid)

    def all_files(self, cid):
        """Files a chat can use: those of its project first, then its own."""
        project = self.conversation(cid)["project_id"]
        return (self.files(project) if project else []) + self.files(cid)

    def pages(self, fid):
        return self.all("SELECT * FROM pages WHERE file_id=? ORDER BY number", fid)

    def update_file(self, fid, **fields):
        self._update("files", "id", fid, fields)

    def update_page(self, fid, number, **fields):
        names = ", ".join(f"{k}=?" for k in fields)
        self.run(f"UPDATE pages SET {names} WHERE file_id=? AND number=?", *fields.values(), fid,
                 number)

    def _update(self, table, key, value, fields):
        if "meta" in fields:
            fields = {**fields, "meta": json.dumps(fields["meta"])}
        names = ", ".join(f"{k}=?" for k in fields)  # names come from our code, never from input
        self.run(f"UPDATE {table} SET {names} WHERE {key}=?", *fields.values(), value)
