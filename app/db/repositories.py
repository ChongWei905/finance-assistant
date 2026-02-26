from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass
class EmailRow:
    id: str
    message_id: str
    sender: str
    subject: str
    received_at: str
    type: str
    raw_path: str


@dataclass
class AttachmentRow:
    id: str
    email_id: str
    platform: str | None
    file_name: str
    file_path: str
    file_sha256: str
    encrypted: int
    decrypt_status: str
    batch_id: str | None
    occurred_week: str | None


@dataclass
class PasswordEntryRow:
    id: str
    email_id: str
    platform: str
    batch_id: str
    file_sha256: str | None
    password_ciphertext: str
    match_status: str
    expires_at: str


def email_exists(conn: sqlite3.Connection, message_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM emails WHERE message_id = ?", (message_id,)).fetchone()
    return row is not None


def insert_email(conn: sqlite3.Connection, row: EmailRow) -> None:
    conn.execute(
        """
        INSERT INTO emails (id, message_id, sender, subject, received_at, type, raw_path)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (row.id, row.message_id, row.sender, row.subject, row.received_at, row.type, row.raw_path),
    )


def insert_attachment(conn: sqlite3.Connection, row: AttachmentRow) -> None:
    conn.execute(
        """
        INSERT INTO attachments (
          id, email_id, platform, file_name, file_path, file_sha256, encrypted, decrypt_status, batch_id, occurred_week
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.id,
            row.email_id,
            row.platform,
            row.file_name,
            row.file_path,
            row.file_sha256,
            row.encrypted,
            row.decrypt_status,
            row.batch_id,
            row.occurred_week,
        ),
    )


def insert_password_entry(conn: sqlite3.Connection, row: PasswordEntryRow) -> None:
    conn.execute(
        """
        INSERT INTO password_entries (
          id, email_id, platform, batch_id, file_sha256, password_ciphertext, match_status, expires_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.id,
            row.email_id,
            row.platform,
            row.batch_id,
            row.file_sha256,
            row.password_ciphertext,
            row.match_status,
            row.expires_at,
        ),
    )

