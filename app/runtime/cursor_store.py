from __future__ import annotations

from datetime import UTC, datetime

from app.db.repositories import get_sync_state_int, set_sync_state

IMAP_LAST_UID_KEY = "imap_last_uid"
MAIL_WORKER_HEARTBEAT_KEY = "mail_worker_heartbeat"
MAIL_WORKER_STATUS_KEY = "mail_worker_status"


def get_imap_last_uid(conn) -> int | None:
    return get_sync_state_int(conn, IMAP_LAST_UID_KEY)


def set_imap_last_uid(conn, uid: int) -> None:
    set_sync_state(conn, IMAP_LAST_UID_KEY, str(uid))


def touch_mail_worker_heartbeat(conn) -> str:
    now = datetime.now(tz=UTC).isoformat()
    set_sync_state(conn, MAIL_WORKER_HEARTBEAT_KEY, now)
    return now


def set_mail_worker_status(conn, status: str) -> None:
    set_sync_state(conn, MAIL_WORKER_STATUS_KEY, status)
