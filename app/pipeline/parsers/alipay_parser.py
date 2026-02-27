from __future__ import annotations

import csv
import io
import re
from pathlib import Path


def parse_alipay_statement(file_path: Path) -> list[dict]:
    rows = _iter_rows(file_path)
    records: list[dict] = []
    for row in rows:
        amount = _parse_amount(_pick_value(row, ["金额（元）", "金额(元)", "金额", "交易金额"]))
        occurred_at = _pick_value(row, ["交易创建时间", "付款时间", "交易时间", "创建时间"])
        external_id = _pick_value(row, ["交易号", "支付宝交易号", "订单号", "交易订单号"])
        merchant = _pick_value(row, ["交易对方", "商家名称", "商品名称", "对方账号"])
        item_desc = _pick_value(row, ["商品名称", "备注", "交易说明"])
        if amount is None and not occurred_at and not merchant:
            continue
        records.append(
            {
                "external_id": external_id,
                "occurred_at": _normalize_datetime(occurred_at),
                "amount": amount,
                "merchant": merchant,
                "item_desc": item_desc,
                "category": None,
            }
        )
    return records


def _iter_rows(file_path: Path) -> list[dict[str, str]]:
    text = _read_text(file_path)
    lines = text.splitlines()
    header_idx = 0
    for i, line in enumerate(lines):
        has_amount = "金额" in line
        has_time = any(k in line for k in ["交易创建时间", "付款时间", "交易时间", "创建时间"])
        has_id = any(k in line for k in ["交易号", "交易订单号", "支付宝交易号", "订单号"])
        if has_amount and (has_time or has_id):
            header_idx = i
            break
    candidate = "\n".join(lines[header_idx:])
    reader = csv.DictReader(io.StringIO(candidate))
    return [
        {str(k).strip(): (v or "").strip() for k, v in row.items() if k is not None}
        for row in reader
        if row
    ]


def _read_text(file_path: Path) -> str:
    for encoding in ("utf-8-sig", "gb18030", "gbk"):
        try:
            return file_path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return file_path.read_text(encoding="utf-8", errors="ignore")


def _pick_value(row: dict[str, str], keys: list[str]) -> str | None:
    for key in keys:
        if key in row and row[key]:
            return row[key].strip()
    return None


def _parse_amount(raw: str | None) -> float | None:
    if not raw:
        return None
    cleaned = re.sub(r"[^\d.\-]", "", raw)
    if cleaned in {"", "-", "."}:
        return None
    try:
        return abs(float(cleaned))
    except ValueError:
        return None


def _normalize_datetime(raw: str | None) -> str | None:
    if not raw:
        return None
    return raw.replace("/", "-").strip()
