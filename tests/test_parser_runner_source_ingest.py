from __future__ import annotations

import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from app.db.repositories import AttachmentRow, EmailRow, insert_attachment, insert_email
from app.db.schema import create_tables
from app.pipeline.parser_runner import parse_decrypted_attachments


class ParserRunnerSourceIngestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_tables(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    def test_cmb_ingest_filters_chaochao_bao_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            source_file = tmp_root / "cmb.csv"
            source_file.write_text(
                "\n".join(
                    [
                        "交易日期,交易金额,摘要",
                        "2026-02-01,100.00,朝朝宝转入 招银理财有限责任公司",
                        "2026-02-01,-88.00,信用卡预约还款 魏冲",
                        "2026-02-01,-89.00,掌上生活还款 魏冲",
                        "2026-02-01,-90.00,银联代收 （特约）中信银行（信用卡还",
                        "2026-02-01,-91.00,零存整取周期存入 魏冲",
                        "2026-02-01,88.00,快捷支付 测试商户",
                    ]
                ),
                encoding="utf-8",
            )

            email_id = str(uuid.uuid4())
            attachment_id = str(uuid.uuid4())
            insert_email(
                self.conn,
                EmailRow(
                    id=email_id,
                    message_id="m1",
                    sender="a@example.com",
                    subject="cmb",
                    received_at="2026-02-27T12:00:00+08:00",
                    type="attachment",
                    raw_path=str(tmp_root / "raw.eml"),
                ),
            )
            insert_attachment(
                self.conn,
                AttachmentRow(
                    id=attachment_id,
                    email_id=email_id,
                    platform="cmb",
                    file_name=source_file.name,
                    file_path=str(source_file),
                    file_sha256="sha1",
                    encrypted=0,
                    decrypt_status="success",
                    batch_id=None,
                    occurred_week=None,
                ),
            )
            self.conn.commit()

            stats = parse_decrypted_attachments(conn=self.conn, extract_root=tmp_root)

            self.assertEqual(stats.scanned_attachments, 1)
            self.assertEqual(stats.parsed_records, 6)
            self.assertEqual(stats.inserted_records, 1)
            self.assertEqual(stats.filtered_records, 5)

            stored_rows = self.conn.execute(
                """
                SELECT occurred_at, amount, merchant
                FROM source_transactions_cmb
                WHERE source_attachment_id = ?
                """,
                (attachment_id,),
            ).fetchall()
            self.assertEqual(len(stored_rows), 1)
            self.assertEqual(str(stored_rows[0]["occurred_at"]), "2026-02-01")
            self.assertAlmostEqual(float(stored_rows[0]["amount"]), 88.0)
            self.assertEqual(str(stored_rows[0]["merchant"]), "快捷支付 测试商户")


if __name__ == "__main__":
    unittest.main()
