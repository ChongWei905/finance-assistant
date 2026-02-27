from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from pypdf import PdfReader


def parse_cmb_statement(file_path: Path) -> list[dict]:
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        return _parse_pdf(file_path)
    if suffix not in {".csv", ".txt"}:
        return []

    rows = _iter_csv_or_tsv_rows(file_path)
    records: list[dict] = []
    for row in rows:
        amount = _parse_amount(
            _pick_value(
                row,
                ["交易金额", "金额", "发生额", "借方发生额", "贷方发生额", "本次金额"],
            )
        )
        occurred_at = _pick_value(row, ["交易日期", "记账日期", "交易时间", "入账时间"])
        merchant = _pick_value(row, ["交易对手", "摘要", "交易渠道", "对方户名", "用途"])
        external_id = _pick_value(row, ["交易流水号", "流水号", "凭证号", "交易序号"])
        item_desc = _pick_value(row, ["摘要", "用途", "备注", "附言"])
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


def _parse_pdf(file_path: Path) -> list[dict]:
    reader = PdfReader(str(file_path))
    records: list[dict] = []
    for page in reader.pages:
        text = page.extract_text() or ""
        records.extend(_parse_pdf_text(text))
    return records


def _parse_pdf_text(text: str) -> list[dict]:
    pattern = re.compile(
        r"^(\d{4}-\d{2}-\d{2})\s+([A-Z]{3})\s+([-\d,]+\.\d{2})\s+([-\d,]+\.\d{2})\s+(.+)$"
    )
    records: list[dict] = []
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue
        match = pattern.match(line)
        if not match:
            continue

        occurred_at = match.group(1)
        amount = _parse_amount(match.group(3))
        if amount is None:
            continue

        details = match.group(5).strip()
        if details in {"记账日期 货币 交易金额 联机余额 交易摘要 对手信息", "Date Currency Transaction"}:
            continue
        if details in {"Amount Balance Transaction Type Counter Party"}:
            continue

        records.append(
            {
                "external_id": None,
                "occurred_at": occurred_at,
                "amount": amount,
                "merchant": details,
                "item_desc": details,
                "category": None,
            }
        )
    return records


def _iter_csv_or_tsv_rows(file_path: Path) -> list[dict[str, str]]:
    text = _read_text(file_path)
    if not text.strip():
        return []
    lines = text.splitlines()
    header_idx = 0
    for i, line in enumerate(lines):
        if any(key in line for key in ["交易日期", "交易时间", "交易金额", "发生额", "摘要"]):
            header_idx = i
            break
    candidate = "\n".join(lines[header_idx:])
    delimiter = "\t" if "\t" in lines[header_idx] else ","
    reader = csv.DictReader(io.StringIO(candidate), delimiter=delimiter)
    return [
        {(k or "").strip(): (v or "").strip() for k, v in row.items()}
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
