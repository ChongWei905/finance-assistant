import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.collector.email_collector import CollectStats
from app.db.connection import get_connection
from app.db.repositories import (
    get_sync_state,
    get_sync_state_int,
    requeue_waiting_attachments,
    set_sync_state,
)
from app.db.schema import create_tables
from app.runtime.mail_worker import run_incremental_collect_once
from app.runtime.cursor_store import IMAP_LAST_UID_KEY, MAIL_WORKER_HEARTBEAT_KEY
from app.settings import Settings


class WorkerCursorTests(unittest.TestCase):
    def test_sync_state_int_roundtrip(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        create_tables(conn)

        self.assertIsNone(get_sync_state_int(conn, "k"))
        set_sync_state(conn, "k", "10")
        self.assertEqual(get_sync_state_int(conn, "k"), 10)
        set_sync_state(conn, "k", "not-an-int")
        self.assertIsNone(get_sync_state_int(conn, "k"))

        conn.close()

    def test_requeue_waiting_attachments_by_platform(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        create_tables(conn)
        conn.execute(
            """
            INSERT INTO emails (id, message_id, sender, subject, received_at, type, raw_path)
            VALUES ('e1', 'm1', 'a@example.com', 's', '2026-02-27T10:00:00+08:00', 'attachment', 'p')
            """
        )
        conn.execute(
            """
            INSERT INTO attachments (
              id, email_id, platform, file_name, file_path, file_sha256, encrypted, decrypt_status, waiting_password
            ) VALUES ('a1', 'e1', 'alipay', 'a.zip', '/tmp/a.zip', 'sha1', 1, 'failed', 1)
            """
        )
        conn.execute(
            """
            INSERT INTO attachments (
              id, email_id, platform, file_name, file_path, file_sha256, encrypted, decrypt_status, waiting_password
            ) VALUES ('a2', 'e1', 'wechat', 'w.zip', '/tmp/w.zip', 'sha2', 1, 'failed', 1)
            """
        )

        count = requeue_waiting_attachments(conn, "alipay")
        self.assertEqual(count, 1)

        a1 = conn.execute("SELECT decrypt_status, waiting_password FROM attachments WHERE id='a1'").fetchone()
        a2 = conn.execute("SELECT decrypt_status, waiting_password FROM attachments WHERE id='a2'").fetchone()
        self.assertEqual(dict(a1), {"decrypt_status": "pending", "waiting_password": 0})
        self.assertEqual(dict(a2), {"decrypt_status": "failed", "waiting_password": 1})
        conn.close()

    def test_incremental_collect_updates_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            settings = Settings(
                db_path=base / "app.db",
                attachment_dir=base / "attachments",
                extract_dir=base / "extract",
                report_dir=base / "reports",
                log_dir=base / "logs",
            )

            with patch(
                "app.runtime.mail_worker.EmailCollector.collect_incremental",
                return_value=(
                    CollectStats(
                        fetched=2,
                        emails_inserted=2,
                        skipped_existing=0,
                        attachments_inserted=1,
                        password_entries_inserted=0,
                        failed=0,
                    ),
                    123,
                ),
            ):
                _, last_uid, new_last_uid = run_incremental_collect_once(settings=settings, max_messages=50)
                self.assertIsNone(last_uid)
                self.assertEqual(new_last_uid, 123)

            conn = get_connection(settings.db_path)
            create_tables(conn)
            self.assertEqual(get_sync_state_int(conn, IMAP_LAST_UID_KEY), 123)
            self.assertIsNotNone(get_sync_state(conn, MAIL_WORKER_HEARTBEAT_KEY))
            conn.close()

            with patch(
                "app.runtime.mail_worker.EmailCollector.collect_incremental",
                return_value=(CollectStats(fetched=1), 120),
            ):
                _, last_uid2, new_last_uid2 = run_incremental_collect_once(settings=settings, max_messages=50)
                self.assertEqual(last_uid2, 123)
                self.assertEqual(new_last_uid2, 120)

            conn = get_connection(settings.db_path)
            create_tables(conn)
            self.assertEqual(get_sync_state_int(conn, IMAP_LAST_UID_KEY), 123)
            conn.close()


if __name__ == "__main__":
    unittest.main()
