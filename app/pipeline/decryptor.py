from __future__ import annotations

import logging
import zipfile
from dataclasses import dataclass
from pathlib import Path

from app.db.repositories import (
    fetch_password_candidates,
    fetch_pending_attachments,
    mark_attachment_decrypt_attempt,
    mark_attachment_waiting_password,
    mark_password_matched,
)
from app.security.crypto import decrypt_secret

logger = logging.getLogger(__name__)


@dataclass
class DecryptStats:
    scanned: int = 0
    success: int = 0
    no_password: int = 0
    failed: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "scanned": self.scanned,
            "success": self.success,
            "no_password": self.no_password,
            "failed": self.failed,
        }


def decrypt_pending_attachments(conn, extract_root: Path, master_key: str, limit: int | None = None) -> DecryptStats:
    if not master_key:
        raise ValueError("CRYPTO_MASTER_KEY is required for decrypting statement archives.")

    extract_root.mkdir(parents=True, exist_ok=True)
    stats = DecryptStats()
    targets = fetch_pending_attachments(conn, limit=limit)
    for target in targets:
        stats.scanned += 1
        archive_path = Path(target.file_path)
        if not archive_path.exists():
            mark_attachment_decrypt_attempt(conn, target.id, success=False, error_code="FILE_NOT_FOUND")
            stats.failed += 1
            continue

        candidates = fetch_password_candidates(
            conn=conn,
            platform=target.platform,
            attachment_created_at=target.created_at,
        )
        if not candidates:
            mark_attachment_waiting_password(conn, target.id)
            stats.no_password += 1
            continue

        target_extract_dir = extract_root / target.id
        decrypted = False
        for candidate in candidates:
            try:
                password = decrypt_secret(candidate.password_ciphertext, master_key)
                if try_decrypt_archive(archive_path, password, target_extract_dir):
                    mark_attachment_decrypt_attempt(conn, target.id, success=True, error_code="")
                    mark_password_matched(conn, candidate.id)
                    stats.success += 1
                    decrypted = True
                    break
            except Exception:  # noqa: BLE001
                logger.exception("decrypt attempt failed for attachment_id=%s", target.id)

        if not decrypted:
            mark_attachment_decrypt_attempt(conn, target.id, success=False, error_code="BAD_PASSWORD")
            stats.failed += 1

    conn.commit()
    return stats


def try_decrypt_archive(archive_path: Path, password: str, extract_dir: Path) -> bool:
    extract_dir.mkdir(parents=True, exist_ok=True)
    pwd = password.encode("utf-8")
    try:
        with zipfile.ZipFile(archive_path) as zf:
            names = zf.namelist()
            if not names:
                return False
            for name in names:
                zf.extract(name, path=extract_dir, pwd=pwd)
        return True
    except RuntimeError:
        return False
    except zipfile.BadZipFile:
        return False
