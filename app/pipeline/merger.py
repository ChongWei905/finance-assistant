from __future__ import annotations

import re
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

    cmb_rows = [r for r in rows if r.get("platform") in {"cmb", "cmb_cc"}]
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
        if row["id"] in unmatched_secondary_ids or row.get("platform") not in {"cmb", "cmb_cc", "alipay", "wechat"}:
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
    primary_time_raw = primary.get("occurred_at")
    primary_time = _parse_time(primary_time_raw)
    primary_has_time = _has_time_component(primary_time_raw)
    primary_date = _extract_date(primary_time_raw)
    if primary_amount is None or not primary_date:
        return None

    platform_hint = _infer_secondary_platform_hint(primary)

    for row in candidates:
        if row["id"] not in unmatched_ids:
            continue
        amount = _to_float(row.get("amount"))
        secondary_time_raw = row.get("occurred_at")
        when = _parse_time(row.get("occurred_at"))
        secondary_has_time = _has_time_component(secondary_time_raw)
        secondary_date = _extract_date(secondary_time_raw)
        if amount is None or when is None:
            continue

        if abs(primary_amount - amount) > 0.01:
            continue

        if platform_hint is not None and row.get("platform") != platform_hint:
            continue

        if primary_has_time and secondary_has_time and primary_time is not None:
            minutes_diff = abs((primary_time - when).total_seconds()) / 60
            if minutes_diff > window_minutes:
                continue
            rank = minutes_diff
        else:
            # CMB PDF usually only has date (no time). Use date-level matching.
            if secondary_date != primary_date:
                continue
            rank = 24 * 60.0
            merchant_bonus = _merchant_similarity_bonus(primary, row)
            if platform_hint is None:
                # If no channel hint, require either merchant similarity
                # or a unique same-day same-amount secondary candidate.
                unique_fallback = _is_unique_day_amount_candidate(
                    candidates=candidates,
                    unmatched_ids=unmatched_ids,
                    date_value=primary_date,
                    amount_value=primary_amount,
                )
                if merchant_bonus < 8.0 and not unique_fallback:
                    continue
            rank -= merchant_bonus
        if primary_has_time and secondary_has_time:
            rank -= _merchant_similarity_bonus(primary, row)
        if platform_hint is not None:
            rank -= 120.0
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
    p_raw = primary.get("occurred_at")
    s_raw = secondary.get("occurred_at")
    p_has_time = _has_time_component(p_raw)
    s_has_time = _has_time_component(s_raw)
    p_time = _parse_time(p_raw)
    s_time = _parse_time(secondary.get("occurred_at"))
    if p_time is None or s_time is None:
        return 0.75
    if not (p_has_time and s_has_time):
        if _extract_date(p_raw) == _extract_date(s_raw):
            return 0.88
        return 0.72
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


def _has_time_component(value: Any) -> bool:
    if not value:
        return False
    text = str(value)
    if "T" in text:
        right = text.split("T", 1)[1]
        return ":" in right
    if " " in text:
        right = text.split(" ", 1)[1]
        return ":" in right
    return False


def _infer_secondary_platform_hint(primary: dict[str, Any]) -> str | None:
    text = f"{primary.get('merchant', '')} {primary.get('item_desc', '')}".lower()
    if "支付宝" in text or "alipay" in text:
        return "alipay"
    if "微信" in text or "wechat" in text or "财付通" in text:
        return "wechat"
    return None


def _merchant_similarity_bonus(primary: dict[str, Any], secondary: dict[str, Any]) -> float:
    p = f"{primary.get('merchant', '')} {primary.get('item_desc', '')}".strip()
    s = f"{secondary.get('merchant', '')} {secondary.get('item_desc', '')}".strip()
    if not p or not s:
        return 0.0
    if p in s or s in p:
        return 40.0
    # crude token overlap for latin-word merchants, safe fallback for CN text.
    p_tokens = {x for x in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", p) if len(x) >= 2}
    s_tokens = {x for x in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", s) if len(x) >= 2}
    if not p_tokens or not s_tokens:
        return 0.0
    overlap = len(p_tokens & s_tokens)
    return float(min(overlap, 3) * 8)


def _is_unique_day_amount_candidate(
    candidates: list[dict[str, Any]],
    unmatched_ids: set[str],
    date_value: str,
    amount_value: float,
) -> bool:
    matched = 0
    for row in candidates:
        if row.get("id") not in unmatched_ids:
            continue
        row_amount = _to_float(row.get("amount"))
        if row_amount is None or abs(row_amount - amount_value) > 0.01:
            continue
        row_date = _extract_date(row.get("occurred_at"))
        if row_date != date_value:
            continue
        matched += 1
        if matched > 1:
            return False
    return matched == 1
