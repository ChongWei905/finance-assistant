from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime

SOURCE_TABLES = [
    "source_transactions_alipay",
    "source_transactions_wechat",
    "source_transactions_cmb",
    "source_transactions_cmb_cc",
]

DEFAULT_REFUND_KEYWORDS = (
    "退款",
    "退回",
    "冲正",
    "撤销",
    "退货",
    "返还",
    "退费",
)

TEXT_PREFIX_TOKENS = (
    "支付宝-",
    "微信支付-",
    "财付通-",
    "快捷支付",
    "银联快捷支付",
    "滴滴支付-",
    "一网通支付",
    "京东支付-",
    "银联代收",
    "银联代扣",
)


@dataclass
class RefundOffsetStats:
    pair_count: int = 0
    deleted_rows: int = 0
    unmatched_refunds: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "pair_count": self.pair_count,
            "deleted_rows": self.deleted_rows,
            "unmatched_refunds": self.unmatched_refunds,
        }


@dataclass
class _TxnRow:
    id: str
    occurred_at: str | None
    amount: float
    merchant: str | None
    item_desc: str | None
    raw_payload: str | None
    occurred_dt: datetime | None
    norm_text: str
    refund_hint: bool


def reconcile_source_refunds(
    conn: sqlite3.Connection,
    max_days: int = 180,
    min_score: float = 0.55,
    unique_min_score: float = 0.35,
    refund_keywords: tuple[str, ...] = DEFAULT_REFUND_KEYWORDS,
) -> RefundOffsetStats:
    overall = RefundOffsetStats()
    for table in SOURCE_TABLES:
        table_stats = _reconcile_table(
            conn=conn,
            table_name=table,
            max_days=max_days,
            min_score=min_score,
            unique_min_score=unique_min_score,
            refund_keywords=refund_keywords,
        )
        overall.pair_count += table_stats.pair_count
        overall.deleted_rows += table_stats.deleted_rows
        overall.unmatched_refunds += table_stats.unmatched_refunds
    conn.commit()
    return overall


