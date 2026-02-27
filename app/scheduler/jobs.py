from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from app.collector.email_collector import EmailCollector
from app.db.connection import get_connection
from app.db.repositories import insert_job_run
from app.db.schema import create_tables
from app.pipeline.decryptor import decrypt_pending_attachments
from app.pipeline.merger import rebuild_canonical
from app.pipeline.parser_runner import parse_decrypted_attachments
from app.settings import settings

logger = logging.getLogger(__name__)


def collect_emails_light_job() -> None:
    conn = get_connection(settings.db_path)
    try:
        create_tables(conn)
        collector = EmailCollector(settings=settings, conn=conn)
        stats = collector.collect(search_criteria="UNSEEN")
        logger.info("collect_emails_light finished: %s", stats.as_dict())
    finally:
        conn.close()


def noop_job(name: str) -> None:
    logger.info("%s is not implemented yet", name)


def weekly_parse_pipeline_job() -> None:
    conn = get_connection(settings.db_path)
    try:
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
        summary = {
            "collect": collect_stats.as_dict(),
            "decrypt": decrypt_stats.as_dict(),
            "parse": parse_stats.as_dict(),
            "merge": merge_stats.as_dict(),
        }
        insert_job_run(conn, job_name="weekly_parse_pipeline", status="success", summary=str(summary))
        conn.commit()
        logger.info("weekly_parse_pipeline finished: %s", summary)
    finally:
        conn.close()


def build_scheduler() -> BlockingScheduler:
    scheduler = BlockingScheduler(timezone=settings.app_tz)
    scheduler.add_job(collect_emails_light_job, trigger="cron", hour=10, minute=0, id="collect_emails_light")
    scheduler.add_job(weekly_parse_pipeline_job, trigger="cron", day_of_week="sun", hour=22, minute=0, id="weekly_parse_pipeline")
    scheduler.add_job(
        lambda: noop_job("send_weekly_report"),
        trigger="cron",
        day_of_week="mon",
        hour=9,
        minute=0,
        id="send_weekly_report",
    )
    scheduler.add_job(
        lambda: noop_job("cleanup_expired_passwords"),
        trigger="cron",
        day_of_week="mon",
        hour=9,
        minute=30,
        id="cleanup_expired_passwords",
    )
    return scheduler
