"""Tiny SQLite store: platform tokens, scheduled posts, post history, media."""
import json
import sqlite3
import threading
import time
from typing import Any

from . import config

_lock = threading.Lock()


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


_db = _conn()


def init() -> None:
    with _lock:
        _db.executescript(
            """
            CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE IF NOT EXISTS scheduled (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT NOT NULL,
                payload TEXT NOT NULL,
                run_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                result TEXT,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS posts (
                platform TEXT NOT NULL,
                post_id TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                caption TEXT,
                kind TEXT,
                likes INTEGER DEFAULT 0,
                comments INTEGER DEFAULT 0,
                shares INTEGER DEFAULT 0,
                views INTEGER DEFAULT 0,
                updated_at INTEGER,
                PRIMARY KEY (platform, post_id)
            );
            CREATE TABLE IF NOT EXISTS media (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                mime TEXT,
                size INTEGER,
                created_at INTEGER NOT NULL
            );
            """
        )
        _db.commit()


# ---------- key/value (tokens & account info) ----------
def kv_set(key: str, value: Any) -> None:
    with _lock:
        _db.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", (key, json.dumps(value)))
        _db.commit()


def kv_get(key: str, default: Any = None) -> Any:
    with _lock:
        row = _db.execute("SELECT v FROM kv WHERE k = ?", (key,)).fetchone()
    return json.loads(row["v"]) if row else default


def kv_del(key: str) -> None:
    with _lock:
        _db.execute("DELETE FROM kv WHERE k = ?", (key,))
        _db.commit()


# ---------- scheduled posts ----------
def schedule_add(platform: str, payload: dict, run_at: int) -> int:
    with _lock:
        cur = _db.execute(
            "INSERT INTO scheduled (platform, payload, run_at, created_at) VALUES (?, ?, ?, ?)",
            (platform, json.dumps(payload), run_at, int(time.time())),
        )
        _db.commit()
        return cur.lastrowid


def schedule_due(now: int) -> list[dict]:
    with _lock:
        rows = _db.execute(
            "SELECT * FROM scheduled WHERE status = 'pending' AND run_at <= ? ORDER BY run_at", (now,)
        ).fetchall()
        ids = [r["id"] for r in rows]
        for i in ids:  # claim them so they are not published twice
            _db.execute("UPDATE scheduled SET status = 'running' WHERE id = ?", (i,))
        _db.commit()
    return [_sched_row(r) for r in rows]


def schedule_finish(sid: int, status: str, result: Any) -> None:
    with _lock:
        _db.execute(
            "UPDATE scheduled SET status = ?, result = ? WHERE id = ?", (status, json.dumps(result), sid)
        )
        _db.commit()


def schedule_list(include_done: bool = False, limit: int = 100) -> list[dict]:
    q = "SELECT * FROM scheduled"
    if not include_done:
        q += " WHERE status IN ('pending', 'running')"
    q += " ORDER BY run_at DESC LIMIT ?"
    with _lock:
        rows = _db.execute(q, (limit,)).fetchall()
    return [_sched_row(r) for r in rows]


def schedule_cancel(sid: int) -> bool:
    with _lock:
        cur = _db.execute("UPDATE scheduled SET status = 'cancelled' WHERE id = ? AND status = 'pending'", (sid,))
        _db.commit()
        return cur.rowcount > 0


def _sched_row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["payload"] = json.loads(d["payload"])
    if d.get("result"):
        d["result"] = json.loads(d["result"])
    return d


# ---------- post history (for analytics) ----------
def upsert_posts(platform: str, posts: list[dict]) -> int:
    now = int(time.time())
    with _lock:
        for p in posts:
            _db.execute(
                """INSERT OR REPLACE INTO posts
                   (platform, post_id, created_at, caption, kind, likes, comments, shares, views, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    platform, str(p["post_id"]), int(p["created_at"]), p.get("caption") or "",
                    p.get("kind") or "", int(p.get("likes") or 0), int(p.get("comments") or 0),
                    int(p.get("shares") or 0), int(p.get("views") or 0), now,
                ),
            )
        _db.commit()
    return len(posts)


def get_posts(platform: str | None = None) -> list[dict]:
    with _lock:
        if platform:
            rows = _db.execute("SELECT * FROM posts WHERE platform = ? ORDER BY created_at DESC", (platform,)).fetchall()
        else:
            rows = _db.execute("SELECT * FROM posts ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


# ---------- media ----------
def media_add(mid: str, filename: str, mime: str, size: int) -> None:
    with _lock:
        _db.execute(
            "INSERT OR REPLACE INTO media (id, filename, mime, size, created_at) VALUES (?, ?, ?, ?, ?)",
            (mid, filename, mime, size, int(time.time())),
        )
        _db.commit()


def media_get(mid: str) -> dict | None:
    with _lock:
        row = _db.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
    return dict(row) if row else None


def media_list(limit: int = 50) -> list[dict]:
    with _lock:
        rows = _db.execute("SELECT * FROM media ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