def _reconcile_table(
    conn: sqlite3.Connection,
    table_name: str,
    max_days: int,
    min_score: float,
    unique_min_score: float,
    refund_keywords: tuple[str, ...],
) -> RefundOffsetStats:
    raw_rows = conn.execute(
        f"""
        SELECT id, occurred_at, amount, merchant, item_desc, raw_payload
        FROM {table_name}
        ORDER BY occurred_at ASC, created_at ASC
        """
    ).fetchall()
    rows = [_build_txn_row(dict(r), refund_keywords=refund_keywords) for r in raw_rows if r["amount"] is not None]
    payments = [r for r in rows if r.amount < 0]
    refunds = [r for r in rows if r.amount > 0 and r.refund_hint]
    unmatched_payment_ids = {r.id for r in payments}

    matched_pairs: list[tuple[_TxnRow, _TxnRow, float, str]] = []
    for refund in sorted(refunds, key=lambda x: (x.occurred_at or "", x.id)):
        best = _pick_best_payment(
            refund=refund,
            payments=payments,
            unmatched_payment_ids=unmatched_payment_ids,
            max_days=max_days,
            min_score=min_score,
            unique_min_score=unique_min_score,
            refund_keywords=refund_keywords,
        )
        if best is None:
            continue
        payment, confidence, basis = best
        unmatched_payment_ids.discard(payment.id)
        matched_pairs.append((refund, payment, confidence, basis))

    if not matched_pairs:
        return RefundOffsetStats(pair_count=0, deleted_rows=0, unmatched_refunds=len(refunds))

    delete_ids: set[str] = set()
    for refund, payment, confidence, basis in matched_pairs:
        delete_ids.add(refund.id)
        delete_ids.add(payment.id)
        conn.execute(
            """
            INSERT INTO source_refund_offsets (
              id, source_table, refund_transaction_id, payment_transaction_id,
              abs_amount, refund_occurred_at, payment_occurred_at, confidence, match_basis
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                table_name,
                refund.id,
                payment.id,
                abs(refund.amount),
                refund.occurred_at,
                payment.occurred_at,
                confidence,
                basis,
            ),
        )

    placeholders = ",".join("?" for _ in delete_ids)
    conn.execute(f"DELETE FROM {table_name} WHERE id IN ({placeholders})", tuple(delete_ids))
    return RefundOffsetStats(
        pair_count=len(matched_pairs),
        deleted_rows=len(delete_ids),
        unmatched_refunds=max(0, len(refunds) - len(matched_pairs)),
    )


def _pick_best_payment(
    refund: _TxnRow,
    payments: list[_TxnRow],
    unmatched_payment_ids: set[str],
    max_days: int,
    min_score: float,
    unique_min_score: float,
    refund_keywords: tuple[str, ...],
) -> tuple[_TxnRow, float, str] | None:
    candidates: list[tuple[float, str, _TxnRow]] = []
    for payment in payments:
        if payment.id not in unmatched_payment_ids:
            continue
        if abs(abs(payment.amount) - abs(refund.amount)) > 0.01:
            continue

        days_delta = _days_between(payment.occurred_dt, refund.occurred_dt)
        if days_delta is not None:
            if days_delta < 0:
                continue
            if days_delta > max_days:
                continue

        sim = _text_similarity(refund.norm_text, payment.norm_text, refund_keywords=refund_keywords)
        score = sim
        if refund.refund_hint:
            score += 0.1
        if days_delta is not None:
            if days_delta <= 3:
                score += 0.12
            elif days_delta <= 15:
                score += 0.08
            elif days_delta <= 60:
                score += 0.04
        basis = f"abs_amount+text_similarity={sim:.2f}"
        candidates.append((score, basis, payment))

    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    best_score, best_basis, best_payment = candidates[0]
    if best_score >= min_score:
        return best_payment, round(min(1.0, best_score), 3), best_basis

    if len(candidates) == 1:
        only_score, only_basis, only_payment = candidates[0]
        if only_score >= unique_min_score:
            return only_payment, round(min(1.0, only_score), 3), only_basis + "+unique_amount_match"

    return None


def _build_txn_row(row: dict, refund_keywords: tuple[str, ...]) -> _TxnRow:
    amount = float(row["amount"])
    merchant = row.get("merchant")
    item_desc = row.get("item_desc")
    raw_payload = row.get("raw_payload")
    text = _normalize_text(f"{merchant or ''} {item_desc or ''} {_extract_raw_text(raw_payload)}")
    return _TxnRow(
        id=str(row["id"]),
        occurred_at=str(row["occurred_at"]) if row.get("occurred_at") else None,
        amount=amount,
        merchant=merchant,
        item_desc=item_desc,
        raw_payload=raw_payload,
        occurred_dt=_parse_occurred_at(row.get("occurred_at")),
        norm_text=text,
        refund_hint=_has_refund_hint(
            f"{merchant or ''} {item_desc or ''} {_extract_raw_text(raw_payload)}",
            refund_keywords=refund_keywords,
        ),
    )


def _parse_occurred_at(value: object) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 10:
        text = f"{text}T00:00:00"
    try:
        return datetime.fromisoformat(text.replace("/", "-"))
    except ValueError:
        return None


def _days_between(payment: datetime | None, refund: datetime | None) -> int | None:
    if payment is None or refund is None:
        return None
    return int((refund - payment).total_seconds() // 86400)


def _extract_raw_text(raw_payload: str | None) -> str:
    if not raw_payload:
        return ""
    try:
        obj = json.loads(raw_payload)
    except Exception:  # noqa: BLE001
        return ""
    parts: list[str] = []
    _collect_refund_related_text(obj=obj, parts=parts)
    return " ".join(parts)


def _collect_refund_related_text(obj: object, parts: list[str]) -> None:
    keys = {"交易分类", "交易类型", "当前状态", "交易状态", "section", "备注", "商品说明"}
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in keys and value is not None:
                parts.append(str(value))
            _collect_refund_related_text(value, parts)
        return
    if isinstance(obj, list):
        for item in obj:
            _collect_refund_related_text(item, parts)


def _has_refund_hint(text: str, refund_keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in refund_keywords)


def _normalize_text(text: str) -> str:
    out = text
    for token in TEXT_PREFIX_TOKENS:
        out = out.replace(token, " ")
    out = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", " ", out)
    return " ".join(out.lower().split())


def _text_similarity(a: str, b: str, refund_keywords: tuple[str, ...]) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.85
    a_core = a.replace(" ", "")
    b_core = b.replace(" ", "")
    for kw in refund_keywords:
        a_core = a_core.replace(kw, "")
        b_core = b_core.replace(kw, "")
    if a_core and b_core and (a_core in b_core or b_core in a_core):
        return 0.85
    lcs_len = _longest_common_substring_len(a_core, b_core)
    if lcs_len >= 3:
        return max(0.65, min(0.9, lcs_len / max(len(a_core), len(b_core))))
    a_chars = {ch for ch in a_core if ch.strip()}
    b_chars = {ch for ch in b_core if ch.strip()}
    if a_chars and b_chars:
        overlap = len(a_chars & b_chars)
        char_score = overlap / max(len(a_chars), len(b_chars))
        if char_score >= 0.6:
            return char_score
    a_tokens = {t for t in a.split(" ") if len(t) >= 2}
    b_tokens = {t for t in b.split(" ") if len(t) >= 2}
    if not a_tokens or not b_tokens:
        return 0.0
    overlap = len(a_tokens & b_tokens)
    union = len(a_tokens | b_tokens)
    if union == 0:
        return 0.0
    return overlap / union


def _longest_common_substring_len(a: str, b: str) -> int:
    if not a or not b:
        return 0
    dp = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        prev = 0
        for j in range(1, len(b) + 1):
            current = dp[j]
            if a[i - 1] == b[j - 1]:
                dp[j] = prev + 1
                if dp[j] > best:
                    best = dp[j]
            else:
                dp[j] = 0
            prev = current
    return best
