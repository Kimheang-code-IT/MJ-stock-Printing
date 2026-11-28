"""Dimension inputs retain decimals; existing POS area/piece pricing is kept."""
from decimal import Decimal
from uuid import uuid4

from tests.modules.pos.helpers import make_stocked_product
from tests.utils import admin_headers


async def test_pos_height_width_accept_four_decimal_places(client):
    headers = await admin_headers(client)
    tag = uuid4().hex[:8]
    product = await make_stocked_product(client, headers, sku=f'DEC-{tag}', name=f'Decimal banner {tag}', qty='10')
    response = await client.post('/api/v1/pos/sales', headers=headers, json={
        'payment_method': 'CASH', 'amount_received': '100',
        'items': [{'product_id': product['id'], 'quantity': '2', 'height': '1.2345', 'width': '0.5'}],
    })
    assert response.status_code == 201, response.text
    item = response.json()['data']['items'][0]
    assert Decimal(item['height']) == Decimal('1.2345')
    assert Decimal(item['width']) == Decimal('0.5000')
    assert Decimal(item['area_m2']) == Decimal('0.6173')
    assert Decimal(item['quantity']) == Decimal('1.2346')
