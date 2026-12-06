"""SQLite checkpoints and a durable, fail-closed attempt ledger."""

import fcntl
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from .benchmark import encoded
from .settings import STAGES


class Pause(RuntimeError):
    """A recoverable pause with progress saved."""


class Store:
    def __init__(self, folder: Path, create=False):
        self.folder = folder
        if create:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not folder.is_dir() or (not create and not (folder / "run.sqlite3").is_file()):
            raise ValueError("Run directory does not contain a saved experiment")

    def __enter__(self):
        self.lock = (self.folder / "run.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise Pause("An experiment process is already working in this run directory") from None
        try:
            self.db = sqlite3.connect(self.folder / "run.sqlite3")
            self.db.row_factory = sqlite3.Row
            self.db.executescript("""
                PRAGMA synchronous=FULL;
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (
                    id INTEGER PRIMARY KEY, task TEXT NOT NULL, stage TEXT NOT NULL,
                    started REAL NOT NULL, elapsed REAL, error TEXT, http_status INTEGER,
                    usage TEXT, model_version TEXT, finish_reason TEXT, text TEXT
                );
                CREATE TABLE IF NOT EXISTS available_runs (
                    task TEXT, source_hash TEXT, value TEXT NOT NULL, PRIMARY KEY (task, source_hash)
                );
                CREATE TABLE IF NOT EXISTS selections (task TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS scores (task TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (phase TEXT, started REAL, elapsed REAL);
            """)
            columns = {row["name"] for row in self.db.execute("PRAGMA table_info(attempts)")}
            if "input_bytes" not in columns:
                self.db.execute("ALTER TABLE attempts ADD COLUMN input_bytes INTEGER NOT NULL DEFAULT 0")
            self.db.execute("UPDATE attempts SET error = 'interrupted' WHERE elapsed IS NULL AND error IS NULL")
            self.db.commit()
        except BaseException:
            if hasattr(self, "db"):
                self.db.close()
            self.lock.close()
            raise
        return self

    def __exit__(self, *exc):
        self.db.close()
        self.lock.close()

    def get(self, key):
        row = self.db.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    def put(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)", (key, encoded(value)))
        self.db.commit()

    def freeze_manifest(self, manifest):
        old = self.get("manifest")
        if old is None:
            self.put("manifest", manifest)
        elif old != manifest:
            raise ValueError("Run configuration, prepared data or runner differs from the saved manifest")

    @contextmanager
    def session(self, phase):
        key = self.db.execute("INSERT INTO sessions VALUES (?, ?, NULL)", (phase, time.time())).lastrowid
        self.db.commit()
        started = time.monotonic()
        try:
            yield
        finally:
            self.db.execute("UPDATE sessions SET elapsed = ? WHERE rowid = ?", (time.monotonic() - started, key))
            self.db.commit()

    def stage_attempts(self, task, stage):
        return self.db.execute("SELECT * FROM attempts WHERE task = ? AND stage = ? ORDER BY id",
                               (task, stage)).fetchall()

    def reserve(self, task, stage, settings, input_bytes=0):
        if stage not in STAGES:
            raise ValueError("Unknown request stage")
        totals = self.db.execute("SELECT count(*), max(started) FROM attempts").fetchone()
        total, last = totals
        distinct = self.db.execute("SELECT count(*) FROM (SELECT DISTINCT task, stage FROM attempts)").fetchone()[0]
        existing = len(self.stage_attempts(task, stage))
        if total >= settings.attempt_cap:
            if existing and existing < 2:
                return None
            raise Pause("The API attempt cap has been reached")
        if existing >= 2 or (existing and total - distinct >= settings.attempt_cap - settings.planned):
            return None
        now = time.time()
        until = self.get("cooldown_until") or 0
        if until > now:
            raise Pause(f"Gemini requested a cooldown. Retry in at least {int(until - now) + 1} seconds")
        recent = self.db.execute(
            "SELECT started FROM attempts WHERE started > ? ORDER BY started", (now - 86400,)
        ).fetchall()
        if len(recent) >= settings.daily_attempt_limit:
            delay = recent[-settings.daily_attempt_limit][0] + 86400 - now
            raise Pause(f"The local rolling daily attempt limit has been reached. Retry in {int(delay) + 1} seconds")
        if last and last + settings.min_interval_seconds > now:
            time.sleep(last + settings.min_interval_seconds - now)
        if input_bytes > settings.input_bytes_per_minute:
            raise Pause("A single request exceeds the local input-byte budget")
        now = time.time()
        recent_inputs = self.db.execute(
            "SELECT started, input_bytes FROM attempts WHERE started > ? ORDER BY started", (now - 60,)
        ).fetchall()
        budget = settings.input_bytes_per_minute
        used = sum(row["input_bytes"] for row in recent_inputs)
        for row in recent_inputs:
            if used + input_bytes <= budget:
                break
            used -= row["input_bytes"]
            until = row["started"] + 60
            if used + input_bytes <= budget:
                time.sleep(max(0, until - time.time()))
        cursor = self.db.execute("INSERT INTO attempts (task, stage, started, input_bytes) VALUES (?, ?, ?, ?)",
                                 (task, stage, time.time(), input_bytes))
        self.db.commit()  # Count the attempt before touching the network.
        return cursor.lastrowid

    def finish(self, attempt, reply):
        previous = self.get("resolved_model_version")
        if reply.model_version and previous and previous != reply.model_version:
            reply = replace(reply, text=None, error="model_version_changed")
            self.db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)",
                            ("model_version_changed", encoded(True)))
        elif reply.model_version and previous is None:
            self.db.execute("INSERT INTO metadata VALUES (?, ?)",
                            ("resolved_model_version", encoded(reply.model_version)))
        self.db.execute(
            """UPDATE attempts SET elapsed = ?, error = ?, http_status = ?, usage = ?,
               model_version = ?, finish_reason = ?, text = ? WHERE id = ?""",
            (reply.elapsed, reply.error, reply.http_status, encoded(reply.usage), reply.model_version,
             reply.finish_reason, reply.text, attempt),
        )
        if reply.cooldown_seconds:
            self.db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)",
                            ("cooldown_until", encoded(time.time() + reply.cooldown_seconds)))
        self.db.commit()
        return reply

    def available(self, task, source_hash, evaluator):
        row = self.db.execute("SELECT value FROM available_runs WHERE task = ? AND source_hash = ?",
                              (task, source_hash)).fetchone()
        if row:
            return json.loads(row["value"])
        value = evaluator()
        self.db.execute("INSERT INTO available_runs VALUES (?, ?, ?)", (task, source_hash, encoded(value)))
        self.db.commit()
        return value

    def record(self, table, task, value):
        self.db.execute(f"INSERT INTO {table} VALUES (?, ?)", (task, encoded(value)))
        self.db.commit()

    def results(self, table):
        return {row["task"]: json.loads(row["value"]) for row in self.db.execute(f"SELECT * FROM {table}")}

    def public_attempts(self):
        rows = self.db.execute("""SELECT id, task, stage, started, elapsed, error, http_status, usage, input_bytes,
                                  model_version, finish_reason FROM attempts ORDER BY id""")
        return [dict(row, usage=json.loads(row["usage"]) if row["usage"] else {}) for row in rows]
