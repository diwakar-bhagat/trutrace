"""SQLite queue. One row per post; status says where it is in the pipeline.

new -> filtered | scored -> drafted | draft_failed | skipped -> sent | skipped
Nothing here sends anything: `sent` means the human marked it sent.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    handle TEXT NOT NULL,
    author_name TEXT,
    bio TEXT,
    text TEXT NOT NULL,
    created_at TEXT,
    likes INTEGER NOT NULL DEFAULT 0,
    ingested_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    score INTEGER,
    score_reason TEXT,
    red_flags TEXT,
    draft TEXT,
    draft_lines TEXT,
    drafted_at TEXT,
    sent_at TEXT,
    note TEXT
);
CREATE INDEX IF NOT EXISTS posts_status ON posts(status);
CREATE INDEX IF NOT EXISTS posts_handle ON posts(handle);
"""


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def insert_post(db: sqlite3.Connection, post: dict, now: datetime) -> bool:
    """Insert a normalized post. Returns False if the id was already known."""
    cursor = db.execute(
        """INSERT OR IGNORE INTO posts
           (id, url, handle, author_name, bio, text, created_at, likes, ingested_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            post["id"],
            post["url"],
            post["handle"].lower(),
            post.get("author_name"),
            post.get("bio"),
            post["text"],
            post.get("created_at"),
            int(post.get("likes") or 0),
            iso(now),
        ),
    )
    db.commit()
    return cursor.rowcount == 1


def by_status(db: sqlite3.Connection, status: str, limit: int | None = None) -> list[sqlite3.Row]:
    order = "score DESC, likes DESC" if status == "scored" else "likes DESC"
    if status == "drafted":
        order = "score DESC, likes DESC"
    sql = f"SELECT * FROM posts WHERE status = ? ORDER BY {order}"
    params: list = [status]
    if limit:
        sql += " LIMIT ?"
        params.append(limit)
    return db.execute(sql, params).fetchall()


def set_score(db, post_id: str, score: int, reason: str, red_flags: list[str], keep: bool) -> None:
    db.execute(
        "UPDATE posts SET score=?, score_reason=?, red_flags=?, status=? WHERE id=?",
        (score, reason, json.dumps(red_flags), "scored" if keep else "filtered", post_id),
    )
    db.commit()


def set_draft(db, post_id: str, text: str, lines: list[dict], now: datetime) -> None:
    db.execute(
        "UPDATE posts SET draft=?, draft_lines=?, drafted_at=?, status='drafted', note=NULL WHERE id=?",
        (text, json.dumps(lines), iso(now), post_id),
    )
    db.commit()


def set_status(db, post_id: str, status: str, note: str | None = None, now: datetime | None = None) -> None:
    sent_at = iso(now or utcnow()) if status == "sent" else None
    db.execute(
        "UPDATE posts SET status=?, note=COALESCE(?, note), sent_at=COALESCE(?, sent_at) WHERE id=?",
        (status, note, sent_at, post_id),
    )
    db.commit()


def drafted_today(db, now: datetime) -> int:
    prefix = iso(now)[:10]
    row = db.execute("SELECT COUNT(*) FROM posts WHERE drafted_at LIKE ?", (prefix + "%",)).fetchone()
    return int(row[0])


def author_blocked(db, handle: str, post_id: str, days: int, now: datetime) -> bool:
    """True if this author already has a pending draft or a DM marked sent within `days`."""
    handle = handle.lower()
    pending = db.execute(
        "SELECT 1 FROM posts WHERE handle=? AND id<>? AND status='drafted' LIMIT 1", (handle, post_id)
    ).fetchone()
    if pending:
        return True
    cutoff = iso(now - timedelta(days=days))
    sent = db.execute(
        "SELECT 1 FROM posts WHERE handle=? AND id<>? AND status='sent' AND sent_at>=? LIMIT 1",
        (handle, post_id, cutoff),
    ).fetchone()
    return sent is not None


def stats(db) -> dict[str, int]:
    rows = db.execute("SELECT status, COUNT(*) AS n FROM posts GROUP BY status").fetchall()
    return {row["status"]: row["n"] for row in rows}
