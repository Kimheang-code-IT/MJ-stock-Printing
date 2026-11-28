"""Local filesystem driver — same semantics as the legacy ImageStorageService.

Files live under `LOCAL_STORAGE_DIR`; the sha256 prefix of the content is the
etag. Directory traversal is impossible (keys are resolved inside the root).
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import settings
from app.core.exceptions import NotFoundError, ValidationError
from app.shared.storage import MAX_OBJECT_BYTES, ObjectStorageDriver, StoredObject, resolve_object_key


class LocalStorageDriver(ObjectStorageDriver):
    bucket = "local"

    def __init__(self, *, root: Path | None = None, max_bytes: int = MAX_OBJECT_BYTES) -> None:
        self.root = (root or Path(settings.local_storage_dir)).expanduser().resolve()
        self.max_bytes = max_bytes

    def resolved_path(self, object_name: str) -> Path:
        path = (self.root / resolve_object_key(object_name)).resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise ValidationError("Invalid object key") from exc
        return path

    async def put_bytes(self, object_name: str, content: bytes, content_type: str) -> StoredObject:
        del content_type  # local files are served by extension
        if len(content) > self.max_bytes:
            raise ValidationError("File is too large")
        path = self.resolved_path(object_name)

        def _write() -> str:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            return hashlib.sha256(content).hexdigest()[:16]

        etag = await asyncio.to_thread(_write)
        return StoredObject(
            bucket=self.bucket,
            object_name=object_name.replace("\\", "/").strip("/"),
            etag=etag,
            size=len(content),
        )

    async def put_file(self, object_name: str, path: str, content_type: str) -> StoredObject:
        del content_type  # local files are served by extension
        key = resolve_object_key(object_name)
        path_ = self.resolved_path(key)

        def _copy() -> tuple[str, int]:
            import shutil as _shutil

            path_.parent.mkdir(parents=True, exist_ok=True)
            _shutil.copyfile(path, path_)
            data_hash = hashlib.sha256(path_.read_bytes()).hexdigest()[:16]
            return data_hash, path_.stat().st_size

        etag, size = await asyncio.to_thread(_copy)
        return StoredObject(bucket=self.bucket, object_name=key, etag=etag, size=size)

    async def get_bytes(self, object_name: str) -> bytes:
        path = self.resolved_path(object_name)
        if not await asyncio.to_thread(path.is_file):
            raise NotFoundError("Object not found")
        return await asyncio.to_thread(path.read_bytes)

    async def object_exists(self, object_name: str) -> bool:
        try:
            path = self.resolved_path(object_name)
        except ValidationError:
            return False
        return await asyncio.to_thread(path.is_file)

    async def delete_object(self, object_name: str) -> bool:
        path = self.resolved_path(object_name)
        if not await asyncio.to_thread(path.is_file):
            return False
        await asyncio.to_thread(path.unlink)
        return True


def image_object_name(folder: str, filename: str, *, at: datetime | None = None) -> str:
    timestamp = at or datetime.now(timezone.utc)
    return f"images/{_safe_segment(folder)}/{timestamp:%Y/%m}/{_safe_segment(filename)}"


def _safe_segment(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip("-.")
    return cleaned or "unknown"
