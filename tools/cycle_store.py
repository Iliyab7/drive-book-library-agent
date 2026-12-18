"""Private single-host coordinator journal. A real OS lock fences overlapping turns."""

from __future__ import annotations

import time
import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Busy(Exception):
    pass


@contextmanager
def coordinator_lock(root):
    root.mkdir(exist_ok=True, parents=True)
    with (root / "controller.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            raise Busy("coordinator already running on the bound host") from err
        yield


class Journal:
    """Only the bound controller writes. Journal is an outbox/cache for remote state."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, source TEXT NOT NULL, sha TEXT NOT NULL,
            stage TEXT NOT NULL, priority INTEGER NOT NULL, payload TEXT NOT NULL);
          CREATE INDEX IF NOT EXISTS jobs_by_hash ON jobs(sha);
          CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY, id TEXT UNIQUE, payload TEXT NOT NULL, synced INTEGER DEFAULT 0);
          CREATE TABLE IF NOT EXISTS binding (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)

    def bind(self, name, value):
        prior = self.db.execute(
            "SELECT value FROM binding WHERE name=?", (name,)
        ).fetchone()
        if prior and prior[0] != value:
            raise ValueError(f"journal binding changed: {name}")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO binding VALUES (?,?)", (name, value))

    def get(self, key):
        row = self.db.execute("SELECT payload FROM jobs WHERE id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def by_hash(self, sha):
        row = self.db.execute("SELECT id FROM jobs WHERE sha=?", (sha,)).fetchone()
        return self.get(row[0]) if row else None

    def candidates(self, size=100):
        # Keyset pagination, stable during enumeration (caller acts after enumeration).
        cursor = (-1, "")
        while True:
            rows = self.db.execute(
                """SELECT priority,id FROM jobs
                WHERE stage NOT IN ('delivered','partial_delivery','blocked') AND (priority,id) > (?,?)
                ORDER BY priority,id LIMIT ?""",
                (*cursor, size),
            ).fetchall()
            if not rows:
                break
            yield from (row[1] for row in rows)
            cursor = rows[-1]

    def save(self, job, event):
        old = self.get(job["id"])
        if old == job:
            return
        if getattr(self, "timing", None) and event in {
            "text_checkpoint_verified",
            "correction_checkpoint_verified",
            "artifacts_built",
            "review_recorded",
            "qa_recorded",
            "correction_requested",
        }:
            stage, start = self.timing
            name = stage if stage in ("review", "qa") else "production"
            durations = job.setdefault("seconds", {})
            durations[name] = durations.get(name, 0) + time.monotonic() - start
            self.timing = None
        job["sequence"] = (old or {}).get("sequence", 0) + 1
        job["updated"] = stamp()
        job["last_event"] = event
        if event in ("text_checkpoint_verified", "correction_checkpoint_verified"):
            job["last_text_at"] = job["updated"]
        data = encode(job)
        priority = 2 if job["stage"] == "queued" else 0
        with self.db:
            self.db.execute(
                """INSERT INTO jobs VALUES (?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET stage=excluded.stage,priority=excluded.priority,payload=excluded.payload""",
                (job["id"], job["source"], job["sha"], job["stage"], priority, data),
            )
            self.db.execute(
                "INSERT INTO events(id,payload) VALUES (?,?)",
                (f"{job['id']}:{job['sequence']}", data),
            )

    def restore(self, job):
        old = self.get(job["id"])
        other = self.by_hash(job["sha"])
        if (
            other
            and other["id"] != job["id"]
            and not (other.get("identity_conflict") and job.get("identity_conflict"))
        ):
            raise sqlite3.IntegrityError("another stable version uses this source hash")
        if old:
            if old["sha"] != job["sha"] or old["source"] != job["source"]:
                raise ValueError("remote/local identity conflict")
            if old["sequence"] > job["sequence"]:
                return
            if old["sequence"] == job["sequence"]:
                if old != job:
                    raise ValueError("divergent journals for this controller")
                return
        priority = 2 if job["stage"] == "queued" else 0
        with self.db:
            self.db.execute(
                """INSERT INTO jobs VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                stage=excluded.stage,priority=excluded.priority,payload=excluded.payload""",
                (
                    job["id"],
                    job["source"],
                    job["sha"],
                    job["stage"],
                    priority,
                    encode(job),
                ),
            )
