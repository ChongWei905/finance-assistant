from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def try_decrypt_archive(archive_path: Path, password: str, extract_dir: Path) -> bool:
    """Placeholder for encrypted archive extraction."""
    logger.info(
        "decryptor skeleton called for %s",
        archive_path.name,
        extra={"job_id": "na"},
    )
    _ = password
    _ = extract_dir
    return False
