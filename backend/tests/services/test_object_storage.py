"""Object storage: local filesystem driver behavior (docs/08 §storage).

The MinIO driver was retired — the runtime uses the local filesystem through
Docker bind mounts only.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.core.exceptions import ValidationError
from app.modules.image.service import ImageStorageService, image_object_name
from app.shared.storage import get_object_storage_driver


@pytest.mark.asyncio
async def test_local_driver_roundtrip(tmp_path: Path):
    from app.shared.storage.local_driver import LocalStorageDriver

    driver = LocalStorageDriver(root=tmp_path)
    stored = await driver.put_bytes("images/products/widget.png", b"png-bytes", "image/png")
    assert stored.size == 9
    assert stored.object_name == "images/products/widget.png"
    assert await driver.object_exists("images/products/widget.png") is True
    assert await driver.get_bytes("images/products/widget.png") == b"png-bytes"
    deleted = await driver.delete_object("images/products/widget.png")
    assert deleted is True
    assert await driver.object_exists("images/products/widget.png") is False


@pytest.mark.asyncio
async def test_local_driver_rejects_traversal(tmp_path: Path):
    from app.shared.storage.local_driver import LocalStorageDriver

    driver = LocalStorageDriver(root=tmp_path)
    with pytest.raises(ValidationError):
        await driver.put_bytes("../secret.png", b"x", "image/png")
    with pytest.raises(ValidationError):
        await driver.get_bytes("../secret.png")


def test_driver_factory_local_by_default():
    driver = get_object_storage_driver()
    assert driver.bucket == "local"


def test_image_object_name_stays_backward_compatible():
    name = image_object_name("shop logo!", "Brand Logo (1).jpg", at=datetime(2026, 1, 2, tzinfo=UTC))
    assert name == "images/shop-logo/2026/01/Brand-Logo-1-.jpg"


@pytest.mark.asyncio
async def test_image_service_streams_from_selected_driver(tmp_path: Path):
    service = ImageStorageService()
    stored = await service.upload_image(
        folder="products",
        filename="widget.png",
        content=b"png-bytes",
        content_type="image/png",
    )
    assert stored.bucket == "local"
    assert await service.object_exists(stored.object_name) is True
    response = await service.download_response(stored.object_name)
    assert response.status_code == 200
    assert "widget.png" in response.headers.get("content-disposition", "")
