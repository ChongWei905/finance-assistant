from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

SUBJECT_PATTERN = re.compile(r"^PWD\|([^|]+)(?:\|(.+))?$", re.IGNORECASE)

PLATFORM_ALIASES = {
    "alipay": "alipay",
    "支付宝": "alipay",
    "wechat": "wechat",
    "微信": "wechat",
    "微信支付": "wechat",
    "cmb": "cmb",
    "招商": "cmb",
    "招商银行": "cmb",
    "cmbcc": "cmb_cc",
    "cmb_cc": "cmb_cc",
    "招商信用卡": "cmb_cc",
    "招商银行信用卡": "cmb_cc",
}


@dataclass
class PasswordPayload:
    platform: str
    batch_id: str | None
    password: str


def parse_password_subject(subject: str) -> tuple[str, str | None] | None:
    match = SUBJECT_PATTERN.match(subject.strip())
    if not match:
        return None
    raw_platform = match.group(1).strip()
    platform = normalize_platform(raw_platform)
    if platform is None:
        return None
    raw_batch = match.group(2).strip() if match.group(2) else ""
    return platform, (raw_batch or None)


def normalize_platform(platform_text: str) -> str | None:
    normalized = platform_text.strip().lower()
    if normalized in PLATFORM_ALIASES:
        return PLATFORM_ALIASES[normalized]
    # retry by removing spaces and punctuation for loose matching
    normalized = re.sub(r"[\s_\\-/]+", "", normalized)
    return PLATFORM_ALIASES.get(normalized)


def parse_password_body(body: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in body.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip().lower()] = value.strip()
    return result


def ingest_password_email(subject: str, body: str) -> PasswordPayload | None:
    parsed = parse_password_subject(subject)
    if parsed is None:
        return None

    platform, batch_id = parsed
    fields = parse_password_body(body)
    password = fields.get("password")
    if not password:
        logger.warning("password email missing password field", extra={"job_id": "na"})
        return None

    return PasswordPayload(
        platform=platform,
        batch_id=batch_id,
        password=password,
    )
