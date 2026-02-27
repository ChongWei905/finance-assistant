from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime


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


@dataclass
class TransactionRow:
    id: str
    platform: str
    external_id: str | None
    occurred_at: str | None
    amount: float | None
    merchant: str | None
    item_desc: str | None
    category: str | None
    category_confidence: float | None
    source_attachment_id: str | None
    raw_payload: str | None


@dataclass
class TransactionLinkRow:
    primary_transaction_id: str
    secondary_transaction_id: str
    link_type: str
    confidence: float
    match_basis: str


@dataclass
class CanonicalTransactionRow:
    primary_transaction_id: str
    amount: float | None
    occurred_at: str | None
    merchant: str | None
    item_desc: str | None
    category: str | None
    source_summary: dict
    merge_confidence: float


@dataclass
class AttachmentDecryptTarget:
    id: str
    platform: str | None
    file_path: str
    file_name: str
    file_sha256: str | None
    batch_id: str | None
    created_at: str


@dataclass
class PasswordCandidate:
    id: str
    platform: str
    batch_id: str
    file_sha256: str | None
    password_ciphertext: str
    created_at: str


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


def insert_transaction(conn: sqlite3.Connection, row: TransactionRow) -> bool:
    if row.external_id:
        duplicate = conn.execute(
            "SELECT 1 FROM transactions WHERE platform = ? AND external_id = ?",
            (row.platform, row.external_id),
        ).fetchone()
        if duplicate:
            return False
    else:
        duplicate = conn.execute(
            """
            SELECT 1
            FROM transactions
            WHERE platform = ? AND occurred_at = ? AND amount = ? AND COALESCE(merchant, '') = COALESCE(?, '')
            LIMIT 1
            """,
            (row.platform, row.occurred_at, row.amount, row.merchant),
        ).fetchone()
        if duplicate:
            return False

    conn.execute(
        """
        INSERT INTO transactions (
          id, platform, external_id, occurred_at, amount, merchant, item_desc, category,
          category_confidence, source_attachment_id, raw_payload
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.id,
            row.platform,
            row.external_id,
            row.occurred_at,
            row.amount,
            row.merchant,
            row.item_desc,
            row.category,
            row.category_confidence,
            row.source_attachment_id,
            row.raw_payload,
        ),
    )
    return True


def fetch_transactions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT id, platform, external_id, occurred_at, amount, merchant, item_desc, category, source_attachment_id
        FROM transactions
        ORDER BY occurred_at ASC, created_at ASC
        """
    ).fetchall()


def reset_merge_outputs(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM transaction_links")
    conn.execute("DELETE FROM canonical_transactions")


def insert_transaction_link(conn: sqlite3.Connection, row: TransactionLinkRow) -> None:
    conn.execute(
        """
        INSERT INTO transaction_links (id, primary_transaction_id, secondary_transaction_id, link_type, confidence, match_basis)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            row.primary_transaction_id,
            row.secondary_transaction_id,
            row.link_type,
            row.confidence,
            row.match_basis,
        ),
    )


def insert_canonical_transaction(conn: sqlite3.Connection, row: CanonicalTransactionRow) -> None:
    conn.execute(
        """
        INSERT INTO canonical_transactions (
          id, primary_transaction_id, amount, occurred_at, merchant, item_desc, category, source_summary, merge_confidence
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            row.primary_transaction_id,
            row.amount,
            row.occurred_at,
            row.merchant,
            row.item_desc,
            row.category,
            json.dumps(row.source_summary, ensure_ascii=False),
            row.merge_confidence,
        ),
    )


def insert_job_run(conn: sqlite3.Connection, job_name: str, status: str, summary: str) -> None:
    now = datetime.now(tz=UTC).isoformat()
    conn.execute(
        """
        INSERT INTO job_runs (id, job_name, started_at, finished_at, status, summary)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (str(uuid.uuid4()), job_name, now, now, status, summary),
    )


def fetch_pending_attachments(conn: sqlite3.Connection, limit: int | None = None) -> list[AttachmentDecryptTarget]:
    sql = """
        SELECT id, platform, file_path, file_name, file_sha256, batch_id, created_at
        FROM attachments
        WHERE encrypted = 1 AND decrypt_status IN ('pending', 'failed')
        ORDER BY created_at ASC
    """
    params: tuple = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    rows = conn.execute(sql, params).fetchall()
    return [AttachmentDecryptTarget(**dict(row)) for row in rows]


def fetch_password_candidates(
    conn: sqlite3.Connection,
    platform: str | None,
    file_sha256: str | None,
    batch_id: str | None,
) -> list[PasswordCandidate]:
    if platform is None:
        return []

    candidates: list[sqlite3.Row] = []
    if file_sha256:
        rows = conn.execute(
            """
            SELECT id, platform, batch_id, file_sha256, password_ciphertext, created_at
            FROM password_entries
            WHERE match_status = 'unused' AND platform = ? AND file_sha256 = ?
            ORDER BY created_at DESC
            """,
            (platform, file_sha256),
        ).fetchall()
        candidates.extend(rows)

    if batch_id:
        rows = conn.execute(
            """
            SELECT id, platform, batch_id, file_sha256, password_ciphertext, created_at
            FROM password_entries
            WHERE match_status = 'unused' AND platform = ? AND batch_id = ?
            ORDER BY created_at DESC
            """,
            (platform, batch_id),
        ).fetchall()
        candidates.extend(rows)

    rows = conn.execute(
        """
        SELECT id, platform, batch_id, file_sha256, password_ciphertext, created_at
        FROM password_entries
        WHERE match_status = 'unused' AND platform = ?
        ORDER BY created_at DESC
        LIMIT 20
        """,
        (platform,),
    ).fetchall()
    candidates.extend(rows)

    dedup: dict[str, PasswordCandidate] = {}
    for row in candidates:
        d = dict(row)
        dedup[d["id"]] = PasswordCandidate(**d)
    return list(dedup.values())


def mark_attachment_decrypt_status(conn: sqlite3.Connection, attachment_id: str, status: str) -> None:
    conn.execute(
        "UPDATE attachments SET decrypt_status = ? WHERE id = ?",
        (status, attachment_id),
    )


def mark_password_matched(conn: sqlite3.Connection, password_entry_id: str) -> None:
    conn.execute(
        "UPDATE password_entries SET match_status = 'matched' WHERE id = ?",
        (password_entry_id,),
    )


def fetch_decrypted_attachments(conn: sqlite3.Connection, limit: int | None = None) -> list[sqlite3.Row]:
    sql = """
      SELECT id, platform, file_path, file_name, created_at
      FROM attachments
      WHERE decrypt_status = 'success'
      ORDER BY created_at ASC
    """
    params: tuple = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    return conn.execute(sql, params).fetchall()
