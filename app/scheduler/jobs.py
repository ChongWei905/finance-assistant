from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from app.runtime.mail_worker import run_incremental_collect_once, run_processing_pipeline_once
from app.settings import settings

logger = logging.getLogger(__name__)


def collect_emails_light_job() -> None:
    try:
        stats, last_uid, new_last_uid = run_incremental_collect_once(
            settings=settings,
            max_messages=settings.mail_max_messages_per_poll,
        )
        logger.info(
            "collect_emails_light finished: stats=%s last_uid=%s new_last_uid=%s",
            stats.as_dict(),
            last_uid,
            new_last_uid,
        )
    except Exception:  # noqa: BLE001
        logger.exception("collect_emails_light failed")


def noop_job(name: str) -> None:
    logger.info("%s is not implemented yet", name)


def weekly_parse_pipeline_job() -> None:
    try:
        collect_stats, last_uid, new_last_uid = run_incremental_collect_once(
            settings=settings,
            max_messages=None,
        )
        pipeline_summary = run_processing_pipeline_once(
            settings=settings,
            merge_window_minutes=30,
            job_name="weekly_parse_pipeline",
        )
        summary = {
            "collect": collect_stats.as_dict(),
            "cursor": {"last_uid": last_uid, "new_last_uid": new_last_uid},
            **pipeline_summary,
        }
        logger.info("weekly_parse_pipeline finished: %s", summary)
    except Exception:  # noqa: BLE001
        logger.exception("weekly_parse_pipeline failed")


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
