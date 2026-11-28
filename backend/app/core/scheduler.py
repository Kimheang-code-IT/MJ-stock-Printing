"""In-process scheduler. Runs inside the FastAPI API process — not a Docker service.

The daily Telegram summary reads the configured local time every minute.
Redis coordinates a per-local-day claim across API workers/restarts.
No Celery beat or extra container.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import settings

logger = logging.getLogger("mj.scheduler")

LOCK_KEY = "mj:scheduler:daily_summary"
LOCK_TTL_SECONDS = 3600
DAILY_SENT_TTL_SECONDS = 3 * 24 * 3600

BACKUP_LOCK_KEY = "mj:scheduler:backup"
BACKUP_LOCK_TTL_SECONDS = 3600
# How often the backup loop wakes to check whether the interval has elapsed.
BACKUP_POLL_SECONDS = 60


def seconds_until_next_scan(now: datetime | None = None) -> float:
    """Poll at the next minute so Settings changes take effect without restart."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    else:
        moment = moment.astimezone(timezone.utc)
    target = moment.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return max(1.0, (target - moment).total_seconds())


def due_summary_day(now: datetime, time_text: str, timezone_name: str):
    """The latest completed local day, once today's configured time is due."""
    try:
        tz = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo('UTC')
    try:
        scheduled_time = datetime.strptime(time_text, '%H:%M').time()
    except (ValueError, TypeError):
        scheduled_time = datetime.strptime('07:00', '%H:%M').time()
    local = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).astimezone(tz)
    if local.time().replace(tzinfo=None) < scheduled_time:
        return None
    return local.date() - timedelta(days=1)


async def run_daily_summary_once(*, now: datetime | None = None) -> dict:
    """Attempt one due summary; the outer scheduler contains delivery failures."""
    from app.core.database import SessionFactory
    from app.core.redis import get_redis
    from app.modules.administration.service import get_setting_value
    from app.shared.telegram.service import send_daily_summary

    async with SessionFactory() as session:
        if (not settings.telegram_enabled
                or not await get_setting_value(session, 'telegram', 'enabled', True)
                or not await get_setting_value(session, 'telegram', 'daily_summary_enabled', False)):
            return {'enabled': False, 'sent': 0}
        tz_name = str(await get_setting_value(session, 'system', 'timezone', 'UTC') or 'UTC')
        scheduled_time = str(await get_setting_value(session, 'telegram', 'daily_summary_time', '07:00'))
        day = due_summary_day(now or datetime.now(timezone.utc), scheduled_time, tz_name)
        if day is None:
            return {'enabled': True, 'sent': 0, 'due': False}
        # The report day, not the configured clock time, is the delivery key:
        # moving the time or restarting the API must not resend the same day.
        key = f'{LOCK_KEY}:{day.isoformat()}:{tz_name}'
        owner = uuid.uuid4().hex
        try:
            redis = get_redis()
            claimed = await redis.set(key, owner, nx=True, ex=LOCK_TTL_SECONDS)
        except Exception:
            logger.warning('Daily summary skipped: Redis delivery coordination unavailable')
            return {'enabled': True, 'sent': 0, 'retry': True}
        if not claimed:
            return {'enabled': True, 'sent': 0, 'duplicate': True}
        result = {'enabled': True, 'sent': 0}
        try:
            result = await send_daily_summary(session, day=day)
            return result
        finally:
            # Only the current claim owner can mark success or release a retry.
            try:
                if result.get('sent', 0) > 0:
                    await redis.eval(
                        "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('set',KEYS[1],'sent','EX',ARGV[2]) end return 0",
                        1, key, owner, DAILY_SENT_TTL_SECONDS,
                    )
                else:
                    await redis.eval(
                        "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) end return 0",
                        1, key, owner,
                    )
            except Exception:
                logger.warning('Could not finalize the daily-summary delivery claim')


async def _acquire_lock(key: str, ttl_seconds: int) -> bool:
    try:
        from app.core.redis import get_redis

        redis = get_redis()
        return bool(await redis.set(key, "1", nx=True, ex=ttl_seconds))
    except Exception as exc:
        logger.warning("Scheduler lock unavailable (%s); running in this process", exc)
        return True


async def scheduler_loop(stop: asyncio.Event) -> None:
    logger.info('In-process daily summary scheduler started (time/timezone from Settings)')
    while not stop.is_set():
        try:
            summary_result = await run_daily_summary_once()
            if summary_result.get('sent'):
                logger.info('Telegram daily summary: sent=%s', summary_result['sent'])
        except Exception:
            logger.exception('Telegram daily summary failed')
        wait = seconds_until_next_scan()
        try:
            await asyncio.wait_for(stop.wait(), timeout=wait)
            break
        except TimeoutError:
            pass


async def _backup_due() -> bool:
    """True when local backups are enabled, pg_dump exists and the interval
    has elapsed since the newest dump file. (Called from run_scheduled_backup
    consumers; notifications, bot polling and backup remain separate tasks.)"""
    from app.modules.backup import service as backup_service

    config = await _load_backup_config()
    if not config.enabled or not config.configured:
        return False
    files = await backup_service.list_local_backups()
    if not files:
        return True
    started_at = files[0].get("started_at")
    if not started_at:
        return True
    from datetime import datetime

    last_at = datetime.fromisoformat(str(started_at))
    if last_at.tzinfo is None:
        last_at = last_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last_at >= timedelta(hours=config.interval_hours)


async def _load_backup_config():
    from app.core.database import SessionFactory
    from app.modules.backup.service import load_config

    async with SessionFactory() as session:
        return await load_config(session)


async def backup_loop(stop: asyncio.Event) -> None:
    """Local pg_dump backups when enabled in the `backup` settings group."""
    logger.info("Local backup scheduler started")
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=BACKUP_POLL_SECONDS)
            break
        except TimeoutError:
            pass
        if stop.is_set():
            break
        try:
            due = await _backup_due()
        except Exception:
            logger.exception("Could not evaluate the local backup schedule")
            continue
        if not due:
            continue
        if not await _acquire_lock(BACKUP_LOCK_KEY, BACKUP_LOCK_TTL_SECONDS):
            logger.info("Backup skipped: another API process holds the lock")
            continue
        try:
            from app.modules.backup.service import run_scheduled_backup

            result = await run_scheduled_backup()
            logger.info("Scheduled local backup: %s", result.get("status"))
        except Exception:
            logger.exception("Scheduled local backup failed")


def start_backend_scheduler() -> tuple[asyncio.Event, list[asyncio.Task[None]]]:
    stop = asyncio.Event()
    # Telegram daily summary + local backup runs (pg_dump files, keep 3).
    tasks = [
        asyncio.create_task(scheduler_loop(stop), name="mj-scheduler"),
        asyncio.create_task(backup_loop(stop), name="mj-backup-scheduler"),
    ]
    if settings.telegram_enabled and settings.telegram_bot_mode == 'polling':
        from app.telegram_bot import polling_loop

        tasks.append(asyncio.create_task(polling_loop(stop), name='mj-telegram-poller'))
    return stop, tasks
