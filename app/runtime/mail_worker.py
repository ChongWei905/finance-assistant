from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING

from app.collector.email_collector import CollectStats, EmailCollector
from app.db.connection import get_connection
from app.db.repositories import insert_job_run, mark_parsed_attachments_ingested
from app.db.schema import create_tables
from app.pipeline.decryptor import decrypt_pending_attachments
from app.pipeline.merger import rebuild_canonical
from app.pipeline.parser_runner import parse_decrypted_attachments
from app.runtime.cursor_store import (
    get_imap_last_uid,
    set_imap_last_uid,
    set_mail_worker_status,
    touch_mail_worker_heartbeat,
)

if TYPE_CHECKING:
    from app.settings import Settings

logger = logging.getLogger(__name__)


def run_incremental_collect_once(
    settings: Settings,
    max_messages: int | None = None,
) -> tuple[CollectStats, int | None, int | None]:
    conn = get_connection(settings.db_path)
    try:
        create_tables(conn)
        last_uid = get_imap_last_uid(conn)
        collector = EmailCollector(settings=settings, conn=conn)
        stats, new_last_uid = collector.collect_incremental(last_uid=last_uid, max_messages=max_messages)
        if new_last_uid is not None and (last_uid is None or new_last_uid > last_uid):
            set_imap_last_uid(conn, new_last_uid)
        touch_mail_worker_heartbeat(conn)
        conn.commit()
        return stats, last_uid, new_last_uid
    finally:
        conn.close()


def run_processing_pipeline_once(
    settings: Settings,
    decrypt_limit: int | None = None,
    parse_limit: int | None = None,
    merge_window_minutes: int = 30,
    job_name: str = "mail_worker_pipeline",
) -> dict[str, dict[str, int]]:
    conn = get_connection(settings.db_path)
    try:
        create_tables(conn)
        decrypt_stats = decrypt_pending_attachments(
            conn=conn,
            extract_root=settings.extract_dir,
            master_key=settings.crypto_master_key,
            limit=decrypt_limit,
        )
        parse_stats = parse_decrypted_attachments(conn=conn, extract_root=settings.extract_dir, limit=parse_limit)
        merge_stats = rebuild_canonical(conn=conn, window_minutes=merge_window_minutes)
        ingested_attachments = mark_parsed_attachments_ingested(conn)
        summary: dict[str, dict[str, int]] = {
            "decrypt": decrypt_stats.as_dict(),
            "parse": parse_stats.as_dict(),
            "merge": merge_stats.as_dict(),
            "ingest": {"attachments_marked": ingested_attachments},
        }
        insert_job_run(conn, job_name=job_name, status="success", summary=json.dumps(summary, ensure_ascii=False))
        touch_mail_worker_heartbeat(conn)
        conn.commit()
        return summary
    except Exception as exc:  # noqa: BLE001
        insert_job_run(conn, job_name=job_name, status="failed", summary=str(exc))
        touch_mail_worker_heartbeat(conn)
        conn.commit()
        raise
    finally:
        conn.close()


def update_worker_status(settings: Settings, status: str) -> None:
    conn = get_connection(settings.db_path)
    try:
        create_tables(conn)
        set_mail_worker_status(conn, status)
        touch_mail_worker_heartbeat(conn)
        conn.commit()
    finally:
        conn.close()


class MailWorker:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.poll_interval_seconds = max(1, settings.mail_poll_interval_seconds)
        self.max_messages_per_poll = settings.mail_max_messages_per_poll

        self._stop_event = asyncio.Event()
        self._pipeline_triggered = False
        self._pipeline_task: asyncio.Task | None = None

    async def run_forever(self) -> None:
        await asyncio.to_thread(update_worker_status, self.settings, "running")
        logger.info(
            "mail worker started; poll_interval_seconds=%s max_messages_per_poll=%s",
            self.poll_interval_seconds,
            self.max_messages_per_poll,
        )

        try:
            while not self._stop_event.is_set():
                await self._poll_once()
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_interval_seconds)
                except TimeoutError:
                    continue
        finally:
            await self._wait_for_pipeline()
            await asyncio.to_thread(update_worker_status, self.settings, "stopped")
            logger.info("mail worker stopped")

    async def run_once(self) -> None:
        await asyncio.to_thread(update_worker_status, self.settings, "running_once")
        try:
            await self._poll_once()
            await self._wait_for_pipeline()
        finally:
            await asyncio.to_thread(update_worker_status, self.settings, "stopped")

    def stop(self) -> None:
        self._stop_event.set()

    async def _poll_once(self) -> None:
        try:
            stats, last_uid, new_last_uid = await asyncio.to_thread(
                run_incremental_collect_once,
                self.settings,
                self.max_messages_per_poll,
            )
        except Exception:  # noqa: BLE001
            logger.exception("mail worker collect cycle failed")
            await asyncio.to_thread(update_worker_status, self.settings, "running_error")
            return

        logger.info(
            "mail worker collect cycle: fetched=%s inserted=%s skipped=%s failed=%s last_uid=%s new_last_uid=%s",
            stats.fetched,
            stats.emails_inserted,
            stats.skipped_existing,
            stats.failed,
            last_uid,
            new_last_uid,
        )

        should_trigger = (stats.attachments_inserted > 0) or (stats.password_entries_inserted > 0)
        if should_trigger:
            self._trigger_pipeline()

    def _trigger_pipeline(self) -> None:
        self._pipeline_triggered = True
        if self._pipeline_task is None or self._pipeline_task.done():
            self._pipeline_task = asyncio.create_task(self._run_pipeline_until_idle())

    async def _run_pipeline_until_idle(self) -> None:
        while self._pipeline_triggered:
            self._pipeline_triggered = False
            try:
                summary = await asyncio.to_thread(run_processing_pipeline_once, self.settings)
                logger.info("mail worker pipeline cycle finished: %s", summary)
            except Exception:  # noqa: BLE001
                logger.exception("mail worker pipeline cycle failed")

    async def _wait_for_pipeline(self) -> None:
        if self._pipeline_task is not None and not self._pipeline_task.done():
            await self._pipeline_task
