"""APScheduler 注册与启停（01 号文档：单进程 uvicorn，进程内定时任务）。"""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.core.db import SessionLocal
from app.services import jobs

logger = logging.getLogger("renthub.scheduler")

_scheduler: BackgroundScheduler | None = None

#: 夜间任务执行时刻（服务器本地时间，东八区）
NIGHTLY_HOUR = 3
NIGHTLY_MINUTE = 0


def _job() -> None:
    db = SessionLocal()
    try:
        result = jobs.run_nightly(db)
        logger.info("nightly job: %s", result)
    except Exception:
        logger.exception("nightly job failed")
    finally:
        db.close()


def start() -> BackgroundScheduler | None:
    """启动调度器。重复调用只启动一次。"""
    global _scheduler
    if _scheduler is not None:
        return _scheduler

    scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
    scheduler.add_job(
        _job,
        CronTrigger(hour=NIGHTLY_HOUR, minute=NIGHTLY_MINUTE),
        id="nightly",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info("scheduler started, nightly at %02d:%02d", NIGHTLY_HOUR, NIGHTLY_MINUTE)
    return scheduler


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
