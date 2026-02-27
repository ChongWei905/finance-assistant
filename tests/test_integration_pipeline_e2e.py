from __future__ import annotations

import csv
import json
import os
import shutil
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path

from app.collector.email_collector import EmailCollector
from app.db.connection import get_connection
from app.db.repositories import mark_parsed_attachments_ingested
from app.db.schema import create_tables
from app.pipeline.decryptor import decrypt_pending_attachments
from app.pipeline.merger import rebuild_canonical
from app.pipeline.parser_runner import parse_decrypted_attachments
from app.settings import settings


class IntegrationPipelineE2ERealFullTests(unittest.TestCase):
    def test_real_source_ingest_and_export_source_csv(self) -> None:
        if os.getenv("RUN_REAL_INTEGRATION") != "1":
            self.skipTest("Set RUN_REAL_INTEGRATION=1 to run real mailbox end-to-end integration")

        # Explicit runtime reset: clear local DB + runtime data dirs before source-ingest run.
        self._reset_runtime_data()

        conn = get_connection(settings.db_path)
        create_tables(conn)

        collector = EmailCollector(settings=settings, conn=conn)
        collect_stats = self._collect_with_retries(
            collector=collector,
            search_criteria="ALL",
            max_messages=200,
            attempts=4,
        )
        decrypt_stats = decrypt_pending_attachments(
            conn=conn,
            extract_root=settings.extract_dir,
            master_key=settings.crypto_master_key,
        )
        parse_stats = parse_decrypted_attachments(conn=conn, extract_root=settings.extract_dir)
        marked = mark_parsed_attachments_ingested(conn)
        conn.commit()

        summary = {
            "collect": collect_stats.as_dict(),
            "decrypt": decrypt_stats.as_dict(),
            "parse": parse_stats.as_dict(),
            "ingest": {"attachments_marked": marked},
        }
        self._export_source_reports(conn=conn, summary=summary)

        email_count = conn.execute("SELECT COUNT(1) FROM emails").fetchone()[0]
        attachment_count = conn.execute("SELECT COUNT(1) FROM attachments").fetchone()[0]
        self.assertGreater(int(email_count), 0)
        self.assertGreater(int(attachment_count), 0)
        for table in (
            "source_transactions_alipay",
            "source_transactions_wechat",
            "source_transactions_cmb",
            "source_transactions_cmb_cc",
        ):
            count = conn.execute(f"SELECT COUNT(1) FROM {table}").fetchone()[0]
            self.assertGreater(int(count), 0, msg=f"source table should contain rows: {table}")

        # CMB (non-credit) source-level filters must be effective.
        cmb_blocked = conn.execute(
            """
            SELECT COUNT(1)
            FROM source_transactions_cmb
            WHERE merchant LIKE '%朝朝宝%' OR item_desc LIKE '%朝朝宝%'
               OR merchant LIKE '%零存整取%' OR item_desc LIKE '%零存整取%'
               OR merchant LIKE '%信用卡还%' OR item_desc LIKE '%信用卡还%'
               OR merchant LIKE '%掌上生活还款%' OR item_desc LIKE '%掌上生活还款%'
            """
        ).fetchone()[0]
        self.assertEqual(int(cmb_blocked), 0)

        # Refund offset audit should match parse stats.
        offset_count = conn.execute("SELECT COUNT(1) FROM source_refund_offsets").fetchone()[0]
        self.assertEqual(int(offset_count), int(parse_stats.refund_offset_pairs))
        self.assertGreaterEqual(int(parse_stats.refund_offset_rows_deleted), int(parse_stats.refund_offset_pairs))
        self.assertLessEqual(int(parse_stats.refund_offset_rows_deleted), int(parse_stats.refund_offset_pairs) * 2)

        # CMB credit-card refund offset: no refund section should remain after source-level offset.
        cmb_cc_remaining_refunds = conn.execute(
            """
            SELECT COUNT(1)
            FROM source_transactions_cmb_cc
            WHERE amount > 0
              AND COALESCE(json_extract(raw_payload, '$.raw_payload.section'), json_extract(raw_payload, '$.section')) = '退款'
            """
        ).fetchone()[0]
        self.assertEqual(int(cmb_cc_remaining_refunds), 0)

        # CMB credit-card special strategies should be observable in real-source audit output.
        cmb_cc_group_sum = conn.execute(
            """
            SELECT COUNT(1)
            FROM source_refund_offsets
            WHERE source_table = 'source_transactions_cmb_cc'
              AND match_basis LIKE 'cmbcc_group_sum_refunds=%'
            """
        ).fetchone()[0]
        cmb_cc_original_sig = conn.execute(
            """
            SELECT COUNT(1)
            FROM source_refund_offsets
            WHERE source_table = 'source_transactions_cmb_cc'
              AND match_basis LIKE 'cmbcc_original_amount_signature=%'
            """
        ).fetchone()[0]
        cmb_cc_partial = conn.execute(
            """
            SELECT COUNT(1)
            FROM source_refund_offsets
            WHERE source_table = 'source_transactions_cmb_cc'
              AND match_basis LIKE 'cmbcc_partial_refund_ratio=%'
            """
        ).fetchone()[0]
        self.assertGreater(int(cmb_cc_group_sum), 0)
        self.assertGreater(int(cmb_cc_original_sig), 0)
        self.assertGreater(int(cmb_cc_partial), 0)

        conn.close()

    def test_real_full_pipeline_and_export_csv(self) -> None:
        if os.getenv("RUN_REAL_INTEGRATION") != "1":
            self.skipTest("Set RUN_REAL_INTEGRATION=1 to run real mailbox end-to-end integration")

        self._reset_runtime_data()

        conn = get_connection(settings.db_path)
        create_tables(conn)

        collector = EmailCollector(settings=settings, conn=conn)
        collect_stats = collector.collect(search_criteria="ALL")

        decrypt_stats = decrypt_pending_attachments(
            conn=conn,
            extract_root=settings.extract_dir,
            master_key=settings.crypto_master_key,
        )
        parse_stats = parse_decrypted_attachments(conn=conn, extract_root=settings.extract_dir)
        merge_stats = rebuild_canonical(conn=conn, window_minutes=30)
        marked = mark_parsed_attachments_ingested(conn)
        conn.commit()

        summary = {
            "collect": collect_stats.as_dict(),
            "decrypt": decrypt_stats.as_dict(),
            "parse": parse_stats.as_dict(),
            "merge": merge_stats.as_dict(),
            "ingest": {"attachments_marked": marked},
        }
        self._export_reports(conn=conn, summary=summary)

        # Real full scenario assertions: should fetch mail and produce at least one attachment row.
        self.assertGreaterEqual(collect_stats.fetched, 1)
        self.assertGreaterEqual(collect_stats.attachments_inserted, 1)
        platform_rows = conn.execute(
            """
            SELECT platform, COALESCE(SUM(rows_created), 0) AS rows_created
            FROM attachment_ingest_state
            GROUP BY platform
            """
        ).fetchall()
        platform_map = {row["platform"]: int(row["rows_created"]) for row in platform_rows}
        for platform in ("alipay", "wechat", "cmb", "cmb_cc"):
            self.assertIn(platform, platform_map)
            self.assertGreater(platform_map[platform], 0)

        # New source validation: CMB credit-card bills must be parsed and persisted.
        cc_attachment_stats = conn.execute(
            """
            SELECT
              COUNT(1) AS total,
              SUM(CASE WHEN parse_status = 'success' THEN 1 ELSE 0 END) AS parsed_success
            FROM attachments
            WHERE platform = 'cmb_cc'
            """
        ).fetchone()
        self.assertIsNotNone(cc_attachment_stats)
        assert cc_attachment_stats is not None
        self.assertGreater(int(cc_attachment_stats["total"] or 0), 0)
        self.assertEqual(int(cc_attachment_stats["total"] or 0), int(cc_attachment_stats["parsed_success"] or 0))

        cc_tx_count = conn.execute("SELECT COUNT(1) FROM source_transactions_cmb_cc").fetchone()[0]
        self.assertGreater(int(cc_tx_count), 0)

        conn.close()

    def _reset_runtime_data(self) -> None:
        # Full reset for real run: DB + runtime artifacts.
        if settings.db_path.exists():
            settings.db_path.unlink()

        for path in [settings.attachment_dir, settings.extract_dir, settings.report_dir, settings.log_dir]:
            if path.exists():
                shutil.rmtree(path)
            path.mkdir(parents=True, exist_ok=True)

    def _collect_with_retries(
        self,
        collector: EmailCollector,
        search_criteria: str,
        max_messages: int,
        attempts: int = 3,
    ):
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                return collector.collect(search_criteria=search_criteria, max_messages=max_messages)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt >= attempts:
                    break
                time.sleep(1.2 * attempt)
        assert last_error is not None
        raise last_error

    def _export_reports(self, conn, summary: dict) -> None:
        ts = datetime.now(tz=UTC).strftime("%Y%m%d_%H%M%S")
        report_dir = settings.report_dir
        report_dir.mkdir(parents=True, exist_ok=True)

        summary_path = report_dir / f"real_full_pipeline_summary_{ts}.json"
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

        self._export_query_csv(
            conn,
            report_dir / f"real_full_canonical_review_{ts}.csv",
            """
            SELECT id, canonical_key, primary_transaction_id, primary_platform, amount, occurred_at,
                   occurred_date, merchant, item_desc, category, source_count, merge_confidence, source_summary
            FROM canonical_transactions
            ORDER BY occurred_at ASC, created_at ASC
            """,
            [
                "id",
                "canonical_key",
                "primary_transaction_id",
                "primary_platform",
                "amount",
                "occurred_at",
                "occurred_date",
                "merchant",
                "item_desc",
                "category",
                "source_count",
                "merge_confidence",
                "source_summary",
            ],
        )

        self._export_query_csv(
            conn,
            report_dir / f"real_full_transactions_{ts}.csv",
            """
            SELECT id, platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id
            FROM (
              SELECT id, 'alipay' AS platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id, created_at
              FROM source_transactions_alipay
              UNION ALL
              SELECT id, 'wechat' AS platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id, created_at
              FROM source_transactions_wechat
              UNION ALL
              SELECT id, 'cmb' AS platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id, created_at
              FROM source_transactions_cmb
              UNION ALL
              SELECT id, 'cmb_cc' AS platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id, created_at
              FROM source_transactions_cmb_cc
            ) all_rows
            ORDER BY occurred_at ASC, created_at ASC
            """,
            ["id", "platform", "external_id", "occurred_at", "amount", "merchant", "item_desc", "source_attachment_id"],
        )

        self._export_query_csv(
            conn,
            report_dir / f"real_full_transaction_links_{ts}.csv",
            """
            SELECT primary_transaction_id, secondary_transaction_id, link_type, confidence, match_basis
            FROM transaction_links
            ORDER BY created_at ASC
            """,
            ["primary_transaction_id", "secondary_transaction_id", "link_type", "confidence", "match_basis"],
        )

        self._export_query_csv(
            conn,
            report_dir / f"real_full_attachment_ingest_state_{ts}.csv",
            """
            SELECT attachment_id, platform, decrypt_status, ingest_status, rows_created, rows_updated, error_code
            FROM attachment_ingest_state
            ORDER BY platform ASC, updated_at ASC
            """,
            ["attachment_id", "platform", "decrypt_status", "ingest_status", "rows_created", "rows_updated", "error_code"],
        )

        self._export_query_csv(
            conn,
            report_dir / f"real_full_attachments_{ts}.csv",
            """
            SELECT id, platform, file_name, decrypt_status, parse_status, waiting_password, last_error_code, file_path
            FROM attachments
            ORDER BY created_at ASC
            """,
            ["id", "platform", "file_name", "decrypt_status", "parse_status", "waiting_password", "last_error_code", "file_path"],
        )

        # Backward-compatible fixed filenames (same as earlier integration export contract).
        (report_dir / "integration_pipeline_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._export_legacy_canonical_review(conn=conn, out_path=report_dir / "integration_pipeline_review.csv")
        self._export_query_csv(
            conn,
            report_dir / "integration_transactions.csv",
            """
            SELECT id, platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id
            FROM (
              SELECT id, 'alipay' AS platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id, created_at
              FROM source_transactions_alipay
              UNION ALL
              SELECT id, 'wechat' AS platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id, created_at
              FROM source_transactions_wechat
              UNION ALL
              SELECT id, 'cmb' AS platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id, created_at
              FROM source_transactions_cmb
              UNION ALL
              SELECT id, 'cmb_cc' AS platform, external_id, occurred_at, amount, merchant, item_desc, source_attachment_id, created_at
              FROM source_transactions_cmb_cc
            ) all_rows
            ORDER BY occurred_at ASC, created_at ASC
            """,
            ["id", "platform", "external_id", "occurred_at", "amount", "merchant", "item_desc", "source_attachment_id"],
        )
        self._export_query_csv(
            conn,
            report_dir / "integration_transaction_links.csv",
            """
            SELECT primary_transaction_id, secondary_transaction_id, link_type, confidence, match_basis
            FROM transaction_links
            ORDER BY created_at ASC
            """,
            ["primary_transaction_id", "secondary_transaction_id", "link_type", "confidence", "match_basis"],
        )
        self._export_query_csv(
            conn,
            report_dir / "integration_attachment_ingest_state.csv",
            """
            SELECT attachment_id, platform, decrypt_status, ingest_status, rows_created, rows_updated, error_code
            FROM attachment_ingest_state
            ORDER BY platform ASC, updated_at ASC
            """,
            ["attachment_id", "platform", "decrypt_status", "ingest_status", "rows_created", "rows_updated", "error_code"],
        )

    def _export_source_reports(self, conn, summary: dict) -> None:
        ts = datetime.now(tz=UTC).strftime("%Y%m%d_%H%M%S")
        report_dir = settings.report_dir
        report_dir.mkdir(parents=True, exist_ok=True)

        (report_dir / f"real_source_pipeline_summary_{ts}.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (report_dir / "integration_source_pipeline_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        source_exports = [
            (
                "source_transactions_alipay",
                "integration_source_transactions_alipay.csv",
                f"real_source_transactions_alipay_{ts}.csv",
            ),
            (
                "source_transactions_wechat",
                "integration_source_transactions_wechat.csv",
                f"real_source_transactions_wechat_{ts}.csv",
            ),
            (
                "source_transactions_cmb",
                "integration_source_transactions_cmb.csv",
                f"real_source_transactions_cmb_{ts}.csv",
            ),
            (
                "source_transactions_cmb_cc",
                "integration_source_transactions_cmb_cc.csv",
                f"real_source_transactions_cmb_cc_{ts}.csv",
            ),
        ]
        for table_name, fixed_name, ts_name in source_exports:
            sql = f"""
                SELECT id, source_attachment_id, external_id, occurred_at, amount, merchant, item_desc, category, raw_payload
                FROM {table_name}
                ORDER BY occurred_at ASC, created_at ASC
            """
            columns = [
                "id",
                "source_attachment_id",
                "external_id",
                "occurred_at",
                "amount",
                "merchant",
                "item_desc",
                "category",
                "raw_payload",
            ]
            self._export_query_csv(conn, report_dir / fixed_name, sql, columns)
            self._export_query_csv(conn, report_dir / ts_name, sql, columns)

        self._export_query_csv(
            conn,
            report_dir / "integration_source_refund_offsets.csv",
            """
            SELECT source_table, refund_transaction_id, payment_transaction_id, abs_amount,
                   refund_occurred_at, payment_occurred_at, confidence, match_basis, created_at
            FROM source_refund_offsets
            ORDER BY source_table ASC, created_at ASC
            """,
            [
                "source_table",
                "refund_transaction_id",
                "payment_transaction_id",
                "abs_amount",
                "refund_occurred_at",
                "payment_occurred_at",
                "confidence",
                "match_basis",
                "created_at",
            ],
        )
        self._export_query_csv(
            conn,
            report_dir / f"real_source_refund_offsets_{ts}.csv",
            """
            SELECT source_table, refund_transaction_id, payment_transaction_id, abs_amount,
                   refund_occurred_at, payment_occurred_at, confidence, match_basis, created_at
            FROM source_refund_offsets
            ORDER BY source_table ASC, created_at ASC
            """,
            [
                "source_table",
                "refund_transaction_id",
                "payment_transaction_id",
                "abs_amount",
                "refund_occurred_at",
                "payment_occurred_at",
                "confidence",
                "match_basis",
                "created_at",
            ],
        )

    def _export_legacy_canonical_review(self, conn, out_path: Path) -> None:
        rows = conn.execute(
            """
            SELECT id, canonical_key, primary_transaction_id, primary_platform, amount, occurred_at,
                   merchant, item_desc, category, source_count, merge_confidence, source_summary
            FROM canonical_transactions
            ORDER BY occurred_at ASC, created_at ASC
            """
        ).fetchall()
        with out_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "canonical_id",
                    "canonical_key",
                    "primary_transaction_id",
                    "primary_platform",
                    "amount",
                    "occurred_at",
                    "merchant",
                    "item_desc",
                    "category",
                    "source_count",
                    "merge_confidence",
                    "source_platforms",
                    "source_transaction_ids",
                ]
            )
            for row in rows:
                summary = json.loads(row["source_summary"]) if row["source_summary"] else {}
                sources = summary.get("sources", []) if isinstance(summary, dict) else []
                source_platforms = [str(s.get("platform")) for s in sources if isinstance(s, dict) and s.get("platform")]
                source_tx_ids = [str(s.get("id")) for s in sources if isinstance(s, dict) and s.get("id")]
                writer.writerow(
                    [
                        row["id"],
                        row["canonical_key"],
                        row["primary_transaction_id"],
                        row["primary_platform"],
                        row["amount"],
                        row["occurred_at"],
                        row["merchant"],
                        row["item_desc"],
                        row["category"],
                        row["source_count"],
                        row["merge_confidence"],
                        "|".join(source_platforms),
                        "|".join(source_tx_ids),
                    ]
                )

    def _export_query_csv(self, conn, out_path: Path, sql: str, columns: list[str]) -> None:
        rows = conn.execute(sql).fetchall()
        with out_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(columns)
            for row in rows:
                writer.writerow([row[col] for col in columns])


if __name__ == "__main__":
    unittest.main()
