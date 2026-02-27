from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from openpyxl import load_workbook


def parse_wechat_statement(file_path: Path) -> list[dict]:
    rows = _iter_rows(file_path)
    records: list[dict] = []
    for row in rows:
        amount = _parse_amount(_pick_value(row, ["金额(元)", "金额（元）", "金额", "交易金额"]))
        amount = _apply_income_expense_sign(amount=amount, row=row)
        occurred_at = _pick_value(row, ["交易时间", "创建时间", "记账时间"])
        external_id = _pick_value(row, ["交易单号", "微信交易单号", "商户单号"])
        merchant = _pick_value(row, ["交易对方", "商户", "交易对方(收款方)"])
        item_desc = " | ".join(
            x for x in [_pick_value(row, ["商品"]), _pick_value(row, ["备注"])] if x
        ) or _pick_value(row, ["交易类型", "支付方式"])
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
    if file_path.suffix.lower() in {".xlsx", ".xlsm"}:
        return _iter_xlsx_rows(file_path)

    text = _read_text(file_path)
    lines = text.splitlines()
    header_idx = 0
    for i, line in enumerate(lines):
        if "交易时间" in line and ("交易单号" in line or "金额" in line):
            header_idx = i
            break
    candidate = "\n".join(lines[header_idx:])
    reader = csv.DictReader(io.StringIO(candidate))
    return [
        {str(k).strip(): (v or "").strip() for k, v in row.items() if k is not None}
        for row in reader
        if row
    ]


def _iter_xlsx_rows(file_path: Path) -> list[dict[str, str]]:
    wb = load_workbook(file_path, data_only=True, read_only=True)
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            header: list[str] | None = None
            out: list[dict[str, str]] = []
            for row in ws.iter_rows(values_only=True):
                values = ["" if cell is None else str(cell).strip() for cell in row]
                if not any(values):
                    continue
                if header is None:
                    joined = ",".join(values)
                    if "交易时间" in joined and ("交易单号" in joined or "金额" in joined):
                        header = values
                    continue
                width = min(len(header), len(values))
                mapped: dict[str, str] = {}
                for i in range(width):
                    key = header[i].strip()
                    if not key:
                        continue
                    mapped[key] = values[i].strip()
                if mapped:
                    out.append(mapped)
            if out:
                return out
        return []
    finally:
        wb.close()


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
        return float(cleaned)
    except ValueError:
        return None


def _apply_income_expense_sign(amount: float | None, row: dict[str, str]) -> float | None:
    if amount is None:
        return None
    direction = (_pick_value(row, ["收/支", "收支", "资金流向", "交易方向"]) or "").strip()
    if "支出" in direction:
        return -abs(amount)
    if "收入" in direction:
        return abs(amount)
    return amount


def _normalize_datetime(raw: str | None) -> str | None:
    if not raw:
        return None
    return raw.replace("/", "-").strip()
