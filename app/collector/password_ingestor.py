from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

SUBJECT_PATTERN = re.compile(r"^PWD\|(alipay|wechat)\|(.+)$", re.IGNORECASE)


@dataclass
class PasswordPayload:
    platform: str
    batch_id: str
    password: str
    file_sha256: str | None = None


def parse_password_subject(subject: str) -> tuple[str, str] | None:
    match = SUBJECT_PATTERN.match(subject.strip())
    if not match:
        return None
    return match.group(1).lower(), match.group(2).strip()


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
        file_sha256=fields.get("file_sha256"),
    )
