"""Reusable object storage: one small driver interface backed by the LOCAL
filesystem (Docker bind mount in deployment, plain directory in dev/tests).

PostgreSQL stores only object keys; binaries never go into the database and
clients only ever receive backend-mediated `/api/v1/images/...` URLs.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.exceptions import ValidationError

MAX_OBJECT_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class StoredObject:
    """Driver-independent result of a write."""

    bucket: str
    object_name: str
    etag: str
    size: int


class ObjectStorageDriver:
    """Minimal contract shared by every storage backend."""

    bucket: str = "storage"

    async def put_bytes(self, object_name: str, content: bytes, content_type: str) -> StoredObject:
        raise NotImplementedError

    async def put_file(self, object_name: str, path: str, content_type: str) -> StoredObject:
        """Large-file write (DB dumps) that never buffers the whole file in memory."""
        raise NotImplementedError

    async def get_bytes(self, object_name: str) -> bytes:
        """Media download payload; raises NotFoundError when missing."""
        raise NotImplementedError

    async def object_exists(self, object_name: str) -> bool:
        raise NotImplementedError

    async def delete_object(self, object_name: str) -> bool:
        raise NotImplementedError


def resolve_object_key(object_name: str) -> str:
    key = (object_name or "").replace("\\", "/").strip("/")
    if not key or ".." in key.split("/"):
        raise ValidationError("Invalid object key")
    return key


def get_object_storage_driver() -> ObjectStorageDriver:
    """Local filesystem driver (bind mount in Docker, plain dir in dev/tests)."""
    from app.shared.storage.local_driver import LocalStorageDriver

    return LocalStorageDriver()
