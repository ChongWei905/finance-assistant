import sqlite3
import unittest

from app.db.repositories import PasswordEntryRow, fetch_password_candidates, insert_password_entry
from app.db.schema import create_tables


class PasswordMatchingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_tables(self.conn)

        # Minimal linked email rows required by FK.
        self.conn.execute(
            """
            INSERT INTO emails (id, message_id, sender, subject, received_at, type, raw_path)
            VALUES ('e1', 'm1', 'a@example.com', 's', '2026-02-27T10:00:00+08:00', 'password', 'p')
            """
        )
        self.conn.execute(
            """
            INSERT INTO emails (id, message_id, sender, subject, received_at, type, raw_path)
            VALUES ('e2', 'm2', 'a@example.com', 's', '2026-02-27T10:00:00+08:00', 'password', 'p')
            """
        )
        self.conn.execute(
            """
            INSERT INTO emails (id, message_id, sender, subject, received_at, type, raw_path)
            VALUES ('e3', 'm3', 'a@example.com', 's', '2026-02-27T10:00:00+08:00', 'password', 'p')
            """
        )

        insert_password_entry(
            self.conn,
            PasswordEntryRow(
                id="p1",
                email_id="e1",
                platform="alipay",
                batch_id=None,
                file_sha256=None,
                password_ciphertext="c1",
                match_status="unused",
                expires_at="2026-03-27T10:00:00+08:00",
            ),
        )
        # Move created_at times to deterministic values.
        self.conn.execute("UPDATE password_entries SET created_at='2026-02-27 10:00:00' WHERE id='p1'")

        insert_password_entry(
            self.conn,
            PasswordEntryRow(
                id="p2",
                email_id="e2",
                platform="alipay",
                batch_id=None,
                file_sha256=None,
                password_ciphertext="c2",
                match_status="unused",
                expires_at="2026-03-27T10:00:00+08:00",
            ),
        )
        self.conn.execute("UPDATE password_entries SET created_at='2026-02-27 10:20:00' WHERE id='p2'")

        insert_password_entry(
            self.conn,
            PasswordEntryRow(
                id="p3",
                email_id="e3",
                platform="wechat",
                batch_id=None,
                file_sha256=None,
                password_ciphertext="c3",
                match_status="unused",
                expires_at="2026-03-27T10:00:00+08:00",
            ),
        )
        self.conn.execute("UPDATE password_entries SET created_at='2026-02-27 10:10:00' WHERE id='p3'")
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()

    def test_candidates_sorted_by_time_and_platform(self) -> None:
        rows = fetch_password_candidates(
            self.conn,
            platform="alipay",
            attachment_created_at="2026-02-27 10:15:00",
        )
        self.assertEqual([r.id for r in rows], ["p2", "p1"])


if __name__ == "__main__":
    unittest.main()

