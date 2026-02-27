from __future__ import annotations

import hashlib
import html
import imaplib
import logging
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import unquote
from urllib.request import Request, urlopen

from app.collector.password_ingestor import ingest_password_email
from app.db.repositories import (
    AttachmentRow,
    EmailRow,
    PasswordEntryRow,
    email_exists,
    insert_attachment,
    insert_email,
    insert_password_entry,
    requeue_waiting_attachments,
)
from app.security.crypto import encrypt_secret
from app.settings import Settings

logger = logging.getLogger(__name__)


@dataclass
class CollectStats:
    fetched: int = 0
    emails_inserted: int = 0
    skipped_existing: int = 0
    attachments_inserted: int = 0
    password_entries_inserted: int = 0
    failed: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "fetched": self.fetched,
            "emails_inserted": self.emails_inserted,
            "skipped_existing": self.skipped_existing,
            "attachments_inserted": self.attachments_inserted,
            "password_entries_inserted": self.password_entries_inserted,
            "failed": self.failed,
        }


class EmailCollector:
    def __init__(self, settings: Settings, conn: sqlite3.Connection) -> None:
        self.settings = settings
        self.conn = conn
        self.raw_email_dir = self.settings.attachment_dir / "_raw_emails"

    def collect(self, search_criteria: str = "ALL", max_messages: int | None = None) -> CollectStats:
        self._validate_imap_settings()
        self.settings.attachment_dir.mkdir(parents=True, exist_ok=True)
        self.raw_email_dir.mkdir(parents=True, exist_ok=True)

        stats = CollectStats()
        with imaplib.IMAP4_SSL(self.settings.imap_host, self.settings.imap_port) as client:
            client.login(self.settings.imap_user, self.settings.imap_pass)
            self._send_imap_id_if_supported(client)
            status, _ = client.select(self.settings.imap_folder)
            if status != "OK":
                raise RuntimeError(f"Unable to select IMAP folder: {self.settings.imap_folder}")

            status, data = client.search(None, search_criteria)
            if status != "OK":
                raise RuntimeError(f"IMAP search failed with criteria: {search_criteria}")
            message_numbers = data[0].split()
            if max_messages is not None:
                message_numbers = message_numbers[-max_messages:]

            for message_num in message_numbers:
                stats.fetched += 1
                try:
                    self._collect_one(client, message_num, stats)
                except Exception:  # noqa: BLE001
                    stats.failed += 1
                    logger.exception("failed to collect email message_num=%s", message_num.decode("utf-8", "ignore"))
                    self.conn.rollback()

        return stats

    def collect_incremental(self, last_uid: int | None, max_messages: int | None = None) -> tuple[CollectStats, int | None]:
        self._validate_imap_settings()
        self.settings.attachment_dir.mkdir(parents=True, exist_ok=True)
        self.raw_email_dir.mkdir(parents=True, exist_ok=True)

        stats = CollectStats()
        new_last_uid = last_uid
        with imaplib.IMAP4_SSL(self.settings.imap_host, self.settings.imap_port) as client:
            client.login(self.settings.imap_user, self.settings.imap_pass)
            self._send_imap_id_if_supported(client)
            status, _ = client.select(self.settings.imap_folder)
            if status != "OK":
                raise RuntimeError(f"Unable to select IMAP folder: {self.settings.imap_folder}")

            start_uid = (last_uid + 1) if last_uid is not None else 1
            status, data = client.uid("search", None, f"{start_uid}:*")
            if status != "OK":
                raise RuntimeError(f"IMAP UID search failed from uid={start_uid}")
            raw_list = data[0].split() if data and data[0] else []
            uid_list = [int(x) for x in raw_list if x]
            if max_messages is not None:
                uid_list = uid_list[-max_messages:]

            for uid in uid_list:
                stats.fetched += 1
                try:
                    self._collect_one_uid(client, uid, stats)
                    if new_last_uid is None or uid > new_last_uid:
                        new_last_uid = uid
                except Exception:  # noqa: BLE001
                    stats.failed += 1
                    logger.exception("failed to collect email uid=%s", uid)
                    self.conn.rollback()

        return stats, new_last_uid

    def _collect_one(self, client: imaplib.IMAP4_SSL, message_num: bytes, stats: CollectStats) -> None:
        status, msg_data = client.fetch(message_num, "(RFC822)")
        if status != "OK" or not msg_data:
            raise RuntimeError(f"failed to fetch message {message_num!r}")
        raw_email = self._extract_raw_email(msg_data)
        if raw_email is None:
            raise RuntimeError(f"empty email payload for message {message_num!r}")
        self._collect_from_raw(raw_email=raw_email, stats=stats)

    def _collect_one_uid(self, client: imaplib.IMAP4_SSL, uid: int, stats: CollectStats) -> None:
        status, msg_data = client.uid("fetch", str(uid), "(RFC822)")
        if status != "OK" or not msg_data:
            raise RuntimeError(f"failed to fetch message uid={uid}")
        raw_email = self._extract_raw_email(msg_data)
        if raw_email is None:
            raise RuntimeError(f"empty email payload for uid={uid}")
        self._collect_from_raw(raw_email=raw_email, stats=stats)

    def _collect_from_raw(self, raw_email: bytes, stats: CollectStats) -> None:
        message = BytesParser(policy=policy.default).parsebytes(raw_email)
        message_id = (message.get("Message-ID") or "").strip()
        if not message_id:
            message_id = f"sha256:{hashlib.sha256(raw_email).hexdigest()}"

        if email_exists(self.conn, message_id):
            stats.skipped_existing += 1
            return

        email_id = str(uuid.uuid4())
        received_at = _parse_received_at(message.get("Date"))
        sender = (message.get("From") or "").strip()
        subject = (message.get("Subject") or "").strip()
        email_type = self._detect_email_type(subject, message)
        raw_path = self._write_raw_email(email_id, raw_email)

        insert_email(
            self.conn,
            EmailRow(
                id=email_id,
                message_id=message_id,
                sender=sender,
                subject=subject,
                received_at=received_at.isoformat(),
                type=email_type,
                raw_path=str(raw_path),
            ),
        )
        stats.emails_inserted += 1

        if email_type == "attachment":
            added = self._handle_attachments(email_id=email_id, subject=subject, message=message)
            stats.attachments_inserted += added
        elif email_type == "password":
            inserted = self._handle_password_email(email_id=email_id, subject=subject, message=message, received_at=received_at)
            if inserted:
                stats.password_entries_inserted += 1

        self.conn.commit()

    def _validate_imap_settings(self) -> None:
        required = {
            "IMAP_HOST": self.settings.imap_host,
            "IMAP_USER": self.settings.imap_user,
            "IMAP_PASS": self.settings.imap_pass,
        }
        missing = [key for key, value in required.items() if not value]
        if missing:
            raise ValueError(f"Missing IMAP settings: {', '.join(missing)}")

    def _send_imap_id_if_supported(self, client: imaplib.IMAP4_SSL) -> None:
        """Send IMAP ID command for providers like 163 that require it before SELECT."""
        try:
            tag_raw = client._new_tag()
            tag = tag_raw.decode("ascii") if isinstance(tag_raw, bytes) else str(tag_raw)
            command = (
                f'{tag} ID ("name" "bill-assistant" "version" "1.0" '
                '"vendor" "local" "contact" "na")\r\n'
            )
            client.send(command.encode("ascii"))
            while True:
                response = client.readline()
                if response.startswith(tag.encode("ascii") + b" "):
                    break
        except Exception:  # noqa: BLE001
            logger.debug("IMAP ID command not supported or ignored by server")

    def _extract_raw_email(self, msg_data: list[tuple[bytes, bytes] | bytes]) -> bytes | None:
        for item in msg_data:
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                return item[1]
        return None

    def _detect_email_type(self, subject: str, message: EmailMessage) -> str:
        if subject.upper().startswith("PWD|"):
            return "password"
        for _part in message.iter_attachments():
            return "attachment"
        if _extract_wechat_download_links(message):
            return "attachment"
        return "other"

    def _write_raw_email(self, email_id: str, raw_email: bytes) -> Path:
        raw_path = self.raw_email_dir / f"{email_id}.eml"
        raw_path.write_bytes(raw_email)
        return raw_path

    def _handle_attachments(self, email_id: str, subject: str, message: EmailMessage) -> int:
        count = 0
        for index, part in enumerate(message.iter_attachments(), start=1):
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            file_name = part.get_filename() or f"attachment_{index}.bin"
            self._persist_attachment(email_id=email_id, subject=subject, file_name=file_name, payload=payload)
            count += 1

        for url in _extract_wechat_download_links(message):
            downloaded = self._download_wechat_attachment(url)
            if downloaded is None:
                continue
            file_name, payload = downloaded
            self._persist_attachment(email_id=email_id, subject=subject, file_name=file_name, payload=payload)
            count += 1
        return count

    def _write_attachment(self, email_id: str, file_name: str, payload: bytes) -> Path:
        safe_name = _sanitize_filename(file_name)
        day_dir = self.settings.attachment_dir / datetime.now(tz=UTC).strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        out_path = day_dir / f"{email_id}_{safe_name}"
        out_path.write_bytes(payload)
        return out_path

    def _persist_attachment(self, email_id: str, subject: str, file_name: str, payload: bytes) -> None:
        attachment_path = self._write_attachment(email_id=email_id, file_name=file_name, payload=payload)
        file_sha256 = hashlib.sha256(payload).hexdigest()
        platform = _infer_platform(subject=subject, file_name=file_name)
        encrypted = 1 if _is_archive(file_name) else 0
        decrypt_status = "pending" if encrypted else "success"
        insert_attachment(
            self.conn,
            AttachmentRow(
                id=str(uuid.uuid4()),
                email_id=email_id,
                platform=platform,
                file_name=file_name,
                file_path=str(attachment_path),
                file_sha256=file_sha256,
                encrypted=encrypted,
                decrypt_status=decrypt_status,
                batch_id=None,
                occurred_week=None,
            ),
        )

    def _download_wechat_attachment(self, url: str) -> tuple[str, bytes] | None:
        request = Request(url, headers={"User-Agent": "bill-assistant/1.0"})
        try:
            with urlopen(request, timeout=25) as response:
                payload = response.read()
                if not payload.startswith(b"PK"):
                    return None
                content_disposition = response.headers.get("Content-Disposition", "")
                file_name = _filename_from_content_disposition(content_disposition)
                if not file_name:
                    file_name = f"wechat_statement_{datetime.now(tz=UTC).strftime('%Y%m%d_%H%M%S')}.zip"
                if not file_name.lower().endswith(".zip"):
                    file_name += ".zip"
                return file_name, payload
        except Exception:  # noqa: BLE001
            logger.exception("failed to download wechat attachment from email link")
            return None

    def _handle_password_email(
        self,
        email_id: str,
        subject: str,
        message: EmailMessage,
        received_at: datetime,
    ) -> bool:
        if not self.settings.crypto_master_key:
            raise ValueError("CRYPTO_MASTER_KEY is required to store password entries.")

        body = _extract_text_body(message)
        if not body:
            logger.warning("password email has empty body")
            return False

        payload = ingest_password_email(subject=subject, body=body)
        if payload is None:
            logger.warning("invalid password email, ignored")
            return False

        expires_at = received_at + timedelta(days=self.settings.password_retention_days)
        cipher = encrypt_secret(payload.password, self.settings.crypto_master_key)
        insert_password_entry(
            self.conn,
            PasswordEntryRow(
                id=str(uuid.uuid4()),
                email_id=email_id,
                platform=payload.platform,
                batch_id=payload.batch_id,
                file_sha256=None,
                password_ciphertext=cipher,
                match_status="unused",
                expires_at=expires_at.isoformat(),
            ),
        )
        requeued = requeue_waiting_attachments(self.conn, payload.platform)
        if requeued > 0:
            logger.info("requeued waiting attachments after password email: platform=%s count=%s", payload.platform, requeued)
        return True


