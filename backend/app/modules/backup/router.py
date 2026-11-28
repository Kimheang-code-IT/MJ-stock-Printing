"""Local backup API (`/api/v1/backups/*`) — same paths and response keys as
the legacy Google Sheets feature so the SPA Settings card keeps working."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import envelope, get_db_session, require_permission
from app.modules.auth.models import User
from app.modules.backup import service as backup_service
from app.modules.backup.schemas import BackupRestoreRequest

router = APIRouter(prefix="/backups", tags=["backups"])


@router.get("/status")
async def backup_status(
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("settings.view")),
) -> dict:
    return envelope(await backup_service.get_status(db))


@router.get("/jobs")
async def list_backup_jobs(
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("settings.view")),
) -> dict:
    from app.shared.pagination.params import list_meta

    backups = await backup_service.list_local_backups()
    return envelope(backups, list_meta(1, max(len(backups), 1), len(backups)))


@router.post("/test-connection")
async def test_backup_connection(
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("backup.run")),
) -> dict:
    """Prove pg_dump/pg_restore exist and the database answers a ping."""
    return envelope(await backup_service.test_backup_connection())


@router.post("/run")
async def run_backup_now(
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("backup.run")),
) -> dict:
    """Run a manual local backup immediately (verified + rotated, keep 3)."""
    return envelope(await backup_service.run_backup(db, trigger="MANUAL"))


@router.post("/restore")
async def restore_backup_data(
    payload: BackupRestoreRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("backup.restore")),
) -> dict:
    """Restore is never applied automatically.

    ``dry_run`` (default) verifies the newest local dump by listing its tables.
    ``confirm=True`` is refused for a running database — use the documented
    manual restore procedure instead (stop the API, then ``pg_restore``).
    """
    if getattr(payload, "confirm", False):
        result = await backup_service.verify_latest_backup()
        result["automatic_restore"] = False
        result["message"] = (
            "Automatic restore over the running database is disabled. "
            "Use the documented manual restore procedure."
        )
        return envelope(result)
    return envelope(await backup_service.verify_latest_backup())
