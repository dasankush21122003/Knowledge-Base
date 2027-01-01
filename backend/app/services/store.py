import sqlite3
from pathlib import Path
from app.core.config import settings


def connect():
    Path(settings.database_path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.database_path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def init_db():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS documents (
          id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, name TEXT NOT NULL,
          sha256 TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(tenant_id, sha256)
        );
        CREATE TABLE IF NOT EXISTS chunks (
          id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          tenant_id TEXT NOT NULL, page INTEGER, ordinal INTEGER NOT NULL, text TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS chunks_tenant ON chunks(tenant_id);
        CREATE TABLE IF NOT EXISTS conversations (
          id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, title TEXT NOT NULL, created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS messages (
          id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          role TEXT NOT NULL, content TEXT NOT NULL, sources TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(chunk_id UNINDEXED, tenant_id UNINDEXED, text);
        CREATE TABLE IF NOT EXISTS feedback (
          id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, conversation_id TEXT, rating INTEGER NOT NULL,
          comment TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS gmail_connections (
          tenant_id TEXT PRIMARY KEY, email TEXT NOT NULL, token_ciphertext TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS linkedin_connections (
          tenant_id TEXT PRIMARY KEY, member_id TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL,
          token_ciphertext TEXT NOT NULL, expires_at INTEGER NOT NULL, updated_at TEXT NOT NULL
        );
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(conversations)").fetchall()}
        if "updated_at" not in columns:
            db.execute("ALTER TABLE conversations ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
        db.execute("UPDATE conversations SET updated_at=created_at WHERE updated_at='' OR updated_at IS NULL")