def _parse_received_at(raw_date: str | None) -> datetime:
    if not raw_date:
        return datetime.now(tz=UTC)
    try:
        parsed = parsedate_to_datetime(raw_date)
    except Exception:  # noqa: BLE001
        return datetime.now(tz=UTC)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _sanitize_filename(file_name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in {".", "_", "-"} else "_" for ch in file_name)
    return cleaned[:120] or "attachment.bin"


def _is_archive(file_name: str) -> bool:
    lowered = file_name.lower()
    return lowered.endswith(".zip") or lowered.endswith(".7z")


def _infer_platform(subject: str, file_name: str) -> str | None:
    text = f"{subject} {file_name}".lower()
    if "信用卡" in text and ("招商银行" in text or "招商" in text or "cmb" in text):
        return "cmb_cc"
    if "alipay" in text or "支付宝" in text:
        return "alipay"
    if "wechat" in text or "微信" in text:
        return "wechat"
    if "cmb" in text or "招商银行" in text or "招商" in text:
        return "cmb"
    if "meituan" in text or "美团" in text:
        return "meituan"
    return None


def _extract_text_body(message: EmailMessage) -> str:
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() != "text/plain":
                continue
            if part.get_content_disposition() == "attachment":
                continue
            content = part.get_content()
            if isinstance(content, str):
                return content.strip()
        return ""
    content = message.get_content()
    return content.strip() if isinstance(content, str) else ""


