from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _env_int(key: str, default: int) -> int:
    value = os.getenv(key)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_optional_int(key: str, default: int | None) -> int | None:
    value = os.getenv(key)
    if value is None:
        return default
    if value.strip() == "":
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    if parsed <= 0:
        return None
    return parsed


def _env_float(key: str, default: float) -> float:
    value = os.getenv(key)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _env_csv(key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    value = os.getenv(key)
    if value is None:
        return default
    parts = tuple(x.strip() for x in value.split(",") if x.strip())
    return parts if parts else default


@dataclass(frozen=True)
class Settings:
    app_tz: str = os.getenv("APP_TZ", "Asia/Shanghai")
    db_path: Path = Path(os.getenv("DB_PATH", "./data/app.db"))
    attachment_dir: Path = Path(os.getenv("ATTACHMENT_DIR", "./data/inbox_attachments"))
    extract_dir: Path = Path(os.getenv("EXTRACT_DIR", "./data/extracted"))
    report_dir: Path = Path(os.getenv("REPORT_DIR", "./data/reports"))
    log_dir: Path = Path(os.getenv("LOG_DIR", "./data/logs"))

    imap_host: str = os.getenv("IMAP_HOST", "")
    imap_port: int = _env_int("IMAP_PORT", 993)
    imap_user: str = os.getenv("IMAP_USER", "")
    imap_pass: str = os.getenv("IMAP_PASS", "")
    imap_folder: str = os.getenv("IMAP_FOLDER", "INBOX")

    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = _env_int("SMTP_PORT", 465)
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_pass: str = os.getenv("SMTP_PASS", "")
    report_to: str = os.getenv("REPORT_TO", "")

    llm_provider: str = os.getenv("LLM_PROVIDER", "openai")
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_model: str = os.getenv("LLM_MODEL", "gpt-4.1-mini")

    crypto_master_key: str = os.getenv("CRYPTO_MASTER_KEY", "")
    password_retention_days: int = _env_int("PASSWORD_RETENTION_DAYS", 30)
    attachment_retention_days: int = _env_int("ATTACHMENT_RETENTION_DAYS", 90)
    mail_poll_interval_seconds: int = _env_int("MAIL_POLL_INTERVAL_SECONDS", 30)
    mail_max_messages_per_poll: int | None = _env_optional_int("MAIL_MAX_MESSAGES_PER_POLL", 200)
    refund_offset_max_days: int = _env_int("REFUND_OFFSET_MAX_DAYS", 180)
    refund_offset_min_score: float = _env_float("REFUND_OFFSET_MIN_SCORE", 0.55)
    refund_offset_unique_min_score: float = _env_float("REFUND_OFFSET_UNIQUE_MIN_SCORE", 0.35)
    refund_offset_keywords: tuple[str, ...] = _env_csv(
        "REFUND_OFFSET_KEYWORDS",
        ("退款", "退回", "冲正", "撤销", "退货", "返还", "退费"),
    )


settings = Settings()
