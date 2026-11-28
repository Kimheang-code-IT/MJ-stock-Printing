"""Image storage service — a thin adapter over the shared object storage.

The service exposes the exact same surface as the legacy local-disk version
(`from_settings`, `upload_image`, `put_bytes`, `get_bytes`, `object_exists`,
`resolved_path` for FileResponse) so the router contract is unchanged while
the storage backend is switchable through `OBJECT_STORAGE_DRIVER` (local|minio).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Response
from urllib.parse import quote

from app.core.config import settings
from app.core.exceptions import NotFoundError, ValidationError
from app.shared.storage import MAX_OBJECT_BYTES
from app.shared.storage import StoredObject
from app.shared.storage import get_object_storage_driver
from app.shared.storage.local_driver import LocalStorageDriver

__all__ = [
    "MAX_IMAGE_BYTES",
    "ImageStorageService",
    "StoredObject",
    "image_object_name",
    "resolve_media_url",
]

MAX_IMAGE_BYTES = MAX_OBJECT_BYTES


def _safe_segment(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip("-.")
    return cleaned or "unknown"


def image_object_name(folder: str, filename: str, *, at: datetime | None = None) -> str:
    timestamp = at or datetime.now(timezone.utc)
    safe_folder = _safe_segment(folder)
    safe_filename = _safe_segment(filename)
    return f"images/{safe_folder}/{timestamp:%Y/%m}/{safe_filename}"


def resolve_media_url(object_key: str | None) -> str | None:
    """Resolve an object key to the API-mediated download URL."""
    if not object_key:
        return None
    return "/api/v1/images/" + quote(object_key.replace("\\", "/").strip("/"))


class ImageStorageService:
    """Write and read media through the configured object-storage driver."""

    def __init__(
        self,
        *,
        driver=None,
        root: Path | None = None,
        max_bytes: int = MAX_IMAGE_BYTES,
    ) -> None:
        self.max_bytes = max_bytes
        if driver is None:
            self.driver = LocalStorageDriver(root=root, max_bytes=max_bytes)
        else:
            # Driver-provided callers manage their own limits.
            self.driver = driver

    @classmethod
    def from_settings(cls) -> "ImageStorageService":
        driver = get_object_storage_driver()
        return cls(driver=driver, max_bytes=settings.max_upload_bytes)

    @property
    def bucket(self) -> str:
        return self.driver.bucket

    def resolved_path(self, object_name: str) -> Path:
        """Local driver only: FileResponse needs a filesystem path.

        When the configured driver is not local (e.g. MinIO) the router must
        stream via `download_response` instead of this accessor.
        """
        if not isinstance(self.driver, LocalStorageDriver):
            raise ValidationError("resolved_path requires the local storage driver")
        return self.driver.resolved_path(object_name)

    async def put_bytes(self, object_name: str, content: bytes, content_type: str) -> StoredObject:
        return await self.driver.put_bytes(object_name, content, content_type)

    async def get_bytes(self, object_name: str) -> bytes:
        return await self.driver.get_bytes(object_name)

    async def upload_image(
        self,
        *,
        folder: str,
        filename: str,
        content: bytes,
        content_type: str,
        at: datetime | None = None,
    ) -> StoredObject:
        object_name = image_object_name(folder, filename, at=at)
        return await self.put_bytes(object_name, content, content_type)

    async def object_exists(self, object_name: str) -> bool:
        return await self.driver.object_exists(object_name)

    async def download_response(self, object_name: str) -> Response:
        """Driver-independent media streaming (used by the GET route)."""
        if isinstance(self.driver, LocalStorageDriver):
            return await self._local_response(object_name)
        content = await self.driver.get_bytes(object_name)
        key = resolve_key_for_download(object_name)
        filename = key.rsplit("/", 1)[-1]
        return Response(
            content=content,
            media_type=_content_type_for(key),
            headers={
                "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}",
                "Cache-Control": "public, max-age=86400",
            },
        )

    async def _local_response(self, object_name: str) -> Response:
        key = resolve_key_for_download(object_name)
        path = self.resolved_path(key)
        if not await self.object_exists(key):
            raise NotFoundError("Object not found")
        filename = key.rsplit("/", 1)[-1]
        from fastapi.responses import FileResponse

        return FileResponse(
            path,
            media_type=_content_type_for(key),
            filename=filename,
            headers={
                "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}",
                "Cache-Control": "public, max-age=86400",
            },
        )

    async def delete_object(self, object_name: str) -> bool:
        return await self.driver.delete_object(object_name)


def resolve_key_for_download(object_key: str) -> str:
    return (object_key or "").replace("\\", "/").strip("/")


def _content_type_for(key: str) -> str:
    suffix = key.rsplit(".", 1)
    suffix_key = f".{suffix[-1].lower()}" if len(suffix) > 1 else ""
    # Raster images plus the formats the Legacy router served.
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".pdf": "application/pdf",
    }.get(suffix_key, "application/octet-stream")