def _extract_wechat_download_links(message: EmailMessage) -> list[str]:
    texts: list[str] = []
    for part in message.walk():
        if part.get_content_disposition() == "attachment":
            continue
        if part.get_content_type() not in {"text/plain", "text/html"}:
            continue
        content = part.get_content()
        if isinstance(content, str):
            texts.append(content)
    joined = html.unescape("\n".join(texts))
    urls = re.findall(r"https?://[^\s\"'<>]+", joined)
    out: list[str] = []
    seen: set[str] = set()
    for url in urls:
        clean = url.rstrip(").,;")
        if "downloadfilefromemail" not in clean:
            continue
        if clean in seen:
            continue
        seen.add(clean)
        out.append(clean)
    return out


def _filename_from_content_disposition(content_disposition: str) -> str | None:
    if not content_disposition:
        return None

    ext_match = re.search(r"filename\*\s*=\s*([^;]+)", content_disposition, flags=re.IGNORECASE)
    if ext_match:
        value = ext_match.group(1).strip().strip('"')
        if "''" in value:
            _, encoded = value.split("''", 1)
        else:
            encoded = value
        decoded = unquote(encoded)
        if decoded:
            return decoded

    basic_match = re.search(r'filename\s*=\s*"([^"]+)"', content_disposition, flags=re.IGNORECASE)
    if basic_match:
        decoded = unquote(basic_match.group(1).strip())
        if decoded:
            return decoded
    return None
