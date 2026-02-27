from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations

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
    section: str | None
    channel: str | None
    original_amount_abs: float | None
    original_currency: str | None
    merchant_core: str


def reconcile_source_refunds(
    conn: sqlite3.Connection,
    max_days: int = 180,
    min_score: float = 0.55,
    unique_min_score: float = 0.35,
    refund_keywords: tuple[str, ...] = DEFAULT_REFUND_KEYWORDS,
) -> RefundOffsetStats:
    overall = RefundOffsetStats()
    for table in SOURCE_TABLES:
        if table == "source_transactions_cmb_cc":
            table_stats = _reconcile_cmb_cc_table(
                conn=conn,
                table_name=table,
                max_days=max_days,
                min_score=min_score,
                unique_min_score=unique_min_score,
                refund_keywords=refund_keywords,
            )
        else:
            table_stats = _reconcile_table_general(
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


def _reconcile_table_general(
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
        best = _pick_best_payment_general(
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


def _pick_best_payment_general(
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
        basis = f"general_abs_amount+text_similarity={sim:.2f}"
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


def _reconcile_cmb_cc_table(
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
    payments = [r for r in rows if r.amount < 0 and _is_cmb_cc_payment(r)]
    refunds = [r for r in rows if r.amount > 0 and _is_cmb_cc_refund(r)]
    unmatched_payment_ids = {r.id for r in payments}
    refund_by_id = {r.id: r for r in refunds}
    unmatched_refund_ids = set(refund_by_id.keys())

    matched_pairs: list[tuple[_TxnRow, _TxnRow, float, str]] = []

    # Pass 1: strict exact-amount matching.
    for refund in sorted(refunds, key=lambda x: (x.occurred_at or "", x.id)):
        if refund.id not in unmatched_refund_ids:
            continue
        best = _pick_best_payment_cmb_cc_exact(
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
        unmatched_refund_ids.discard(refund.id)
        matched_pairs.append((refund, payment, confidence, basis))

    # Pass 2: foreign-currency original amount signature match (FX spread tolerant on RMB amount).
    for refund_id in sorted(unmatched_refund_ids):
        refund = refund_by_id[refund_id]
        best = _pick_by_original_amount_signature(
            refund=refund,
            payments=payments,
            unmatched_payment_ids=unmatched_payment_ids,
            max_days=max_days,
        )
        if best is None:
            continue
        payment, confidence, basis = best
        unmatched_payment_ids.discard(payment.id)
        unmatched_refund_ids.discard(refund.id)
        matched_pairs.append((refund, payment, confidence, basis))

    # Pass 3: many refunds sum to one payment.
    group_matches = _pick_group_refunds_for_payment(
        refunds=[refund_by_id[x] for x in unmatched_refund_ids],
        payments=payments,
        unmatched_payment_ids=unmatched_payment_ids,
        max_days=max_days,
    )
    for payment, refund_group, confidence, basis in group_matches:
        if payment.id not in unmatched_payment_ids:
            continue
        if any(r.id not in unmatched_refund_ids for r in refund_group):
            continue
        unmatched_payment_ids.discard(payment.id)
        for refund in refund_group:
            unmatched_refund_ids.discard(refund.id)
            matched_pairs.append((refund, payment, confidence, basis))

    # Pass 4: partial refund matching (e.g. 30 paid, 14 refunded).
    for refund_id in sorted(unmatched_refund_ids):
        refund = refund_by_id[refund_id]
        best = _pick_partial_refund_payment(
            refund=refund,
            payments=payments,
            unmatched_payment_ids=unmatched_payment_ids,
            max_days=max_days,
        )
        if best is None:
            continue
        payment, confidence, basis = best
        unmatched_payment_ids.discard(payment.id)
        unmatched_refund_ids.discard(refund.id)
        matched_pairs.append((refund, payment, confidence, basis))

    if not matched_pairs:
        return RefundOffsetStats(pair_count=0, deleted_rows=0, unmatched_refunds=len(unmatched_refund_ids))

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
        unmatched_refunds=len(unmatched_refund_ids),
    )


def _pick_best_payment_cmb_cc_exact(
    refund: _TxnRow,
    payments: list[_TxnRow],
    unmatched_payment_ids: set[str],
    max_days: int,
    min_score: float,
    unique_min_score: float,
    refund_keywords: tuple[str, ...],
) -> tuple[_TxnRow, float, str] | None:
    candidates: list[tuple[float, str, _TxnRow, float, int | None, bool]] = []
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

        same_channel = bool(refund.channel and payment.channel and refund.channel == payment.channel)
        sim = _text_similarity(refund.norm_text, payment.norm_text, refund_keywords=refund_keywords)
        score = 0.0
        if same_channel:
            score += 0.48
        score += min(0.42, sim * 0.55)
        if days_delta is not None:
            if days_delta <= 3:
                score += 0.30
            elif days_delta <= 15:
                score += 0.22
            elif days_delta <= 45:
                score += 0.12
            elif days_delta <= 90:
                score += 0.06
        if refund.section == "退款" and payment.section == "消费":
            score += 0.08
        basis = f"cmbcc_abs_amount+channel={int(same_channel)}+text_similarity={sim:.2f}"
        candidates.append((score, basis, payment, sim, days_delta, same_channel))

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[0], reverse=True)
    best_score, best_basis, best_payment, best_sim, best_days, best_same_channel = candidates[0]

    same_amount_count = len(candidates)
    if same_amount_count == 1:
        best_score += 0.08
        best_basis += "+unique_amount_candidate"

    # For distant refunds, require stronger merchant similarity to avoid wrong pair.
    if best_days is not None and best_days > 45 and best_sim < 0.50:
        return None

    if best_same_channel and best_days is not None and best_days <= 15 and best_score >= unique_min_score:
        return best_payment, round(min(1.0, best_score), 3), best_basis + "+same_channel_short_window"

    if best_score >= min_score:
        return best_payment, round(min(1.0, best_score), 3), best_basis
    return None


def _pick_by_original_amount_signature(
    refund: _TxnRow,
    payments: list[_TxnRow],
    unmatched_payment_ids: set[str],
    max_days: int,
) -> tuple[_TxnRow, float, str] | None:
    if refund.original_amount_abs is None or not refund.original_currency:
        return None
    candidates: list[tuple[float, _TxnRow, str]] = []
    for payment in payments:
        if payment.id not in unmatched_payment_ids:
            continue
        if payment.original_amount_abs is None or payment.original_currency != refund.original_currency:
            continue
        if abs(payment.original_amount_abs - refund.original_amount_abs) > 0.01:
            continue
        days_delta = _days_between(payment.occurred_dt, refund.occurred_dt)
        if days_delta is not None:
            if days_delta < 0 or days_delta > max_days:
                continue
        same_channel = bool(refund.channel and payment.channel and refund.channel == payment.channel)
        score = 0.74 if same_channel else 0.66
        if days_delta is not None and days_delta <= 7:
            score += 0.08
        candidates.append((score, payment, f"cmbcc_original_amount_signature={refund.original_amount_abs:.2f}{refund.original_currency}"))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    score, payment, basis = candidates[0]
    return payment, round(min(score, 1.0), 3), basis


def _pick_group_refunds_for_payment(
    refunds: list[_TxnRow],
    payments: list[_TxnRow],
    unmatched_payment_ids: set[str],
    max_days: int,
) -> list[tuple[_TxnRow, list[_TxnRow], float, str]]:
    by_channel: dict[str, list[_TxnRow]] = {}
    for r in refunds:
        if not r.channel:
            continue
        by_channel.setdefault(r.channel, []).append(r)
    matches: list[tuple[_TxnRow, list[_TxnRow], float, str]] = []
    for payment in payments:
        if payment.id not in unmatched_payment_ids:
            continue
        if not payment.channel:
            continue
        pool = by_channel.get(payment.channel, [])
        if len(pool) < 2:
            continue
        pool = sorted(pool, key=lambda x: (x.occurred_at or "", x.id))
        target = abs(payment.amount)
        best_group: tuple[list[_TxnRow], float] | None = None
        # Try groups up to size 3 to keep matching deterministic and safe.
        for size in (2, 3):
            for combo in combinations(pool, size):
                if not all(_within_date_window(payment, r, max_days=max_days) for r in combo):
                    continue
                total = sum(abs(r.amount) for r in combo)
                diff = abs(total - target)
                if diff > 0.05:
                    continue
                # Prefer closer sum and shorter average lag.
                avg_days = sum((_days_between(payment.occurred_dt, r.occurred_dt) or max_days) for r in combo) / len(combo)
                score = 1.0 - min(0.9, diff / max(target, 1.0))
                score += 0.12 if avg_days <= 7 else 0.06 if avg_days <= 21 else 0.0
                if best_group is None or score > best_group[1]:
                    best_group = (list(combo), score)
            if best_group is not None:
                break
        if best_group is not None:
            grp, score = best_group
            matches.append(
                (
                    payment,
                    grp,
                    round(min(score, 1.0), 3),
                    f"cmbcc_group_sum_refunds={len(grp)}",
                )
            )
    # Process strongest groups first.
    matches.sort(key=lambda x: x[2], reverse=True)
    return matches


def _pick_partial_refund_payment(
    refund: _TxnRow,
    payments: list[_TxnRow],
    unmatched_payment_ids: set[str],
    max_days: int,
) -> tuple[_TxnRow, float, str] | None:
    if refund.channel is None:
        return None
    candidates: list[tuple[float, _TxnRow, str]] = []
    for payment in payments:
        if payment.id not in unmatched_payment_ids:
            continue
        if payment.channel != refund.channel:
            continue
        if not _within_date_window(payment, refund, max_days=max_days):
            continue
        payment_abs = abs(payment.amount)
        refund_abs = abs(refund.amount)
        if payment_abs <= refund_abs + 0.01:
            continue
        ratio = refund_abs / max(payment_abs, 1.0)
        if ratio < 0.25 or ratio > 0.95:
            continue
        sim = _text_similarity(refund.norm_text, payment.norm_text, refund_keywords=DEFAULT_REFUND_KEYWORDS)
        if sim < 0.62 and refund.merchant_core != payment.merchant_core:
            continue
        days_delta = _days_between(payment.occurred_dt, refund.occurred_dt)
        score = 0.58 + min(0.22, sim * 0.25)
        if days_delta is not None and days_delta <= 15:
            score += 0.12
        candidates.append((score, payment, f"cmbcc_partial_refund_ratio={ratio:.2f}+text_similarity={sim:.2f}"))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    best_score, best_payment, basis = candidates[0]
    if len(candidates) == 1:
        best_score += 0.08
        basis += "+unique_partial_candidate"
    if best_score < 0.65:
        return None
    return best_payment, round(min(best_score, 1.0), 3), basis


def _build_txn_row(row: dict, refund_keywords: tuple[str, ...]) -> _TxnRow:
    amount = float(row["amount"])
    merchant = row.get("merchant")
    item_desc = row.get("item_desc")
    raw_payload = row.get("raw_payload")
    raw_obj = _parse_raw_payload(raw_payload)
    raw_text = _extract_raw_text(raw_obj)
    text = _normalize_text(f"{merchant or ''} {item_desc or ''} {raw_text}")
    section = _extract_first_value(raw_obj, ("section", "交易分类", "交易类型", "type"))
    original_amount_abs, original_currency = _extract_original_amount_signature(raw_obj)
    merchant_core = _normalize_merchant_core(merchant or item_desc or "")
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
            f"{merchant or ''} {item_desc or ''} {raw_text}",
            refund_keywords=refund_keywords,
        ),
        section=section,
        channel=_extract_channel(merchant, item_desc),
        original_amount_abs=original_amount_abs,
        original_currency=original_currency,
        merchant_core=merchant_core,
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


def _parse_raw_payload(raw_payload: str | None) -> object | None:
    if not raw_payload:
        return None
    try:
        return json.loads(raw_payload)
    except Exception:  # noqa: BLE001
        return None


def _extract_raw_text(obj: object | None) -> str:
    if obj is None:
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


def _extract_first_value(obj: object | None, keys: tuple[str, ...]) -> str | None:
    if obj is None:
        return None
    key_set = set(keys)
    queue: list[object] = [obj]
    while queue:
        current = queue.pop(0)
        if isinstance(current, dict):
            for k, v in current.items():
                if k in key_set and v is not None:
                    text = str(v).strip()
                    if text:
                        return text
                queue.append(v)
        elif isinstance(current, list):
            queue.extend(current)
    return None


def _extract_channel(merchant: str | None, item_desc: str | None) -> str | None:
    text = (merchant or item_desc or "").strip()
    if not text:
        return None
    known = (
        "支付宝",
        "微信支付",
        "财付通",
        "京东支付",
        "滴滴支付",
        "银联快捷支付",
        "快捷支付",
        "一网通支付",
    )
    for token in known:
        if text.startswith(token):
            return token
    if "-" in text:
        prefix = text.split("-", 1)[0].strip()
        if prefix:
            return prefix
    return None


def _is_cmb_cc_refund(row: _TxnRow) -> bool:
    if row.section is not None:
        return row.section == "退款"
    return row.refund_hint


def _is_cmb_cc_payment(row: _TxnRow) -> bool:
    if row.section is not None:
        return row.section == "消费"
    return row.amount < 0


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


def _extract_original_amount_signature(obj: object | None) -> tuple[float | None, str | None]:
    if obj is None:
        return None, None
    amount_text = _extract_first_value(
        obj,
        (
            "original_amount",
            "originalAmount",
            "orig_amount",
            "origAmount",
            "原始金额",
            "交易原币金额",
        ),
    )
    if amount_text is None:
        return None, None

    raw = str(amount_text).strip().replace("，", ",")
    if not raw:
        return None, None

    amount_match = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", raw)
    if amount_match is None:
        return None, None
    try:
        amount = abs(float(amount_match.group(0).replace(",", "")))
    except ValueError:
        return None, None

    currency: str | None = None
    bracket_curr = re.search(r"\(([A-Za-z]{2,4})\)", raw)
    if bracket_curr is not None:
        currency = bracket_curr.group(1).upper()
    else:
        # Fallback for values like "85.22 USD".
        plain_curr = re.search(r"\b([A-Za-z]{2,4})\b", raw)
        if plain_curr is not None:
            currency = plain_curr.group(1).upper()
    return amount, currency


def _normalize_merchant_core(text: str) -> str:
    normalized = _normalize_text(text)
    if not normalized:
        return ""
    ignore_tokens = {
        "支付宝",
        "微信支付",
        "财付通",
        "京东支付",
        "云闪付",
        "银联快捷支付",
        "快捷支付",
        "一网通支付",
        "滴滴支付",
        "京东商城业务",
        "京东商城平台商户",
        "平台商户",
    }
    kept = [token for token in normalized.split(" ") if token and token not in ignore_tokens]
    if kept:
        return " ".join(kept)
    return normalized


def _within_date_window(payment: _TxnRow, refund: _TxnRow, max_days: int) -> bool:
    days_delta = _days_between(payment.occurred_dt, refund.occurred_dt)
    if days_delta is None:
        return True
    return 0 <= days_delta <= max_days
