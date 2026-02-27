import sqlite3
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path

from app.collector.email_collector import EmailCollector
from app.db.schema import create_tables
from app.settings import Settings


class _FakeCollector(EmailCollector):
    def _download_wechat_attachment(self, url: str):  # type: ignore[override]
        _ = url
        return ("微信支付账单.zip", b"PK\x03\x04fake")


class EmailCollectorWechatTests(unittest.TestCase):
    def test_wechat_link_is_saved_as_attachment(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        create_tables(conn)
        with tempfile.TemporaryDirectory() as td:
            settings = Settings(
                attachment_dir=Path(td) / "attachments",
                extract_dir=Path(td) / "extract",
                report_dir=Path(td) / "reports",
                log_dir=Path(td) / "logs",
            )
            collector = _FakeCollector(settings=settings, conn=conn)
            msg = EmailMessage()
            msg["Subject"] = "微信支付-账单流水文件"
            msg.set_content(
                "下载链接 https://tenpay.wechatpay.cn/userroll/userbilldownload/downloadfilefromemail?token=abc"
            )
            inserted = collector._handle_attachments(email_id="e1", subject=msg["Subject"], message=msg)
            self.assertEqual(inserted, 1)

            row = conn.execute("SELECT platform, decrypt_status, file_name FROM attachments").fetchone()
            self.assertIsNotNone(row)
            assert row is not None
            self.assertEqual(row["platform"], "wechat")
            self.assertEqual(row["decrypt_status"], "pending")
            self.assertTrue(str(row["file_name"]).endswith(".zip"))

        conn.close()


if __name__ == "__main__":
    unittest.main()

