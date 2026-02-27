from __future__ import annotations

import sqlite3
import unittest
import uuid

from app.db.repositories import (
    AttachmentRow,
    EmailRow,
    SourceTransactionRow,
    insert_attachment,
    insert_email,
    insert_source_transaction,
)
from app.db.schema import create_tables
from app.pipeline.refund_offset import reconcile_source_refunds


class RefundOffsetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_tables(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    def test_refund_offsets_matching_payment_are_removed_together(self) -> None:
        attachment_id = self._create_attachment(platform="alipay")

        insert_source_transaction(
            self.conn,
            SourceTransactionRow(
                id=str(uuid.uuid4()),
                platform="alipay",
                external_id="ali_pay_1",
                occurred_at="2026-02-10 11:00:00",
                amount=-100.0,
                merchant="支付宝-麦当劳",
                item_desc="购买套餐",
                category=None,
                source_attachment_id=attachment_id,
                raw_payload='{"交易分类":"餐饮美食"}',
            ),
        )
        insert_source_transaction(
            self.conn,
            SourceTransactionRow(
                id=str(uuid.uuid4()),
                platform="alipay",
                external_id="ali_refund_1",
                occurred_at="2026-02-12 12:00:00",
                amount=100.0,
                merchant="支付宝-麦当劳退款",
                item_desc="订单退款",
                category=None,
                source_attachment_id=attachment_id,
                raw_payload='{"交易分类":"退款"}',
            ),
        )
        self.conn.commit()

        stats = reconcile_source_refunds(self.conn)

        self.assertEqual(stats.pair_count, 1)
        self.assertEqual(stats.deleted_rows, 2)
        left_count = self.conn.execute("SELECT COUNT(1) FROM source_transactions_alipay").fetchone()[0]
        self.assertEqual(int(left_count), 0)
        offset_count = self.conn.execute("SELECT COUNT(1) FROM source_refund_offsets").fetchone()[0]
        self.assertEqual(int(offset_count), 1)

    def test_non_refund_income_should_not_be_offset(self) -> None:
        attachment_id = self._create_attachment(platform="wechat")

        insert_source_transaction(
            self.conn,
            SourceTransactionRow(
                id=str(uuid.uuid4()),
                platform="wechat",
                external_id="wx_pay_1",
                occurred_at="2026-02-10 11:00:00",
                amount=-100.0,
                merchant="滴滴出行",
                item_desc="打车",
                category=None,
                source_attachment_id=attachment_id,
                raw_payload='{"交易类型":"商户消费"}',
            ),
        )
        insert_source_transaction(
            self.conn,
            SourceTransactionRow(
                id=str(uuid.uuid4()),
                platform="wechat",
                external_id="wx_income_1",
                occurred_at="2026-02-11 10:00:00",
                amount=100.0,
                merchant="公司转账",
                item_desc="工资",
                category=None,
                source_attachment_id=attachment_id,
                raw_payload='{"交易类型":"转账"}',
            ),
        )
        self.conn.commit()

        stats = reconcile_source_refunds(self.conn)

        self.assertEqual(stats.pair_count, 0)
        left_count = self.conn.execute("SELECT COUNT(1) FROM source_transactions_wechat").fetchone()[0]
        self.assertEqual(int(left_count), 2)
        offset_count = self.conn.execute("SELECT COUNT(1) FROM source_refund_offsets").fetchone()[0]
        self.assertEqual(int(offset_count), 0)

    def test_cmb_credit_nested_section_refund_should_be_offset(self) -> None:
        attachment_id = self._create_attachment(platform="cmb_cc")

        insert_source_transaction(
            self.conn,
            SourceTransactionRow(
                id=str(uuid.uuid4()),
                platform="cmb_cc",
                external_id="cmbcc_pay_1",
                occurred_at="2026-02-01",
                amount=-220.98,
                merchant="支付宝-中日友好医院",
                item_desc="支付宝-中日友好医院",
                category=None,
                source_attachment_id=attachment_id,
                raw_payload='{"raw_payload":{"section":"消费","source":"cmb_credit_pdf"}}',
            ),
        )
        insert_source_transaction(
            self.conn,
            SourceTransactionRow(
                id=str(uuid.uuid4()),
                platform="cmb_cc",
                external_id="cmbcc_refund_1",
                occurred_at="2026-02-06",
                amount=220.98,
                merchant="支付宝-中日友好医院",
                item_desc="支付宝-中日友好医院",
                category=None,
                source_attachment_id=attachment_id,
                raw_payload='{"raw_payload":{"section":"退款","source":"cmb_credit_pdf"}}',
            ),
        )
        self.conn.commit()

        stats = reconcile_source_refunds(self.conn)

        self.assertEqual(stats.pair_count, 1)
        self.assertEqual(stats.deleted_rows, 2)
        left_count = self.conn.execute("SELECT COUNT(1) FROM source_transactions_cmb_cc").fetchone()[0]
        self.assertEqual(int(left_count), 0)
        offset_count = self.conn.execute("SELECT COUNT(1) FROM source_refund_offsets").fetchone()[0]
        self.assertEqual(int(offset_count), 1)

    def _create_attachment(self, platform: str) -> str:
        email_id = str(uuid.uuid4())
        attachment_id = str(uuid.uuid4())
        insert_email(
            self.conn,
            EmailRow(
                id=email_id,
                message_id=str(uuid.uuid4()),
                sender="bot@example.com",
                subject="bill",
                received_at="2026-02-27T12:00:00+08:00",
                type="attachment",
                raw_path="/tmp/raw.eml",
            ),
        )
        insert_attachment(
            self.conn,
            AttachmentRow(
                id=attachment_id,
                email_id=email_id,
                platform=platform,
                file_name="a.csv",
                file_path="/tmp/a.csv",
                file_sha256=str(uuid.uuid4()),
                encrypted=0,
                decrypt_status="success",
                batch_id=None,
                occurred_week=None,
            ),
        )
        return attachment_id


if __name__ == "__main__":
    unittest.main()
