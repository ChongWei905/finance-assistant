import sqlite3
import unittest
import uuid

from app.db.repositories import (
    AttachmentRow,
    EmailRow,
    TransactionRow,
    insert_attachment,
    insert_email,
    insert_transaction,
    mark_parsed_attachments_ingested,
)
from app.db.schema import create_tables


class AttachmentIngestStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_tables(self.conn)

        self.email_id = "e_ingest"
        insert_email(
            self.conn,
            EmailRow(
                id=self.email_id,
                message_id="m_ingest",
                sender="a@example.com",
                subject="账单",
                received_at="2026-02-27T12:00:00+08:00",
                type="attachment",
                raw_path="/tmp/raw.eml",
            ),
        )

    def tearDown(self) -> None:
        self.conn.close()

    def test_attachment_pending_then_ingested_success(self) -> None:
        attachment_id = str(uuid.uuid4())
        insert_attachment(
            self.conn,
            AttachmentRow(
                id=attachment_id,
                email_id=self.email_id,
                platform="alipay",
                file_name="a.zip",
                file_path="/tmp/a.zip",
                file_sha256="sha_a",
                encrypted=1,
                decrypt_status="success",
                batch_id=None,
                occurred_week=None,
            ),
        )
        self.conn.execute("UPDATE attachments SET parse_status='success' WHERE id=?", (attachment_id,))

        pending = self.conn.execute(
            "SELECT ingest_status, decrypt_status, rows_created FROM attachment_ingest_state WHERE attachment_id=?",
            (attachment_id,),
        ).fetchone()
        self.assertEqual(dict(pending), {"ingest_status": "pending", "decrypt_status": "success", "rows_created": 0})

        insert_transaction(
            self.conn,
            TransactionRow(
                id=str(uuid.uuid4()),
                platform="alipay",
                external_id="ali_100",
                occurred_at="2026-02-27T12:02:00+08:00",
                amount=32.5,
                merchant="测试商户",
                item_desc="测试商品",
                category=None,
                category_confidence=None,
                source_attachment_id=attachment_id,
                raw_payload=None,
            ),
        )
        self.conn.commit()

        synced = mark_parsed_attachments_ingested(self.conn)
        self.assertEqual(synced, 1)

        state = self.conn.execute(
            "SELECT ingest_status, rows_created, rows_updated, error_code FROM attachment_ingest_state WHERE attachment_id=?",
            (attachment_id,),
        ).fetchone()
        self.assertEqual(dict(state), {"ingest_status": "success", "rows_created": 1, "rows_updated": 0, "error_code": None})


if __name__ == "__main__":
    unittest.main()
