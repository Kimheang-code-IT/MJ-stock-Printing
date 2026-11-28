"""Local PostgreSQL backups (`pg_dump` → local files, 3 retained versions).

Replaces the Google Sheets backup. No backup metadata tables, no spreadsheets:

- ``/api/v1/backups/run`` writes one custom-format dump (`pg_dump -Fc`) into
  ``settings.local_backup_dir`` (a Docker volume), verifies it with
  ``pg_restore --list``, then rotates older dumps keeping the newest 3.
- ``/api/v1/backups/status`` reports the local files (same response keys as
  the legacy API so the SPA Settings card keeps working).
- ``/api/v1/backups/restore`` verifies a dump, but a running database is
  NEVER overwritten automatically — restore is always a manual, documented
  operator action against a stopped API (``pg_restore --clean --dbname``).

Backup runs share the HTTP request's database session only for reading the
``backup`` settings group; the dump itself runs in a subprocess, so a dump
failure can never roll back or block application transactions.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ValidationError, NotFoundError

logger = logging.getLogger("mj.backup")

DUMP_SUFFIX = ".dump"
# Retention: configurable count of verified dumps (default 7).
DEFAULT_KEEP_VERSIONS = 7
_DUMP_TIMEOUT_SECONDS = 600


@dataclass(frozen=True)
class BackupConfig:
    enabled: bool
    interval_hours: int
    keep_versions: int = DEFAULT_KEEP_VERSIONS

    @property
    def configured(self) -> bool:
        # Local backups are always available once pg_dump exists; the legacy
        # "configured" flag (spreadsheet + key) is retired.
        return self.pg_dump_bin is not None

    @property
    def pg_dump_bin(self) -> str | None:
        candidate = (settings.local_backup_pg_dump_bin or "").strip()
        if candidate and Path(candidate).is_file():
            return candidate
        return shutil.which("pg_dump")


async def load_config(session: AsyncSession) -> BackupConfig:
    """Read the persisted `backup` settings group (keys keep frontend shape)."""
    from app.modules.administration import get_setting_value

    enabled = bool(await get_setting_value(session, "backup", "enabled", False))
    raw_hours = await get_setting_value(session, "backup", "interval_hours", 24)
    try:
        hours = int(raw_hours or 24)
    except (TypeError, ValueError):
        hours = 24
    interval_hours = hours if hours in (1, 3, 6, 12, 24) else 24
    raw_keep = await get_setting_value(session, "backup", "keep_versions", DEFAULT_KEEP_VERSIONS)
    try:
        keep_versions = max(1, min(90, int(raw_keep or DEFAULT_KEEP_VERSIONS)))
    except (TypeError, ValueError):
        keep_versions = DEFAULT_KEEP_VERSIONS
    # A deployment-level override (env) wins when set.
    if settings.backup_keep_versions > 0:
        keep_versions = max(1, min(90, settings.backup_keep_versions))
    return BackupConfig(enabled=enabled, interval_hours=interval_hours, keep_versions=keep_versions)


def _connection_args() -> list[str]:
    """pg_dump connection arguments derived from DATABASE_URL."""
    url = (settings.database_url or "").replace("+asyncpg", "").replace("+psycopg2", "")
    if url:
        return [url]
    raise ValidationError("DATABASE_URL is not configured — cannot run pg_dump")


def _dump_dir() -> Path:
    directory = Path(settings.local_backup_dir).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _jobs_for(files: list[Path]) -> list[dict]:
    """Local dumps rendered in the legacy /jobs & /status response shape."""
    jobs: list[dict] = []
    for path in files:
        stat = path.stat()
        started = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        verified_size_ok = stat.st_size > 0
        jobs.append(
            {
                "id": path.name,
                "trigger": "SCHEDULED" if "auto" in path.stem else "MANUAL",
                "status": "COMPLETED" if verified_size_ok else "FAILED",
                "tables_total": 1,
                "tables_succeeded": 1 if verified_size_ok else 0,
                "tables_failed": 0 if verified_size_ok else 1,
                "rows_backed_up": 0,
                "error_message": None if verified_size_ok else "Empty dump file",
                "started_at": started.isoformat(),
                "finished_at": started.isoformat(),
                "file_size": stat.st_size,
                "checksum": _load_manifest(path).get("sha256"),
            }
        )
    return jobs


def _dump_files() -> list[Path]:
    return sorted(
        (p for p in _dump_dir().glob(f"*{DUMP_SUFFIX}") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


async def list_local_backups() -> list[dict]:
    # The subprocess spawn check runs outside the event loop via to_thread in
    # run_backup; listing files is cheap enough to do inline.
    return _jobs_for(_dump_files())


async def get_status(session: AsyncSession) -> dict:
    """`/backups/status` — mirrors the legacy spreadheet response keys."""
    config = await load_config(session)
    files = _jobs_for(_dump_files())
    return {
        "configured": config.configured,
        "enabled": config.enabled,
        "interval_hours": config.interval_hours,
        "keep_versions": config.keep_versions,
        "last_job": files[0] if files else None,
        "tables": [],
        "local_backup_dir": settings.local_backup_dir,
    }


def _run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — fixed argument list, no shell
        command,
        capture_output=True,
        text=True,
        timeout=_DUMP_TIMEOUT_SECONDS,
    )


async def _verify_dump(binary: str, path: Path) -> str | None:
    """`pg_restore --list` proves the dump is loadable. Returns an error reason."""

    def _verify() -> str | None:
        if not path.is_file() or path.stat().st_size == 0:
            return "Dump file is missing or empty"
        result = await_result(binary, path)
        if result.returncode != 0:
            return (result.stderr or "pg_restore verification failed").strip()[:500]
        return None

    def await_result(bin_path: str, dump_path: Path) -> subprocess.CompletedProcess[str]:
        return _run_command([bin_path, "--list", str(dump_path)])

    return await asyncio.to_thread(_verify)


async def _sha256_of(path: Path) -> str:
    def _hash() -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    return await asyncio.to_thread(_hash)


def _write_manifest(path: Path, *, name: str, checksum: str, trigger: str, size: int) -> None:
    """Small JSON sidecar next to the dump (no metadata tables)."""
    import json

    manifest = {
        "file": name,
        "sha256": checksum,
        "size_bytes": size,
        "trigger": trigger,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "pg_dump": "custom",
        "verified": True,
    }
    path.with_suffix(".json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def _load_manifest(path: Path) -> dict:
    import json

    manifest_path = path.with_suffix(".json")
    if not manifest_path.is_file():
        return {}
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


async def run_backup(*, trigger: str = "MANUAL", keep_versions: int | None = None) -> dict:
    """Create + verify one dump, rotate old versions, and record the outcome
    in the `backup` settings group (NOT in any table)."""

    binary = (settings.local_backup_pg_dump_bin or "").strip()
    binary = binary if binary and Path(binary).is_file() else shutil.which("pg_dump")
    if not binary:
        message = (
            "pg_dump is not available. Install the PostgreSQL client in the API "
            "container or run infrastructure/local-backups.ps1 from the host."
        )
        return {
            "id": "",
            "trigger": trigger,
            "status": "FAILED",
            "tables_total": 1,
            "tables_succeeded": 0,
            "tables_failed": 1,
            "rows_backed_up": 0,
            "error_message": message,
        }

    directory = _dump_dir()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    name = f"mj-backup-{'auto' if trigger == 'SCHEDULED' else 'manual'}-{stamp}-{uuid.uuid4().hex[:6]}{DUMP_SUFFIX}"
    final_path = directory / name
    temp_path = directory / f".{name}.tmp"

    def _dump() -> subprocess.CompletedProcess[str]:
        return _run_command(
            [
                binary,
                "--format=custom",
                "--no-owner",
                "--no-privileges",
                "--file",
                str(temp_path),
                *_connection_args(),
            ]
        )

    try:
        result = await asyncio.to_thread(_dump)
    except subprocess.TimeoutExpired:
        result = None
        _dump_error = "pg_dump timed out after %ss" % _DUMP_TIMEOUT_SECONDS
    except OSError as exc:
        result = None
        _dump_error = f"Could not execute pg_dump: {exc}"
    else:
        _dump_error = result.stderr if result.returncode != 0 else None

    if result is not None and result.returncode == 0:
        os.replace(temp_path, final_path)
    else:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        verify_message = _dump_error or "pg_dump failed"
        logger.error("Local backup failed: %s", verify_message)
        return {
            "id": "",
            "trigger": trigger,
            "status": "FAILED",
            "tables_total": 1,
            "tables_succeeded": 0,
            "tables_failed": 1,
            "rows_backed_up": 0,
            "error_message": verify_message,
        }

    verify_error = await _verify_dump(shutil.which("pg_restore") or "pg_restore", final_path)
    if verify_error:
        final_path.unlink(missing_ok=True)
        logger.error("Local backup failed verification: %s", verify_error)
        return {
            "id": "",
            "trigger": trigger,
            "status": "FAILED",
            "tables_total": 1,
            "tables_succeeded": 0,
            "tables_failed": 1,
            "rows_backed_up": 0,
            "error_message": verify_error,
        }

    # Checksum + manifest sidecar (docs/08): the verified dump is hashed and
    # a small JSON manifest records file, checksum, size and trigger.
    checksum = await _sha256_of(final_path)
    await asyncio.to_thread(
        _write_manifest,
        final_path,
        name=name,
        checksum=checksum,
        trigger=trigger,
        size=final_path.stat().st_size,
    )

    # Rotation: keep the newest N verified dumps (configurable; default 7).
    keep = keep_versions if keep_versions is not None else DEFAULT_KEEP_VERSIONS
    removed: list[str] = []
    for old_path in _dump_files()[keep:]:
        try:
            old_path.unlink()
            old_path.with_suffix(".json").unlink(missing_ok=True)
            removed.append(old_path.name)
        except OSError:
            logger.warning("Could not remove old backup %s", old_path.name, exc_info=True)

    message = f"Backup {name} created ({final_path.stat().st_size} bytes)."
    logger.info("Local backup completed: %s (removed %d old files)", name, len(removed))
    return {
        "id": name,
        "trigger": trigger,
        "status": "COMPLETED",
        "tables_total": 1,
        "tables_succeeded": 1,
        "tables_failed": 0,
        "rows_backed_up": 0,
        "error_message": None,
        "checksum": checksum,
    }


async def run_scheduled_backup() -> dict:
    """Scheduler entry point: isolated session never touches caller state."""
    try:
        from app.core.database import SessionFactory

        async with SessionFactory() as session:
            config = await load_config(session)
        return await run_backup(trigger="SCHEDULED", keep_versions=config.keep_versions)
    except Exception as exc:  # noqa: BLE001 — scheduler loop must not die
        logger.exception("Scheduled local backup failed")
        return {
            "id": "",
            "trigger": "SCHEDULED",
            "status": "FAILED",
            "tables_total": 1,
            "tables_succeeded": 0,
            "tables_failed": 1,
            "rows_backed_up": 0,
            "error_message": str(exc),
        }


async def test_backup_connection() -> dict:
    """Prove pg_dump + pg_restore exist and the database answers a ping."""
    binary = shutil.which("pg_dump")
    restore_binary = shutil.which("pg_restore")
    if not binary or not restore_binary:
        return {
            "status": "failed",
            "message": "pg_dump/pg_restore not found. "
            "Run infrastructure/local-backups.ps1 or install the PostgreSQL client.",
        }
    from sqlalchemy import text

    from app.core.database import SessionFactory

    try:
        async with SessionFactory() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "message": f"Database unreachable: {exc}"}
    return {"status": "connected", "message": f"pg_dump + pg_restore found at {binary}"}


async def verify_latest_backup() -> dict:
    """Dry-run restore: list the tables inside the newest dump."""
    files = _dump_files()
    if not files:
        raise NotFoundError("No local backup found")
    binary = shutil.which("pg_restore")
    if not binary:
        raise ValidationError("pg_restore is not available")
    error = await _verify_dump(binary, files[0])
    if error:
        return {"dry_run": True, "verified": False, "file": files[0].name, "error": error}
    return {"dry_run": True, "verified": True, "file": files[0].name, "error": None}
