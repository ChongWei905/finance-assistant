import sqlite3
import unittest
import uuid

from app.db.repositories import TransactionRow, insert_transaction
from app.db.schema import create_tables
from app.pipeline.merger import rebuild_canonical


class MergerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        create_tables(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    def test_cmb_primary_with_alipay_enrichment(self) -> None:
        cmb_id = str(uuid.uuid4())
        alipay_id = str(uuid.uuid4())

        insert_transaction(
            self.conn,
            TransactionRow(
                id=cmb_id,
                platform="cmb",
                external_id="cmb_1",
                occurred_at="2026-02-27T11:00:00+08:00",
                amount=25.60,
                merchant="招商银行快捷支付",
                item_desc="",
                category=None,
                category_confidence=None,
                source_attachment_id=None,
                raw_payload=None,
            ),
        )
        insert_transaction(
            self.conn,
            TransactionRow(
                id=alipay_id,
                platform="alipay",
                external_id="ali_1",
                occurred_at="2026-02-27T10:58:00+08:00",
                amount=25.60,
                merchant="瑞幸咖啡",
                item_desc="生椰拿铁",
                category="coffee",
                category_confidence=0.9,
                source_attachment_id=None,
                raw_payload=None,
            ),
        )
        self.conn.commit()

        stats = rebuild_canonical(self.conn, window_minutes=30)
        self.assertEqual(stats.matched_pairs, 1)
        self.assertEqual(stats.link_count, 1)

        canonical_rows = self.conn.execute(
            "SELECT primary_transaction_id, merchant, item_desc FROM canonical_transactions ORDER BY created_at"
        ).fetchall()
        self.assertEqual(len(canonical_rows), 1)
        self.assertEqual(canonical_rows[0]["primary_transaction_id"], cmb_id)
        self.assertEqual(canonical_rows[0]["merchant"], "招商银行快捷支付")
        self.assertEqual(canonical_rows[0]["item_desc"], "生椰拿铁")

    def test_unmatched_secondary_kept(self) -> None:
        insert_transaction(
            self.conn,
            TransactionRow(
                id=str(uuid.uuid4()),
                platform="alipay",
                external_id="ali_only_1",
                occurred_at="2026-02-27T10:58:00+08:00",
                amount=18.80,
                merchant="便利店",
                item_desc="零食",
                category=None,
                category_confidence=None,
                source_attachment_id=None,
                raw_payload=None,
            ),
        )
        self.conn.commit()

        stats = rebuild_canonical(self.conn, window_minutes=30)
        self.assertEqual(stats.matched_pairs, 0)
        self.assertEqual(stats.unmatched_secondary, 1)

        row = self.conn.execute("SELECT COUNT(1) AS c FROM canonical_transactions").fetchone()
        self.assertEqual(row["c"], 1)


if __name__ == "__main__":
    unittest.main()

