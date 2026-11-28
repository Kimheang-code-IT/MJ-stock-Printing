import uuid
from decimal import Decimal

from tests.utils import admin_headers, deactivate_then_delete, login

VIEWER_EMAIL = "uom-viewer@example.com"
VIEWER_PASSWORD = "viewerpass1"


async def _options(client, headers) -> dict[str, dict]:
    response = await client.get("/api/v1/uoms/options", headers=headers)
    assert response.status_code == 200, response.text
    return {row["code"]: row for row in response.json()["data"]}


async def _uom_id(client, headers, code: str) -> str:
    return (await _options(client, headers))[code]["id"]


async def _category_id(client, headers) -> str:
    suffix = uuid.uuid4().hex[:8]
    created = await client.post(
        "/api/v1/categories",
        json={"code": f"UOMC-{suffix}", "name": f"UOM Cat {suffix}"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    return created.json()["data"]["id"]


async def test_uom_seeded_catalog(client):
    headers = await admin_headers(client)
    options = await _options(client, headers)
    for code in ("PCS", "KG", "M", "M2", "L", "CM", "G", "FT2", "CM2"):
        assert code in options, f"{code} should be seeded"
    assert options["PCS"]["isBase"] is True
    assert options["CM2"]["category"] == "AREA"
    assert Decimal(str(options["CM2"]["conversionFactor"])) == Decimal("0.0001")


async def test_uom_crud_and_duplicate_code(client):
    headers = await admin_headers(client)
    code = f"ZZ{uuid.uuid4().hex[:6]}"
    created = await client.post(
        "/api/v1/uoms",
        json={
            "code": code,
            "name": "Test Unit",
            "category": "LENGTH",
            "baseUomId": await _uom_id(client, headers, "M"),
            "conversionFactor": "0.5",
            "decimalPrecision": 3,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()["data"]
    assert body["baseUomCode"] == "M"
    assert body["isBase"] is False

    duplicate = await client.post(
        "/api/v1/uoms",
        json={"code": code, "name": "Dup", "category": "LENGTH"},
        headers=headers,
    )
    assert duplicate.status_code == 409

    patched = await client.patch(
        f"/api/v1/uoms/{body['id']}", json={"name": "Renamed Unit"}, headers=headers
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["name"] == "Renamed Unit"

    deleted = await deactivate_then_delete(client, headers, f"/api/v1/uoms/{body['id']}")
    assert deleted.status_code == 200


async def test_uom_conversion_within_category(client):
    headers = await admin_headers(client)
    options = await _options(client, headers)

    async def convert(from_code, to_code, quantity):
        response = await client.post(
            "/api/v1/uoms/convert",
            json={
                "fromUomId": options[from_code]["id"],
                "toUomId": options[to_code]["id"],
                "quantity": quantity,
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return Decimal(str(response.json()["data"]["converted"]))

    assert await convert("PCS", "PCS", "7") == Decimal("7")
    assert await convert("G", "KG", "1500") == Decimal("1.5")
    assert await convert("CM", "M", "200") == Decimal("2")
    assert await convert("CM2", "M2", "30000") == Decimal("3")
    assert (await convert("FT2", "M2", "1")).quantize(Decimal("0.00000001")) == Decimal("0.09290304")
    assert await convert("ML", "L", "250") == Decimal("0.25")


async def test_uom_conversion_blocks_cross_category(client):
    headers = await admin_headers(client)
    options = await _options(client, headers)
    response = await client.post(
        "/api/v1/uoms/convert",
        json={
            "fromUomId": options["KG"]["id"],
            "toUomId": options["M2"]["id"],
            "quantity": "1",
        },
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "VALIDATION_ERROR"


async def test_uom_rejects_zero_factor_and_bad_base(client):
    headers = await admin_headers(client)
    zero = await client.post(
        "/api/v1/uoms",
        json={
            "code": f"Z{uuid.uuid4().hex[:6]}",
            "name": "Zero",
            "category": "LENGTH",
            "baseUomId": await _uom_id(client, headers, "M"),
            "conversionFactor": "0",
        },
        headers=headers,
    )
    assert zero.status_code == 422

    mismatch = await client.post(
        "/api/v1/uoms",
        json={
            "code": f"M{uuid.uuid4().hex[:6]}",
            "name": "Bad Base",
            "category": "LENGTH",
            "baseUomId": await _uom_id(client, headers, "KG"),
        },
        headers=headers,
    )
    assert mismatch.status_code == 422

    second_base = await client.post(
        "/api/v1/uoms",
        json={"code": f"B{uuid.uuid4().hex[:6]}", "name": "Second Base", "category": "LENGTH"},
        headers=headers,
    )
    assert second_base.status_code == 409


async def test_uom_requires_permission(client, db_session):
    from tests.utils import create_user_with_role

    await create_user_with_role(
        db_session,
        email=VIEWER_EMAIL,
        password=VIEWER_PASSWORD,
        role_name="UOM Viewer",
        permissions=["uom.view"],
    )
    await db_session.commit()
    data = await login(client, VIEWER_EMAIL, VIEWER_PASSWORD)
    headers = {"Authorization": f"Bearer {data['access_token']}"}

    assert (await client.get("/api/v1/uoms", headers=headers)).status_code == 200
    denied = await client.post(
        "/api/v1/uoms",
        json={"code": "NOPE", "name": "Nope", "category": "LENGTH"},
        headers=headers,
    )
    assert denied.status_code == 403


async def test_uom_delete_blocked_when_product_uses_it(client):
    headers = await admin_headers(client)
    options = await _options(client, headers)
    base_id = options["CM2"]["id"]

    product = await client.post(
        "/api/v1/products",
        json={
            "sku": f"AREA-{uuid.uuid4().hex[:8]}",
            "name": "Glass 8mm",
            "category_id": await _category_id(client, headers),
            "selling_price": "12.00",
            "baseUomId": base_id,
            "uomPrices": [
                {"uomId": options["M2"]["id"], "factorToBase": "10000", "salePrice": "12.00", "isDefaultSale": True},
            ],
        },
        headers=headers,
    )
    assert product.status_code == 201, product.text
    body = product.json()["data"]
    assert body["base_uom_code"] == "CM2"
    assert body["uom_prices"][0]["uom_code"] == "M2"

    blocked = await client.delete(f"/api/v1/uoms/{base_id}", headers=headers)
    assert blocked.status_code == 409


async def test_product_accepts_any_uom(client):
    """UOMs have no active/inactive lifecycle: every UOM can be assigned."""
    headers = await admin_headers(client)
    options = await _options(client, headers)
    created = await client.post(
        "/api/v1/uoms",
        json={
            "code": f"OK{uuid.uuid4().hex[:6]}",
            "name": "Usable Unit",
            "category": "LENGTH",
            "baseUomId": options["M"]["id"],
            "conversionFactor": "0.25",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    unit_id = created.json()["data"]["id"]

    response = await client.post(
        "/api/v1/products",
        json={
            "sku": f"OKUOM-{uuid.uuid4().hex[:8]}",
            "name": "Any UOM Product",
            "category_id": await _category_id(client, headers),
            "selling_price": "1.00",
            "baseUomId": unit_id,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["data"]["base_uom_id"] == unit_id


async def test_product_rejects_incompatible_uom_category(client):
    headers = await admin_headers(client)
    options = await _options(client, headers)
    response = await client.post(
        "/api/v1/products",
        json={
            "sku": f"BAD-{uuid.uuid4().hex[:8]}",
            "name": "Bad UOM Product",
            "category_id": await _category_id(client, headers),
            "selling_price": "1.00",
            "baseUomId": options["KG"]["id"],
            "uomPrices": [{"uomId": options["M2"]["id"], "factorToBase": "1", "salePrice": "1.00"}],
        },
        headers=headers,
    )
    assert response.status_code == 422
    assert "field_errors" in response.json()["detail"]
