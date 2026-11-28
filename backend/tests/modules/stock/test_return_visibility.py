from uuid import uuid4

import pytest

from tests.modules.pos.helpers import make_stocked_product
from tests.utils import admin_headers


@pytest.mark.parametrize("kind", ["sale", "purchase"])
async def test_normal_history_hides_returns_and_fully_returned_original_but_reversal_restores(client, kind):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku=f"VIS-{uuid4().hex[:8]}", name="Return visibility", qty="10")
    pid = product["id"]
    if kind == "sale":
        response = await client.post("/api/v1/pos/sales", json={"payment_method": "CASH", "amount_received": "100",
            "items": [{"product_id": pid, "quantity": "2"}]}, headers=headers)
        assert response.status_code == 201, response.text
        document = response.json()["data"]
        path = f"/api/v1/pos/sales/{document['id']}/return"
        item_key, lines_key = "sale_item_id", "items"
        history_type, reference = "stock_out", document["invoice_no"]
        reverse_path = "/api/v1/pos/sale-returns"
    else:
        response = await client.post("/api/v1/stock/in", json={"paid_amount": "4",
            "items": [{"product_id": pid, "quantity": "2", "unit_cost": "2"}]}, headers=headers)
        assert response.status_code == 201, response.text
        document = response.json()["data"]
        path = f"/api/v1/stock/in/{document['id']}/return"
        item_key, lines_key = "stock_transaction_item_id", "lines"
        history_type, reference = "stock_in", document["document_no"]
        reverse_path = "/api/v1/stock/purchase-returns"

    async def history(kind=history_type, hide=True):
        response = await client.get(f"/api/v1/stock/products/{pid}/history",
            params={"type": kind, "hide_returns": str(hide).lower(), "limit": 100}, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    payload = {"reason": "Visibility test", lines_key: [{item_key: document["items"][0]["id"], "quantity": "1", "restock": True}]}
    first = await client.post(path, json=payload, headers=headers)
    assert first.status_code == 201, first.text
    partial = await history()
    assert reference in {r["reference"] for r in partial["data"]}
    for category in ("stock_in", "stock_out"):
        ordinary = await history(category)
        assert all("return" not in r["reference_type"] for r in ordinary["data"])
        assert ordinary["meta"]["total"] == len(ordinary["data"])

    second = await client.post(path, json=payload, headers=headers)
    assert second.status_code == 201, second.text
    full = await history()
    assert reference not in {r["reference"] for r in full["data"]}
    # This is visibility only. The complete movement history still has every row.
    complete = await history("all", False)
    assert reference in {r["reference"] for r in complete["data"]}
    assert len([r for r in complete["data"] if r["reference_type"] == f"{kind}_return"]) == 2
    reversed_return = await client.post(f"{reverse_path}/{second.json()['data']['id']}/reverse",
        json={"reason": "Restore visibility"}, headers=headers)
    assert reversed_return.status_code == 200, reversed_return.text
    restored = await history()
    assert reference in {r["reference"] for r in restored["data"]}
    assert all("return" not in r["reference_type"] for r in restored["data"])
