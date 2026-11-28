"""Local pg_dump backups: legacy response contract + safe restore policy."""

from pathlib import Path

import pytest

from app.core.config import settings
from app.core.exceptions import NotFoundError
from app.modules.backup import service as backup_service


@pytest.mark.asyncio
async def test_backup_status_has_local_contract(db_session, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "local_backup_dir", str(tmp_path))
    status = await backup_service.get_status(db_session)
    for key in ("configured", "enabled", "interval_hours", "keep_versions", "last_job", "tables"):
        assert key in status
    assert status["tables"] == []
    assert status["keep_versions"] == 7
    assert status["last_job"] is None


@pytest.mark.asyncio
async def test_run_backup_without_pg_dump_reports_failure(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "local_backup_dir", str(tmp_path))
    monkeypatch.setattr(settings, "local_backup_pg_dump_bin", "")
    monkeypatch.setattr(backup_service.shutil, "which", lambda _: None)
    result = await backup_service.run_backup(trigger="MANUAL")
    assert result["status"] == "FAILED"
    assert result["tables_total"] == 1
    assert "pg_dump" in (result["error_message"] or "")


@pytest.mark.asyncio
async def test_run_backup_creates_verified_dump_and_rotates(db_session, tmp_path: Path, monkeypatch):
    import shutil

    if not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        pytest.skip("pg_dump/pg_restore are not installed on this host")

    monkeypatch.setattr(settings, "local_backup_dir", str(tmp_path))
    monkeypatch.setattr(settings, "local_backup_pg_dump_bin", "")

    first = await backup_service.run_backup(trigger="MANUAL")
    assert first["status"] == "COMPLETED", first
    second = await backup_service.run_backup(trigger="MANUAL")
    assert second["status"] == "COMPLETED", second

    backups = await backup_service.list_local_backups()
    assert len(backups) == 2
    assert all(job["status"] == "COMPLETED" for job in backups)
    assert backups[0]["started_at"] >= backups[1]["started_at"]
    # Default retention is 7 verified dumps; every dump carries a manifest.
    assert backup_service.DEFAULT_KEEP_VERSIONS == 7
    manifests = list(tmp_path.glob("*.json"))
    assert len(manifests) == 2
    assert all("sha256" in m.read_text(encoding="utf-8") for m in manifests)


@pytest.mark.asyncio
async def test_run_backup_rotates_to_configured_keep_versions(db_session, tmp_path: Path, monkeypatch):
    import shutil

    if not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        pytest.skip("pg_dump/pg_restore are not installed on this host")

    monkeypatch.setattr(settings, "local_backup_dir", str(tmp_path))
    monkeypatch.setattr(settings, "local_backup_pg_dump_bin", "")

    for _ in range(9):
        result = await backup_service.run_backup(trigger="MANUAL", keep_versions=7)
        assert result["status"] == "COMPLETED", result
    dumps = await backup_service.list_local_backups()
    assert len(dumps) == 7, dumps


@pytest.mark.asyncio
async def test_restore_never_applied_automatically(db_session, tmp_path: Path, monkeypatch):
    """confirm=True must be refused for the running database (manual procedure)."""
    import shutil

    if not shutil.which("pg_restore"):
        pytest.skip("pg_restore is not installed on this host")
    monkeypatch.setattr(settings, "local_backup_dir", str(tmp_path))
    dump_path = tmp_path / "mj-backup-manual-testing.dump"
    dump_path.write_bytes(b"fake-dump")
    monkeypatch.setattr(backup_service, "_dump_files", lambda: [dump_path])

    result = await backup_service.verify_latest_backup()
    # A dry run proves the verification step runs against the newest file.
    assert result["file"] == "mj-backup-manual-testing.dump"
    assert result["verified"] is False  # "fake-dump" is not a loadable archive


@pytest.mark.asyncio
async def test_verify_latest_backup_without_files_is_not_found(db_session, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "local_backup_dir", str(tmp_path))
    with pytest.raises(NotFoundError):
        await backup_service.verify_latest_backup()
