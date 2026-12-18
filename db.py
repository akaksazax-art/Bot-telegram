from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    size INTEGER NOT NULL,
    file_hash TEXT,
    file_id TEXT,
    path TEXT NOT NULL,
    source TEXT DEFAULT 'upload',
    parent_zip TEXT,
    created_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_user    ON files(user_id);
CREATE INDEX IF NOT EXISTS idx_hash    ON files(file_hash);
CREATE INDEX IF NOT EXISTS idx_created ON files(created_at);

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    quota INTEGER,
    used INTEGER DEFAULT 0,
    banned INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rate_limit (
    user_id INTEGER,
    ts REAL,
    PRIMARY KEY (user_id, ts)
);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.conn: Optional[aiosqlite.Connection] = None

    async def init(self):
        self.conn = await aiosqlite.connect(self.path)
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.execute("PRAGMA synchronous=NORMAL")
        await self.conn.executescript(SCHEMA)
        await self.conn.commit()

    async def close(self):
        if self.conn:
            await self.conn.close()

    # ---------- Users ----------
    async def ensure_user(self, user_id: int, default_quota: int) -> dict:
        user = await self.get_user(user_id)
        if not user:
            await self.conn.execute(
                "INSERT INTO users (user_id, quota, used, banned, created_at) "
                "VALUES (?, ?, 0, 0, ?)",
                (user_id, default_quota, datetime.utcnow().isoformat()),
            )
            await self.conn.commit()
            user = await self.get_user(user_id)
        return user

    async def get_user(self, user_id: int) -> Optional[dict]:
        async with self.conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
            if row:
                cols = [d[0] for d in cur.description]
                return dict(zip(cols, row))
        return None

    async def set_quota(self, user_id: int, quota: int):
        await self.ensure_user(user_id, quota)
        await self.conn.execute(
            "UPDATE users SET quota = ? WHERE user_id = ?", (quota, user_id)
        )
        await self.conn.commit()

    async def ban_user(self, user_id: int, banned: bool):
        await self.ensure_user(user_id, 0)
        await self.conn.execute(
            "UPDATE users SET banned = ? WHERE user_id = ?",
            (1 if banned else 0, user_id),
        )
        await self.conn.commit()

    async def check_quota(self, user_id: int, add: int, default_quota: int):
        user = await self.ensure_user(user_id, default_quota)
        quota = user["quota"] or default_quota
        return (user["used"] + add <= quota, user["used"], quota)

    # ---------- Files ----------
    async def add_file(self, fid, user_id, filename, size,
                       file_hash, file_id, path,
                       source="upload", parent_zip=None):
        await self.conn.execute(
            """INSERT OR REPLACE INTO files
               (id, user_id, filename, size, file_hash, file_id, path,
                source, parent_zip, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (fid, user_id, filename, size, file_hash, file_id, path,
             source, parent_zip, datetime.utcnow().isoformat()),
        )
        await self.conn.execute(
            "UPDATE users SET used = used + ? WHERE user_id = ?",
            (size, user_id),
        )
        await self.conn.commit()

    async def get_file(self, fid: str) -> Optional[dict]:
        async with self.conn.execute(
            "SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (fid,)
        ) as cur:
            row = await cur.fetchone()
            if row:
                cols = [d[0] for d in cur.description]
                return dict(zip(cols, row))
        return None

    async def delete_file(self, fid: str) -> Optional[dict]:
        info = await self.get_file(fid)
        if not info:
            return None
        await self.conn.execute(
            "UPDATE files SET deleted_at = ? WHERE id = ?",
            (datetime.utcnow().isoformat(), fid),
        )
        await self.conn.execute(
            "UPDATE users SET used = MAX(0, used - ?) WHERE user_id = ?",
            (info["size"], info["user_id"]),
        )
        await self.conn.commit()
        return info

    async def get_user_files(self, user_id: int, limit=50, offset=0):
        async with self.conn.execute(
            "SELECT * FROM files WHERE user_id = ? AND deleted_at IS NULL "
            "ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (user_id, limit, offset),
        ) as cur:
            rows = await cur.fetchall()
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in rows]

    async def search(self, user_id: int, query: str, limit=20):
        async with self.conn.execute(
            "SELECT * FROM files WHERE user_id = ? AND filename LIKE ? "
            "AND deleted_at IS NULL ORDER BY created_at DESC LIMIT ?",
            (user_id, f"%{query}%", limit),
        ) as cur:
            rows = await cur.fetchall()
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in rows]

    async def find_by_hash(self, file_hash: str, user_id: int):
        async with self.conn.execute(
            "SELECT * FROM files WHERE file_hash = ? AND user_id = ? "
            "AND deleted_at IS NULL LIMIT 1",
            (file_hash, user_id),
        ) as cur:
            row = await cur.fetchone()
            if row:
                cols = [d[0] for d in cur.description]
                return dict(zip(cols, row))
        return None

    # ---------- Rate limit ----------
    async def rate_check(self, user_id: int, limit: int, window: int = 60) -> bool:
        now = datetime.utcnow().timestamp()
        await self.conn.execute(
            "DELETE FROM rate_limit WHERE ts < ?", (now - window,)
        )
        async with self.conn.execute(
            "SELECT COUNT(*) FROM rate_limit WHERE user_id = ? AND ts > ?",
            (user_id, now - window),
        ) as cur:
            count = (await cur.fetchone())[0]
        if count >= limit:
            return False
        await self.conn.execute(
            "INSERT INTO rate_limit (user_id, ts) VALUES (?, ?)",
            (user_id, now),
        )
        await self.conn.commit()
        return True

    # ---------- Stats ----------
    async def get_stats(self) -> dict:
        async with self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(size),0) FROM files WHERE deleted_at IS NULL"
        ) as cur:
            count, total = await cur.fetchone()
        async with self.conn.execute("SELECT COUNT(*) FROM users") as cur:
            users = (await cur.fetchone())[0]
        return {"files": count, "bytes": total, "users": users}

    async def cleanup_old(self, days: int) -> tuple[int, int]:
        cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat()
        async with self.conn.execute(
            "SELECT id, path, size, user_id FROM files "
            "WHERE deleted_at IS NULL AND created_at < ?",
            (cutoff,),
        ) as cur:
            old = await cur.fetchall()

        count, total = 0, 0
        for fid, path, size, user_id in old:
            try:
                Path(path).unlink(missing_ok=True)
            except Exception:
                pass
            await self.conn.execute(
                "UPDATE files SET deleted_at = ? WHERE id = ?",
                (datetime.utcnow().isoformat(), fid),
            )
            await self.conn.execute(
                "UPDATE users SET used = MAX(0, used - ?) WHERE user_id = ?",
                (size, user_id),
            )
            count += 1
            total += size
        await self.conn.commit()
        return count, total
