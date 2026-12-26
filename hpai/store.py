"""The local prompt database: one row per prompt, holding the record that README.md describes."""

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS prompts (
  id TEXT PRIMARY KEY,
  harness TEXT NOT NULL,
  author TEXT NOT NULL,
  utc TEXT,
  record TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS prompts_by_time ON prompts(utc);
CREATE INDEX IF NOT EXISTS prompts_by_source ON prompts(harness, author);
"""


def refuse_repo(path):
    """Prompts are private, so nothing that holds them may be written inside this repo."""
    path = Path(path).resolve()
    if path.is_relative_to(Path(__file__).resolve().parents[1]):
        raise SystemExit("%s is inside the repo. Prompts must stay outside it." % path)
    return path


def open_store(path):
    path = refuse_repo(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    return db


def _place(seen):
    return seen["machine"], seen["file"], seen["locator"]


def save(db, records):
    """Add or refresh records. Safe to repeat: every place a prompt was seen is kept once."""
    counts = {"new": 0, "changed": 0, "unchanged": 0}
    with db:
        for record in records:
            row = db.execute("SELECT record FROM prompts WHERE id = ?", (record["id"],)).fetchone()
            if row:
                old = json.loads(row[0])
                places = {_place(s): s for s in old["seenIn"]}
                places.update((_place(s), s) for s in record["seenIn"])
                record = {**record, "seenIn": list(places.values())}
                if record == old:
                    counts["unchanged"] += 1
                    continue
            counts["changed" if row else "new"] += 1
            db.execute("INSERT OR REPLACE INTO prompts VALUES (?, ?, ?, ?, ?)", (
                record["id"], record["harness"]["name"], record["author"]["kind"],
                record["timestamp"]["utc"], json.dumps(record, ensure_ascii=False)))
    return counts
