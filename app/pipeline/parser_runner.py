from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.db.repositories import (
    SourceTransactionRow,
    fetch_decrypted_attachments,
    insert_source_transaction,
    mark_attachment_parsed,
)
from app.pipeline.normalizer import normalize_record
from app.pipeline.parsers.alipay_parser import parse_alipay_statement
from app.pipeline.parsers.cmb_parser import parse_cmb_statement
from app.pipeline.parsers.cmb_credit_parser import parse_cmb_credit_statement
from app.pipeline.parsers.meituan_parser import parse_meituan_statement
from app.pipeline.parsers.wechat_parser import parse_wechat_statement
from app.pipeline.refund_offset import reconcile_source_refunds
from app.settings import settings

logger = logging.getLogger(__name__)


@dataclass
class ParseStats:
    scanned_attachments: int = 0
    failed_attachments: int = 0
    parsed_records: int = 0
    inserted_records: int = 0
    skipped_duplicates: int = 0
    filtered_records: int = 0
    refund_offset_pairs: int = 0
    refund_offset_rows_deleted: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "scanned_attachments": self.scanned_attachments,
            "failed_attachments": self.failed_attachments,
            "parsed_records": self.parsed_records,
            "inserted_records": self.inserted_records,
            "skipped_duplicates": self.skipped_duplicates,
            "filtered_records": self.filtered_records,
            "refund_offset_pairs": self.refund_offset_pairs,
            "refund_offset_rows_deleted": self.refund_offset_rows_deleted,
        }


def parse_decrypted_attachments(conn, extract_root: Path, limit: int | None = None) -> ParseStats:
    stats = ParseStats()
    rows = fetch_decrypted_attachments(conn, limit=limit)
    for row in rows:
        stats.scanned_attachments += 1
        attachment_id = row["id"]
        platform = row["platform"]
        attachment_dir = extract_root / attachment_id
        files: list[Path] = []
        if attachment_dir.exists():
            files = [p for p in attachment_dir.rglob("*") if p.is_file()]
        else:
            source_file = Path(row["file_path"])
            if int(row["encrypted"]) == 0 and source_file.exists() and source_file.is_file():
                files = [source_file]
        if not files:
            mark_attachment_parsed(conn, attachment_id, success=False, error_code="NO_PARSABLE_FILES")
            stats.failed_attachments += 1
            continue

        parse_failed = False
        for file_path in files:
            try:
                parsed = _parse_by_platform(platform=platform, file_path=file_path)
            except Exception:  # noqa: BLE001
                logger.exception("parse failed for attachment_id=%s file=%s", attachment_id, file_path)
                parse_failed = True
                break
            stats.parsed_records += len(parsed)
            for payload in parsed:
                normalized = normalize_record(platform=platform or "unknown", payload=payload)
                if _should_drop_source_record(platform=platform, normalized=normalized):
                    stats.filtered_records += 1
                    continue

                insert_source_transaction(
                    conn,
                    SourceTransactionRow(
                        id=str(uuid.uuid4()),
                        platform=normalized["platform"],
                        external_id=normalized.get("external_id"),
                        occurred_at=normalized.get("occurred_at"),
                        amount=normalized.get("amount"),
                        merchant=normalized.get("merchant"),
                        item_desc=normalized.get("item_desc"),
                        category=normalized.get("category"),
                        source_attachment_id=attachment_id,
                        raw_payload=json.dumps(normalized.get("raw_payload", {}), ensure_ascii=False),
                    ),
                )
                stats.inserted_records += 1

        if parse_failed:
            mark_attachment_parsed(conn, attachment_id, success=False, error_code="PARSE_EXCEPTION")
            stats.failed_attachments += 1
        else:
            mark_attachment_parsed(conn, attachment_id, success=True)

    offset_stats = reconcile_source_refunds(
        conn=conn,
        max_days=settings.refund_offset_max_days,
        min_score=settings.refund_offset_min_score,
        unique_min_score=settings.refund_offset_unique_min_score,
        refund_keywords=settings.refund_offset_keywords,
    )
    stats.refund_offset_pairs = offset_stats.pair_count
    stats.refund_offset_rows_deleted = offset_stats.deleted_rows
    conn.commit()
    return stats


def _parse_by_platform(platform: str | None, file_path: Path) -> list[dict]:
    if platform == "alipay":
        return parse_alipay_statement(file_path)
    if platform == "wechat":
        return parse_wechat_statement(file_path)
    if platform == "cmb":
        return parse_cmb_statement(file_path)
    if platform == "cmb_cc":
        return parse_cmb_credit_statement(file_path)
    if platform == "meituan":
        return parse_meituan_statement(file_path)
    raise ValueError(f"unsupported platform for parser: {platform}")


def _should_drop_source_record(platform: str | None, normalized: dict) -> bool:
    if platform != "cmb":
        return False

    merchant = str(normalized.get("merchant") or "")
    item_desc = str(normalized.get("item_desc") or "")
    text = f"{merchant} {item_desc}"
    drop_keywords = [
        "朝朝宝",
        "零存整取",
        "信用卡还款",
        "信用卡预约还款",
        "掌上生活还款",
        "信用卡还",
    ]
    return any(keyword in text for keyword in drop_keywords)
