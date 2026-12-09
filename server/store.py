"""Session storage on SQLite, built to forget.

* Every visitor gets a session with a random token. Only a SHA-256 hash of the
  token is stored, so the database alone can't be used to log in as anyone.
* Conversations are encrypted with a key derived from the server secret AND the
  session token. Someone who copies the database file can't read the chats.
* Sessions expire after BTL_TTL_MINUTES of inactivity (sliding) and never live
  longer than BTL_MAX_HOURS. A background job deletes expired rows every minute.
* PRAGMA secure_delete overwrites deleted rows with zeros, and the rollback
  journal is kept in memory, so deleted chats don't linger on disk.
* Set BTL_DB_PATH=":memory:" to keep everything in RAM only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class SessionStore:
    def __init__(self, path: str = "btl.sqlite3", secret: bytes | None = None,
                 ttl_minutes: float = 60, max_hours: float = 24):
        self.path = path
        # No configured secret = a fresh one per run: restarting the server makes every old chat unreadable.
        self.secret = secret or secrets.token_bytes(32)
        self.ttl = ttl_minutes * 60
        self.max_age = max_hours * 3600
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA secure_delete = ON")
        self.db.execute("PRAGMA journal_mode = MEMORY")
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
                created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS conversations (
                session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                blob BLOB NOT NULL, source TEXT, updated REAL NOT NULL);
        """)
        self.purge()

    # ---- keys -------------------------------------------------------------
    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def _fernet(self, session_id: str, token: str) -> Fernet:
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=session_id.encode(), info=token.encode()).derive(self.secret)
        return Fernet(base64.urlsafe_b64encode(key))

    # ---- sessions ---------------------------------------------------------
    def create(self, now: float | None = None) -> dict:
        now = now or time.time()
        sid, token = secrets.token_hex(12), secrets.token_urlsafe(32)
        with self.lock:
            self.db.execute("INSERT INTO sessions VALUES (?,?,?,?,?)", (sid, self._hash(token), now, now, now + self.ttl))
        return {"session_id": sid, "token": token, "expires_at": now + self.ttl, "ttl_minutes": round(self.ttl / 60)}

    def resolve(self, token: str | None, now: float | None = None) -> str | None:
        """Session id for a token, sliding its expiry. None if missing or expired."""
        if not token:
            return None
        now = now or time.time()
        with self.lock:
            row = self.db.execute("SELECT id, created, expires FROM sessions WHERE token_hash=?", (self._hash(token),)).fetchone()
            if not row:
                return None
            sid, created, expires = row
            if expires <= now or now - created > self.max_age:
                self._delete(sid)
                return None
            self.db.execute("UPDATE sessions SET last_seen=?, expires=? WHERE id=?",
                            (now, min(now + self.ttl, created + self.max_age), sid))
            return sid

    def end(self, token: str) -> bool:
        sid = self.resolve(token)
        if not sid:
            return False
        with self.lock:
            self._delete(sid)
        return True

    def _delete(self, sid: str):
        self.db.execute("DELETE FROM conversations WHERE session_id=?", (sid,))
        self.db.execute("DELETE FROM sessions WHERE id=?", (sid,))

    def purge(self, now: float | None = None) -> int:
        now = now or time.time()
        with self.lock:
            ids = [r[0] for r in self.db.execute(
                "SELECT id FROM sessions WHERE expires<=? OR ?-created>?", (now, now, self.max_age))]
            for sid in ids:
                self._delete(sid)
        return len(ids)

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]

    # ---- conversations ----------------------------------------------------
    def save_conversation(self, token: str, messages: list[dict], source: str | None = None) -> bool:
        sid = self.resolve(token)
        if not sid:
            return False
        blob = self._fernet(sid, token).encrypt(json.dumps(messages, separators=(",", ":")).encode())
        with self.lock:
            self.db.execute("INSERT INTO conversations VALUES (?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET "
                            "blob=excluded.blob, source=excluded.source, updated=excluded.updated",
                            (sid, blob, source, time.time()))
        return True

    def load_conversation(self, token: str) -> list[dict] | None:
        sid = self.resolve(token)
        if not sid:
            return None
        row = self.db.execute("SELECT blob FROM conversations WHERE session_id=?", (sid,)).fetchone()
        if not row:
            return []
        try:
            return json.loads(self._fernet(sid, token).decrypt(row[0]))
        except InvalidToken:
            return []


def store_from_env() -> SessionStore:
    secret = os.environ.get("BTL_SECRET")
    return SessionStore(
        path=os.environ.get("BTL_DB_PATH", "btl.sqlite3"),
        secret=hashlib.sha256(secret.encode()).digest() if secret else None,
        ttl_minutes=float(os.environ.get("BTL_TTL_MINUTES", "60")),
        max_hours=float(os.environ.get("BTL_MAX_HOURS", "24")),
    )
