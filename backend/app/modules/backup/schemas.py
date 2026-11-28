"""Local backup IO schemas."""

from pydantic import BaseModel, Field


class BackupRestoreRequest(BaseModel):
    """``dry_run`` verifies the newest dump listing; ``confirm=True`` is
    refused with a document (never applied to the running database)."""

    tables: list[str] | None = Field(default=None)
    dry_run: bool = False
    confirm: bool = False
