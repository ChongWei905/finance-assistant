from __future__ import annotations

import hashlib
import re
from pathlib import Path

from pypdf import PdfReader


LINE_PATTERN = re.compile(
    r"^\s*(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(.+?)\s+(-?[\d,]+\.\d{2})\s+(\d{4})\s+(-?[\d,]+\.\d{2}(?:\([A-Z]{2}\))?)\s*$"
)
STATEMENT_DATE_CN_PATTERN = re.compile(r"账单日\s*(\d{4})年(\d{2})月\d{2}日")
STATEMENT_DATE_EN_PATTERN = re.compile(r"CMB Credit Card Statement \((\d{4})\.(\d{2})\)")


def parse_cmb_credit_statement(file_path: Path) -> list[dict]:
    if file_path.suffix.lower() != ".pdf":
        return []

    reader = PdfReader(str(file_path))
    pages_text = [page.extract_text() or "" for page in reader.pages]
    return _parse_pages(pages_text=pages_text, file_name=file_path.name)


def _parse_pages(pages_text: list[str], file_name: str) -> list[dict]:
    statement_year, statement_month = _extract_statement_year_month("\n".join(pages_text), file_name)

    records: list[dict] = []
    global_seq = 0
    current_section: str | None = None
    for page_idx, text in enumerate(pages_text, start=1):
        for line in text.splitlines():
            line_compact = " ".join(line.split())
            if not line_compact:
                continue

            if line_compact in {"还款", "退款", "消费"}:
                current_section = line_compact
                continue

            match = LINE_PATTERN.match(line_compact)
            if not match:
                continue

            trans_mmdd = match.group(1)
            post_mmdd = match.group(2)
            description = match.group(3).strip()
            rmb_amount = match.group(4)
            card_last4 = match.group(5)
            original_amount = match.group(6)

            amount = _parse_amount(rmb_amount)
            if amount is None:
                continue
            amount = _apply_section_sign(amount=amount, section=current_section)

            global_seq += 1
            trans_date = _to_date(trans_mmdd, statement_year, statement_month)
            post_date = _to_date(post_mmdd, statement_year, statement_month)
            occurred_at = post_date or trans_date

            external_id = _build_external_id(
                file_name=file_name,
                seq=global_seq,
                trans_date=trans_date,
                post_date=post_date,
                description=description,
                rmb_amount=rmb_amount,
                card_last4=card_last4,
                original_amount=original_amount,
            )

            records.append(
                {
                    "external_id": external_id,
                    "occurred_at": occurred_at,
                    "amount": amount,
                    "merchant": description,
                    "item_desc": description,
                    "category": None,
                    "raw_payload": {
                        "trans_date": trans_date,
                        "post_date": post_date,
                        "card_last4": card_last4,
                        "original_amount": original_amount,
                        "source": "cmb_credit_pdf",
                        "page": page_idx,
                        "seq": global_seq,
                        "section": current_section,
                    },
                }
            )

    return records


def _extract_statement_year_month(text: str, file_name: str) -> tuple[int, int]:
    cn = STATEMENT_DATE_CN_PATTERN.search(text)
    if cn:
        return int(cn.group(1)), int(cn.group(2))

    en = STATEMENT_DATE_EN_PATTERN.search(text)
    if en:
        return int(en.group(1)), int(en.group(2))

    name_match = re.search(r"(\d{4})年(\d{2})月", file_name)
    if name_match:
        return int(name_match.group(1)), int(name_match.group(2))

    return 1970, 1


def _to_date(mmdd: str, statement_year: int, statement_month: int) -> str | None:
    try:
        month = int(mmdd.split("/")[0])
        day = int(mmdd.split("/")[1])
    except Exception:  # noqa: BLE001
        return None

    year = statement_year
    if month > statement_month:
        year -= 1
    return f"{year:04d}-{month:02d}-{day:02d}"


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


def _apply_section_sign(amount: float, section: str | None) -> float:
    if section == "消费":
        return -abs(amount)
    if section in {"退款", "还款"}:
        return abs(amount)
    return amount


def _build_external_id(
    file_name: str,
    seq: int,
    trans_date: str | None,
    post_date: str | None,
    description: str,
    rmb_amount: str,
    card_last4: str,
    original_amount: str,
) -> str:
    payload = "|".join(
        [
            file_name,
            str(seq),
            trans_date or "",
            post_date or "",
            description,
            rmb_amount,
            card_last4,
            original_amount,
        ]
    )
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()
    return f"cmbcc_{digest}"
