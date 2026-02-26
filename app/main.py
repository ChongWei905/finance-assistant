from __future__ import annotations

import argparse

from app.collector.email_collector import EmailCollector
from app.db.connection import get_connection
from app.db.schema import create_tables
from app.logging_config import setup_logging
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


def cmd_gen_crypto_key() -> None:
    print(generate_master_key())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Personal bill assistant")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Initialize SQLite schema")
    sub.add_parser("run-scheduler", help="Run APScheduler jobs")
    collect_parser = sub.add_parser("collect-emails", help="Collect emails and persist metadata/attachments")
    collect_parser.add_argument("--criteria", default="ALL", help="IMAP search criteria. e.g. ALL, UNSEEN")
    collect_parser.add_argument("--max-messages", type=int, default=None, help="Process only last N matching emails")
    sub.add_parser("gen-crypto-key", help="Generate a base64 CRYPTO_MASTER_KEY")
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
        elif args.command == "gen-crypto-key":
            cmd_gen_crypto_key()
        else:
            parser.print_help()
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
