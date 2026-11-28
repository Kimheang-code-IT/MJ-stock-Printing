"""Cash/Bank are tender choices; zero paid is a registered customer's debt."""
from decimal import Decimal
from uuid import uuid4

import pytest

from tests.modules.pos.helpers import balance_of, make_customer, make_stocked_product
from tests.utils import admin_headers


@pytest.mark.parametrize('method', ['CASH', 'BANK_QR'])
async def test_zero_paid_decimal_checkout_can_be_collected_later(client, method):
    headers = await admin_headers(client)
    tag = uuid4().hex[:8]
    product = await make_stocked_product(client, headers, sku=f'ZERO-{tag}', name='Product A', qty='1000')
    customer = await make_customer(client, headers, code=f'ZERO-{tag}', name='Zero paid buyer')
    payload = {
        'customer_id': customer['id'], 'payment_method': method, 'amount_received': 0,
        'currency': 'USD', 'exchange_rate': 4000, 'idempotency_key': str(uuid4()),
        'items': [
            {'product_id': product['id'], 'height': 3.43, 'width': 7.3, 'quantity': 10, 'unit_price': 100},
            {'description': 'Service A', 'quantity': 1, 'unit_price': 12},
        ],
    }
    response = await client.post('/api/v1/pos/sales', headers=headers, json=payload)
    assert response.status_code == 201, response.text
    sale = response.json()['data']
    assert Decimal(sale['grand_total']) == Decimal('25051.00')
    assert Decimal(sale['paid_amount']) == 0
    assert sale['payment_status'] == 'UNPAID'
    assert await balance_of(client, headers, product['id']) == Decimal('749.6100')
    retry = await client.post('/api/v1/pos/sales', headers=headers, json=payload)
    assert retry.status_code == 201, retry.text
    assert retry.json()['data']['id'] == sale['id']
    assert await balance_of(client, headers, product['id']) == Decimal('749.6100')
    debts = (await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)).json()['data']
    assert len(debts) == 1
    assert Decimal(debts[0]['remaining_amount']) == Decimal('25051.00')
    payment = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{debts[0]['id']}/payments",
        headers=headers, json={'amount': '25051.00', 'payment_method': method},
    )
    assert payment.status_code == 201, payment.text
    updated = (await client.get(f"/api/v1/pos/sales/{sale['id']}", headers=headers)).json()['data']
    assert updated['payment_status'] == 'PAID'
    assert Decimal(updated['debt_amount']) == 0


@pytest.mark.parametrize('paid', ['0', '-1'])
async def test_zero_or_negative_paid_walk_in_cannot_post_stock(client, paid):
    headers = await admin_headers(client)
    tag = uuid4().hex[:8]
    product = await make_stocked_product(client, headers, sku=f'REJ-{tag}', name='No credit walk-in')
    response = await client.post('/api/v1/pos/sales', headers=headers, json={
        'payment_method': 'CASH', 'amount_received': paid,
        'items': [{'product_id': product['id'], 'quantity': 1}],
    })
    assert response.status_code == 422, response.text
    assert await balance_of(client, headers, product['id']) == Decimal('10.0000')
    if paid == '0':
        assert 'customer_id' in response.json()['detail']['field_errors']
