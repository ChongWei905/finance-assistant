from __future__ import annotations

import sqlite3

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS emails (
  id TEXT PRIMARY KEY,
  message_id TEXT UNIQUE,
  sender TEXT,
  subject TEXT,
  received_at DATETIME,
  type TEXT CHECK(type IN ('attachment', 'password', 'other')),
  raw_path TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS attachments (
  id TEXT PRIMARY KEY,
  email_id TEXT NOT NULL,
  platform TEXT,
  file_name TEXT,
  file_path TEXT,
  file_sha256 TEXT,
  encrypted INTEGER DEFAULT 0,
  decrypt_status TEXT CHECK(decrypt_status IN ('pending', 'success', 'failed', 'manual_required')) DEFAULT 'pending',
  decrypt_attempts INTEGER DEFAULT 0,
  last_decrypt_at DATETIME,
  last_error_code TEXT,
  waiting_password INTEGER DEFAULT 0,
  parse_status TEXT DEFAULT 'pending',
  parsed_at DATETIME,
  batch_id TEXT,
  occurred_week TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(email_id) REFERENCES emails(id)
);

CREATE TABLE IF NOT EXISTS password_entries (
  id TEXT PRIMARY KEY,
  email_id TEXT NOT NULL,
  platform TEXT,
  batch_id TEXT,
  file_sha256 TEXT,
  password_ciphertext TEXT NOT NULL,
  match_status TEXT CHECK(match_status IN ('unused', 'matched', 'expired')) DEFAULT 'unused',
  expires_at DATETIME,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(email_id) REFERENCES emails(id)
);

CREATE TABLE IF NOT EXISTS transactions (
  id TEXT PRIMARY KEY,
  platform TEXT NOT NULL,
  external_id TEXT,
  occurred_at DATETIME,
  amount NUMERIC,
  merchant TEXT,
  item_desc TEXT,
  category TEXT,
  category_confidence NUMERIC,
  source_attachment_id TEXT,
  raw_payload TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(source_attachment_id) REFERENCES attachments(id),
  UNIQUE(platform, external_id)
);

CREATE TABLE IF NOT EXISTS transaction_links (
  id TEXT PRIMARY KEY,
  primary_transaction_id TEXT NOT NULL,
  secondary_transaction_id TEXT NOT NULL,
  link_type TEXT CHECK(link_type IN ('duplicate', 'enrichment')) NOT NULL,
  confidence NUMERIC NOT NULL,
  match_basis TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(primary_transaction_id) REFERENCES transactions(id),
  FOREIGN KEY(secondary_transaction_id) REFERENCES transactions(id)
);

CREATE TABLE IF NOT EXISTS canonical_transactions (
  id TEXT PRIMARY KEY,
  primary_transaction_id TEXT NOT NULL,
  amount NUMERIC,
  occurred_at DATETIME,
  merchant TEXT,
  item_desc TEXT,
  category TEXT,
  source_summary TEXT,
  merge_confidence NUMERIC,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(primary_transaction_id) REFERENCES transactions(id)
);

CREATE TABLE IF NOT EXISTS sync_state (
  key TEXT PRIMARY KEY,
  value TEXT,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS job_runs (
  id TEXT PRIMARY KEY,
  job_name TEXT,
  started_at DATETIME,
  finished_at DATETIME,
  status TEXT,
  summary TEXT
);

CREATE INDEX IF NOT EXISTS idx_txn_fallback ON transactions(platform, occurred_at, amount, merchant);
CREATE INDEX IF NOT EXISTS idx_attachment_sha256 ON attachments(file_sha256);
CREATE INDEX IF NOT EXISTS idx_password_sha256 ON password_entries(file_sha256);
CREATE INDEX IF NOT EXISTS idx_txn_platform_time ON transactions(platform, occurred_at);
CREATE INDEX IF NOT EXISTS idx_link_primary ON transaction_links(primary_transaction_id);
CREATE INDEX IF NOT EXISTS idx_canonical_primary ON canonical_transactions(primary_transaction_id);
"""


def create_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    _ensure_column(conn, "attachments", "decrypt_attempts", "INTEGER DEFAULT 0")
    _ensure_column(conn, "attachments", "last_decrypt_at", "DATETIME")
    _ensure_column(conn, "attachments", "last_error_code", "TEXT")
    _ensure_column(conn, "attachments", "waiting_password", "INTEGER DEFAULT 0")
    _ensure_column(conn, "attachments", "parse_status", "TEXT DEFAULT 'pending'")
    _ensure_column(conn, "attachments", "parsed_at", "DATETIME")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_attachments_decrypt_pending ON attachments(decrypt_status, waiting_password, encrypted)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_attachments_parse_status ON attachments(parse_status)")
    conn.commit()


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    existing = {r[1] for r in rows}
    if column in existing:
        return
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
