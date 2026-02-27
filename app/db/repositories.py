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
    batch_id: str | None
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
class SourceTransactionRow:
    id: str
    platform: str
    external_id: str | None
    occurred_at: str | None
    amount: float | None
    merchant: str | None
    item_desc: str | None
    category: str | None
    source_attachment_id: str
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
    canonical_key: str
    primary_transaction_id: str
    primary_platform: str | None
    amount: float | None
    occurred_at: str | None
    occurred_date: str | None
    merchant: str | None
    item_desc: str | None
    category: str | None
    source_summary: dict
    source_count: int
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
    decrypt_attempts: int | None = None
    waiting_password: int | None = None


@dataclass
class PasswordCandidate:
    id: str
    platform: str
    batch_id: str | None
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
    conn.execute(
        """
        INSERT INTO attachment_ingest_state (
          attachment_id, platform, file_sha256, decrypt_status, ingest_status, rows_created, rows_updated, updated_at
        ) VALUES (?, ?, ?, ?, 'pending', 0, 0, CURRENT_TIMESTAMP)
        ON CONFLICT(attachment_id) DO UPDATE SET
          platform = excluded.platform,
          file_sha256 = excluded.file_sha256,
          decrypt_status = excluded.decrypt_status,
          updated_at = CURRENT_TIMESTAMP
        """,
        (row.id, row.platform, row.file_sha256, row.decrypt_status),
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


def requeue_waiting_attachments(conn: sqlite3.Connection, platform: str) -> int:
    cursor = conn.execute(
        """
        UPDATE attachments
        SET decrypt_status = 'pending', waiting_password = 0
        WHERE encrypted = 1
          AND COALESCE(waiting_password, 0) = 1
          AND COALESCE(platform, '') = ?
          AND decrypt_status IN ('pending', 'failed')
        """,
        (platform,),
    )
    return int(cursor.rowcount)


def _source_table_for_platform(platform: str) -> str:
    mapping = {
        "alipay": "source_transactions_alipay",
        "wechat": "source_transactions_wechat",
        "cmb": "source_transactions_cmb",
        "cmb_cc": "source_transactions_cmb_cc",
    }
    table = mapping.get(platform)
    if table is None:
        raise ValueError(f"unsupported source transaction platform: {platform}")
    return table


def insert_source_transaction(conn: sqlite3.Connection, row: SourceTransactionRow) -> None:
    table = _source_table_for_platform(row.platform)
    conn.execute(
        f"""
        INSERT INTO {table} (
          id, source_attachment_id, external_id, occurred_at, amount, merchant, item_desc, category, raw_payload
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.id,
            row.source_attachment_id,
            row.external_id,
            row.occurred_at,
            row.amount,
            row.merchant,
            row.item_desc,
            row.category,
            row.raw_payload,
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


def fetch_canonical_transactions(
    conn: sqlite3.Connection,
    start_at: str | None = None,
    end_at: str | None = None,
) -> list[sqlite3.Row]:
    sql = """
        SELECT id, canonical_key, primary_transaction_id, primary_platform, amount, occurred_at, occurred_date,
               merchant, item_desc, category, source_summary, source_count, merge_confidence, created_at, updated_at
        FROM canonical_transactions
    """
    filters: list[str] = []
    params: list[str] = []
    if start_at:
        filters.append("occurred_at >= ?")
        params.append(start_at)
    if end_at:
        filters.append("occurred_at <= ?")
        params.append(end_at)
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    sql += " ORDER BY occurred_at ASC, created_at ASC"
    return conn.execute(sql, tuple(params)).fetchall()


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
          id, canonical_key, primary_transaction_id, primary_platform, amount, occurred_at, occurred_date,
          merchant, item_desc, category, source_summary, source_count, merge_confidence, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(canonical_key) DO UPDATE SET
          primary_transaction_id = excluded.primary_transaction_id,
          primary_platform = excluded.primary_platform,
          amount = excluded.amount,
          occurred_at = excluded.occurred_at,
          occurred_date = excluded.occurred_date,
          merchant = excluded.merchant,
          item_desc = excluded.item_desc,
          category = excluded.category,
          source_summary = excluded.source_summary,
          source_count = excluded.source_count,
          merge_confidence = excluded.merge_confidence,
          updated_at = CURRENT_TIMESTAMP
        """,
        (
            str(uuid.uuid4()),
            row.canonical_key,
            row.primary_transaction_id,
            row.primary_platform,
            row.amount,
            row.occurred_at,
            row.occurred_date,
            row.merchant,
            row.item_desc,
            row.category,
            json.dumps(row.source_summary, ensure_ascii=False),
            row.source_count,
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
        SELECT id, platform, file_path, file_name, file_sha256, batch_id, created_at, decrypt_attempts, waiting_password
        FROM attachments
        WHERE encrypted = 1
          AND decrypt_status IN ('pending', 'failed')
          AND COALESCE(waiting_password, 0) = 0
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
    attachment_created_at: str | None,
) -> list[PasswordCandidate]:
    if platform is None:
        return []

    anchor = attachment_created_at or datetime.now(tz=UTC).isoformat()
    rows = conn.execute(
        """
        SELECT id, platform, batch_id, password_ciphertext, created_at
        FROM password_entries
        WHERE match_status = 'unused' AND platform = ?
        ORDER BY ABS(julianday(created_at) - julianday(?)) ASC, created_at DESC
        LIMIT 50
        """,
        (platform, anchor),
    ).fetchall()
    return [PasswordCandidate(**dict(row)) for row in rows]


def mark_attachment_decrypt_status(conn: sqlite3.Connection, attachment_id: str, status: str) -> None:
    conn.execute(
        """
        UPDATE attachments
        SET decrypt_status = ?,
            waiting_password = CASE WHEN ? = 'success' THEN 0 ELSE waiting_password END
        WHERE id = ?
        """,
        (status, status, attachment_id),
    )
    conn.execute(
        """
        UPDATE attachment_ingest_state
        SET decrypt_status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE attachment_id = ?
        """,
        (status, attachment_id),
    )


def mark_password_matched(conn: sqlite3.Connection, password_entry_id: str) -> None:
    conn.execute(
        "UPDATE password_entries SET match_status = 'matched' WHERE id = ?",
        (password_entry_id,),
    )


def mark_attachment_waiting_password(conn: sqlite3.Connection, attachment_id: str) -> None:
    conn.execute(
        """
        UPDATE attachments
        SET waiting_password = 1,
            decrypt_status = 'pending',
            last_error_code = 'NO_PASSWORD',
            last_decrypt_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (attachment_id,),
    )
    conn.execute(
        """
        UPDATE attachment_ingest_state
        SET decrypt_status = 'pending',
            ingest_status = 'pending',
            updated_at = CURRENT_TIMESTAMP
        WHERE attachment_id = ?
        """,
        (attachment_id,),
    )


def mark_attachment_decrypt_attempt(conn: sqlite3.Connection, attachment_id: str, success: bool, error_code: str) -> None:
    decrypt_status = "success" if success else "failed"
    if success:
        conn.execute(
            """
            UPDATE attachments
            SET decrypt_status = 'success',
                waiting_password = 0,
                decrypt_attempts = COALESCE(decrypt_attempts, 0) + 1,
                last_decrypt_at = CURRENT_TIMESTAMP,
                last_error_code = NULL
            WHERE id = ?
            """,
            (attachment_id,),
        )
    else:
        wait_for_password = 1 if error_code in {"BAD_PASSWORD", "NO_PASSWORD"} else 0
        force_manual = 1 if error_code in {"FILE_NOT_FOUND", "UNSUPPORTED_ARCHIVE"} else 0
        decrypt_status = "manual_required" if force_manual else "failed"
        conn.execute(
            """
            UPDATE attachments
            SET decrypt_status = CASE
                WHEN ? = 1 THEN 'manual_required'
                WHEN COALESCE(decrypt_attempts, 0) + 1 >= 3 THEN 'manual_required'
                ELSE 'failed'
            END,
                waiting_password = ?,
                decrypt_attempts = COALESCE(decrypt_attempts, 0) + 1,
                last_decrypt_at = CURRENT_TIMESTAMP,
                last_error_code = ?
            WHERE id = ?
            """,
            (force_manual, wait_for_password, error_code, attachment_id),
        )
    conn.execute(
        """
        UPDATE attachment_ingest_state
        SET decrypt_status = ?,
            ingest_status = CASE WHEN ? = 'success' THEN 'pending' ELSE ingest_status END,
            updated_at = CURRENT_TIMESTAMP
        WHERE attachment_id = ?
        """,
        (decrypt_status, decrypt_status, attachment_id),
    )


def fetch_decrypted_attachments(conn: sqlite3.Connection, limit: int | None = None) -> list[sqlite3.Row]:
    sql = """
      SELECT id, platform, file_path, file_name, created_at, encrypted, decrypt_status
      FROM attachments
      WHERE (decrypt_status = 'success' OR encrypted = 0)
        AND COALESCE(parse_status, 'pending') = 'pending'
      ORDER BY created_at ASC
    """
    params: tuple = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    return conn.execute(sql, params).fetchall()


def mark_attachment_parsed(conn: sqlite3.Connection, attachment_id: str, success: bool, error_code: str | None = None) -> None:
    conn.execute(
        """
        UPDATE attachments
        SET parse_status = ?,
            parsed_at = CURRENT_TIMESTAMP,
            last_error_code = CASE
                WHEN ? = 1 THEN NULL
                WHEN ? IS NULL THEN last_error_code
                ELSE ?
            END
        WHERE id = ?
        """,
        ("success" if success else "failed", 1 if success else 0, error_code, error_code, attachment_id),
    )
    conn.execute(
        """
        UPDATE attachment_ingest_state
        SET ingest_status = ?,
            error_code = ?,
            error_message = CASE WHEN ? IS NULL THEN error_message ELSE ? END,
            updated_at = CURRENT_TIMESTAMP
        WHERE attachment_id = ?
        """,
        ("pending" if success else "failed", error_code, error_code, error_code, attachment_id),
    )


def mark_parsed_attachments_ingested(conn: sqlite3.Connection) -> int:
    rows = conn.execute(
        """
        SELECT
          a.id AS attachment_id,
          a.platform AS platform,
          a.file_sha256 AS file_sha256,
          a.decrypt_status AS decrypt_status,
          COALESCE(src.txn_count, 0) AS txn_count
        FROM attachments a
        LEFT JOIN (
          SELECT source_attachment_id AS attachment_id, COUNT(1) AS txn_count
          FROM (
            SELECT source_attachment_id FROM source_transactions_alipay
            UNION ALL
            SELECT source_attachment_id FROM source_transactions_wechat
            UNION ALL
            SELECT source_attachment_id FROM source_transactions_cmb
            UNION ALL
            SELECT source_attachment_id FROM source_transactions_cmb_cc
          ) all_source_rows
          GROUP BY source_attachment_id
        ) src ON src.attachment_id = a.id
        WHERE a.parse_status = 'success'
        GROUP BY a.id, a.platform, a.file_sha256, a.decrypt_status, src.txn_count
        """
    ).fetchall()
    for row in rows:
        conn.execute(
            """
            INSERT INTO attachment_ingest_state (
              attachment_id, platform, file_sha256, decrypt_status, ingest_status,
              rows_created, rows_updated, error_code, error_message, ingested_at, updated_at
            ) VALUES (?, ?, ?, ?, 'success', ?, 0, NULL, NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            ON CONFLICT(attachment_id) DO UPDATE SET
              platform = excluded.platform,
              file_sha256 = excluded.file_sha256,
              decrypt_status = excluded.decrypt_status,
              ingest_status = 'success',
              rows_created = excluded.rows_created,
              rows_updated = excluded.rows_updated,
              error_code = NULL,
              error_message = NULL,
              ingested_at = CURRENT_TIMESTAMP,
              updated_at = CURRENT_TIMESTAMP
            """,
            (
                row["attachment_id"],
                row["platform"],
                row["file_sha256"],
                row["decrypt_status"],
                int(row["txn_count"]),
            ),
        )
    return len(rows)


def get_sync_state(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row is not None and row["value"] is not None else None


def set_sync_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO sync_state(key, value, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(key) DO UPDATE SET
            value = excluded.value,
            updated_at = CURRENT_TIMESTAMP
        """,
        (key, value),
    )


def get_sync_state_int(conn: sqlite3.Connection, key: str) -> int | None:
    value = get_sync_state(conn, key)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None
