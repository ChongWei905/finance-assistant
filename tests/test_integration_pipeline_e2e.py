from __future__ import annotations

import csv
import json
import os
import shutil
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
