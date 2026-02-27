from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.db.repositories import (
    CanonicalTransactionRow,
    TransactionLinkRow,
    fetch_transactions,
    insert_canonical_transaction,
    insert_transaction_link,
    reset_merge_outputs,
)


@dataclass
class MergeStats:
    canonical_count: int = 0
    link_count: int = 0
    unmatched_secondary: int = 0
    matched_pairs: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "canonical_count": self.canonical_count,
            "link_count": self.link_count,
            "unmatched_secondary": self.unmatched_secondary,
            "matched_pairs": self.matched_pairs,
        }


def rebuild_canonical(conn: Any, window_minutes: int = 30) -> MergeStats:
    rows = [dict(r) for r in fetch_transactions(conn)]
    stats = MergeStats()
    reset_merge_outputs(conn)

    cmb_rows = [r for r in rows if r.get("platform") == "cmb"]
    secondary_rows = [r for r in rows if r.get("platform") in {"alipay", "wechat"}]
    unmatched_secondary_ids = {r["id"] for r in secondary_rows}

    for primary in cmb_rows:
        best = _pick_best_secondary(primary, secondary_rows, unmatched_secondary_ids, window_minutes)
        if best is not None:
            unmatched_secondary_ids.discard(best["id"])
            stats.matched_pairs += 1
            confidence = _confidence(primary, best, window_minutes)
            insert_transaction_link(
                conn,
                TransactionLinkRow(
                    primary_transaction_id=primary["id"],
                    secondary_transaction_id=best["id"],
                    link_type="enrichment",
                    confidence=confidence,
                    match_basis=f"amount+time_window<= {window_minutes}m",
                ),
            )
            stats.link_count += 1
            canonical = _to_canonical(primary=primary, secondary=best, confidence=confidence)
        else:
            canonical = _to_canonical(primary=primary, secondary=None, confidence=1.0)

        insert_canonical_transaction(conn, canonical)
        stats.canonical_count += 1

    for row in rows:
        if row["id"] in unmatched_secondary_ids or row.get("platform") not in {"cmb", "alipay", "wechat"}:
            insert_canonical_transaction(conn, _to_canonical(primary=row, secondary=None, confidence=0.9))
            stats.canonical_count += 1
            if row["id"] in unmatched_secondary_ids:
                stats.unmatched_secondary += 1

    conn.commit()
    return stats


def _pick_best_secondary(
    primary: dict[str, Any],
    candidates: list[dict[str, Any]],
    unmatched_ids: set[str],
    window_minutes: int,
) -> dict[str, Any] | None:
    best: tuple[float, dict[str, Any]] | None = None
    primary_amount = _to_float(primary.get("amount"))
    primary_time = _parse_time(primary.get("occurred_at"))
    if primary_amount is None or primary_time is None:
        return None

    for row in candidates:
        if row["id"] not in unmatched_ids:
            continue
        amount = _to_float(row.get("amount"))
        when = _parse_time(row.get("occurred_at"))
        if amount is None or when is None:
            continue

        if abs(primary_amount - amount) > 0.01:
            continue

        minutes_diff = abs((primary_time - when).total_seconds()) / 60
        if minutes_diff > window_minutes:
            continue

        rank = minutes_diff
        if best is None or rank < best[0]:
            best = (rank, row)

    return best[1] if best else None


def _to_canonical(primary: dict[str, Any], secondary: dict[str, Any] | None, confidence: float) -> CanonicalTransactionRow:
    merchant = _prefer_detail(primary.get("merchant"), secondary.get("merchant") if secondary else None)
    item_desc = _prefer_detail(primary.get("item_desc"), secondary.get("item_desc") if secondary else None)
    category = _prefer_detail(primary.get("category"), secondary.get("category") if secondary else None)

    sources = [
        {
            "id": primary["id"],
            "platform": primary.get("platform"),
            "source_attachment_id": primary.get("source_attachment_id"),
        }
    ]
    if secondary:
        sources.append(
            {
                "id": secondary["id"],
                "platform": secondary.get("platform"),
                "source_attachment_id": secondary.get("source_attachment_id"),
            }
        )

    occurred_at = primary.get("occurred_at")
    occurred_date = _extract_date(occurred_at)

    return CanonicalTransactionRow(
        canonical_key=f"tx:{primary['id']}",
        primary_transaction_id=primary["id"],
        primary_platform=primary.get("platform"),
        amount=_to_float(primary.get("amount")),
        occurred_at=occurred_at,
        occurred_date=occurred_date,
        merchant=merchant,
        item_desc=item_desc,
        category=category,
        source_summary={"sources": sources},
        source_count=len(sources),
        merge_confidence=confidence,
    )


def _confidence(primary: dict[str, Any], secondary: dict[str, Any], window_minutes: int) -> float:
    p_time = _parse_time(primary.get("occurred_at"))
    s_time = _parse_time(secondary.get("occurred_at"))
    if p_time is None or s_time is None:
        return 0.8
    minutes_diff = abs((p_time - s_time).total_seconds()) / 60
    time_score = max(0.0, 1 - (minutes_diff / max(window_minutes, 1)))
    return round(0.7 + 0.3 * time_score, 3)


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _prefer_detail(primary_value: Any, secondary_value: Any) -> str | None:
    primary_text = str(primary_value).strip() if primary_value is not None else ""
    secondary_text = str(secondary_value).strip() if secondary_value is not None else ""
    if not primary_text and not secondary_text:
        return None
    if len(secondary_text) > len(primary_text):
        return secondary_text
    return primary_text or secondary_text


def _extract_date(value: Any) -> str | None:
    if not value:
        return None
    text = str(value)
    if "T" in text:
        return text.split("T", 1)[0]
    if " " in text:
        return text.split(" ", 1)[0]
    return text[:10] if len(text) >= 10 else None
