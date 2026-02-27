from __future__ import annotations

import argparse
import asyncio
import json

from app.collector.email_collector import EmailCollector
from app.db.connection import get_connection
from app.db.repositories import insert_job_run
from app.db.schema import create_tables
from app.logging_config import setup_logging
from app.pipeline.decryptor import decrypt_pending_attachments
from app.pipeline.merger import rebuild_canonical
from app.pipeline.parser_runner import parse_decrypted_attachments
from app.runtime.mail_worker import MailWorker, run_incremental_collect_once
from app.security.crypto import generate_master_key
from app.settings import settings


def cmd_init_db() -> None:
    conn = get_connection(settings.db_path)
    create_tables(conn)
    conn.close()
    print(f"Database initialized at: {settings.db_path}")


def cmd_run_scheduler() -> None:
    from app.scheduler.jobs import build_scheduler

    scheduler = build_scheduler()
    print("Scheduler started.")
    scheduler.start()


def cmd_collect_emails(search_criteria: str, max_messages: int | None) -> None:
    conn = get_connection(settings.db_path)
    create_tables(conn)
    collector = EmailCollector(settings=settings, conn=conn)
    stats = collector.collect(search_criteria=search_criteria, max_messages=max_messages)
    conn.close()
    print(stats.as_dict())


def cmd_collect_emails_incremental(max_messages: int | None) -> None:
    stats, last_uid, new_last_uid = run_incremental_collect_once(
        settings=settings,
        max_messages=max_messages,
    )
    print(
        {
            "stats": stats.as_dict(),
            "cursor": {"last_uid": last_uid, "new_last_uid": new_last_uid},
        }
    )


async def _run_mail_worker_async(once: bool) -> None:
    worker = MailWorker(settings=settings)
    if once:
        await worker.run_once()
    else:
        await worker.run_forever()


def cmd_run_mail_worker(once: bool) -> None:
    asyncio.run(_run_mail_worker_async(once=once))


def cmd_gen_crypto_key() -> None:
    print(generate_master_key())


def cmd_build_canonical(window_minutes: int) -> None:
    conn = get_connection(settings.db_path)
    create_tables(conn)
    stats = rebuild_canonical(conn=conn, window_minutes=window_minutes)
    insert_job_run(conn, job_name="build_canonical", status="success", summary=json.dumps(stats.as_dict()))
    conn.commit()
    conn.close()
    print(stats.as_dict())


def cmd_decrypt_attachments(limit: int | None) -> None:
    conn = get_connection(settings.db_path)
    create_tables(conn)
    stats = decrypt_pending_attachments(
        conn=conn,
        extract_root=settings.extract_dir,
        master_key=settings.crypto_master_key,
        limit=limit,
    )
    insert_job_run(conn, job_name="decrypt_attachments", status="success", summary=json.dumps(stats.as_dict()))
    conn.commit()
    conn.close()
    print(stats.as_dict())


def cmd_parse_transactions(limit: int | None) -> None:
    conn = get_connection(settings.db_path)
    create_tables(conn)
    stats = parse_decrypted_attachments(conn=conn, extract_root=settings.extract_dir, limit=limit)
    insert_job_run(conn, job_name="parse_transactions", status="success", summary=json.dumps(stats.as_dict()))
    conn.commit()
    conn.close()
    print(stats.as_dict())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Personal bill assistant")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Initialize SQLite schema")
    sub.add_parser("run-scheduler", help="Run APScheduler jobs")
    collect_parser = sub.add_parser("collect-emails", help="Collect emails and persist metadata/attachments")
    collect_parser.add_argument("--criteria", default="ALL", help="IMAP search criteria. e.g. ALL, UNSEEN")
    collect_parser.add_argument("--max-messages", type=int, default=None, help="Process only last N matching emails")
    collect_incremental_parser = sub.add_parser(
        "collect-emails-incremental",
        help="Collect only emails newer than stored IMAP UID cursor",
    )
    collect_incremental_parser.add_argument("--max-messages", type=int, default=None, help="Process only last N new emails")
    worker_parser = sub.add_parser("run-mail-worker", help="Run async near-real-time IMAP polling worker")
    worker_parser.add_argument("--once", action="store_true", help="Run one poll cycle and exit")
    sub.add_parser("gen-crypto-key", help="Generate a base64 CRYPTO_MASTER_KEY")
    decrypt_parser = sub.add_parser("decrypt-attachments", help="Decrypt pending statement archives")
    decrypt_parser.add_argument("--limit", type=int, default=None, help="Decrypt only first N pending archives")
    parse_parser = sub.add_parser("parse-transactions", help="Parse decrypted statement files and insert transactions")
    parse_parser.add_argument("--limit", type=int, default=None, help="Parse only first N decrypted attachments")
    canonical_parser = sub.add_parser("build-canonical", help="Build canonical merged transactions view")
    canonical_parser.add_argument("--window-minutes", type=int, default=30, help="Max match window for cmb merge")
    return parser


def main() -> None:
    setup_logging(settings.log_dir)
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.command == "init-db":
            cmd_init_db()
        elif args.command == "run-scheduler":
            cmd_run_scheduler()
        elif args.command == "collect-emails":
            cmd_collect_emails(search_criteria=args.criteria, max_messages=args.max_messages)
        elif args.command == "collect-emails-incremental":
            cmd_collect_emails_incremental(max_messages=args.max_messages)
        elif args.command == "run-mail-worker":
            cmd_run_mail_worker(once=args.once)
        elif args.command == "gen-crypto-key":
            cmd_gen_crypto_key()
        elif args.command == "decrypt-attachments":
            cmd_decrypt_attachments(limit=args.limit)
        elif args.command == "parse-transactions":
            cmd_parse_transactions(limit=args.limit)
        elif args.command == "build-canonical":
            cmd_build_canonical(window_minutes=args.window_minutes)
        else:
            parser.print_help()
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
