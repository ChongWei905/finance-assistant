from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.db.repositories import fetch_decrypted_attachments, insert_transaction
from app.db.repositories import TransactionRow
from app.pipeline.normalizer import normalize_record
from app.pipeline.parsers.alipay_parser import parse_alipay_statement
from app.pipeline.parsers.cmb_parser import parse_cmb_statement
from app.pipeline.parsers.meituan_parser import parse_meituan_statement
from app.pipeline.parsers.wechat_parser import parse_wechat_statement


@dataclass
class ParseStats:
    scanned_attachments: int = 0
    parsed_records: int = 0
    inserted_records: int = 0
    skipped_duplicates: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "scanned_attachments": self.scanned_attachments,
            "parsed_records": self.parsed_records,
            "inserted_records": self.inserted_records,
            "skipped_duplicates": self.skipped_duplicates,
        }


def parse_decrypted_attachments(conn, extract_root: Path, limit: int | None = None) -> ParseStats:
    stats = ParseStats()
    rows = fetch_decrypted_attachments(conn, limit=limit)
    for row in rows:
        stats.scanned_attachments += 1
        attachment_id = row["id"]
        platform = row["platform"]
        attachment_dir = extract_root / attachment_id
        if not attachment_dir.exists():
            continue

        files = [p for p in attachment_dir.rglob("*") if p.is_file()]
        for file_path in files:
            parsed = _parse_by_platform(platform=platform, file_path=file_path)
            stats.parsed_records += len(parsed)
            for payload in parsed:
                normalized = normalize_record(platform=platform or "unknown", payload=payload)
                inserted = insert_transaction(
                    conn,
                    TransactionRow(
                        id=str(uuid.uuid4()),
                        platform=normalized["platform"],
                        external_id=normalized.get("external_id"),
                        occurred_at=normalized.get("occurred_at"),
                        amount=normalized.get("amount"),
                        merchant=normalized.get("merchant"),
                        item_desc=normalized.get("item_desc"),
                        category=normalized.get("category"),
                        category_confidence=None,
                        source_attachment_id=attachment_id,
                        raw_payload=json.dumps(normalized.get("raw_payload", {}), ensure_ascii=False),
                    ),
                )
                if inserted:
                    stats.inserted_records += 1
                else:
                    stats.skipped_duplicates += 1

    conn.commit()
    return stats


def _parse_by_platform(platform: str | None, file_path: Path) -> list[dict]:
    if platform == "alipay":
        return parse_alipay_statement(file_path)
    if platform == "wechat":
        return parse_wechat_statement(file_path)
    if platform == "cmb":
        return parse_cmb_statement(file_path)
    if platform == "meituan":
        return parse_meituan_statement(file_path)
    return []

