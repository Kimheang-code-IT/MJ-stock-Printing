"""TEMPORARY invoice-only extra text on product lines: appended to the sale
item's product-name snapshot; the real product name is never modified."""
from uuid import uuid4

from tests.modules.pos.helpers import make_stocked_product
from tests.utils import admin_headers


async def test_product_line_extra_text_lands_on_invoice_not_product(client):
    headers = await admin_headers(client)
    tag = uuid4().hex[:8]
    product = await make_stocked_product(client, headers, sku=f'EXT-{tag}', name='Aluminium Frame', qty='100')
    plain = await make_stocked_product(client, headers, sku=f'EXT2-{tag}', name='Plain Product', qty='100')
    payload = {
        'payment_method': 'CASH', 'amount_received': 999,
        'items': [
            # Extra text must appear on the invoice line, temporarily.
            {'product_id': product['id'], 'quantity': 2, 'description': 'Width 2m - Red - Install at site'},
            # Whitespace-only extra text = no extra text.
            {'product_id': plain['id'], 'quantity': 1, 'description': '   '},
        ],
    }
    response = await client.post('/api/v1/pos/sales', headers=headers, json=payload)
    assert response.status_code == 201, response.text
    sale = response.json()['data']
    names = {item['product_name'] for item in sale['items']}
    assert 'Aluminium Frame Width 2m - Red - Install at site' in names
    assert 'Plain Product' in names
    # The product master record keeps its original name.
    fetched = (await client.get(f"/api/v1/products/{product['id']}", headers=headers)).json()['data']
    assert fetched['name'] == 'Aluminium Frame'

    # Receipt endpoint (invoice print) shows the same snapshot name.
    receipt = (await client.get(f"/api/v1/pos/sales/{sale['id']}/receipt", headers=headers)).json()['data']
    receipt_names = {item['name'] for item in receipt['items']}
    assert 'Aluminium Frame Width 2m - Red - Install at site' in receipt_names

    # Whitespace-only description did not alter the second line's name.
    assert not any(item['product_name'].endswith(' ') for item in sale['items'])
