"""Canonical Telegram notifications — sale, purchase, payment, daily summary.

The canonical service lives in `app.shared.telegram.service`. Every send is
settings-gated, post-commit, best-effort (never rolls back the business
transaction) and text-only — no invoice files/PDFs are ever sent.
"""

from decimal import Decimal
from datetime import datetime, timezone

import pytest

from tests.modules.pos.helpers import make_customer, make_stocked_product
from tests.utils import admin_headers

ADMIN_NAME = "System Administrator"


@pytest.fixture(autouse=True)
async def _reset_telegram_settings(db_session):
    """Remove telegram toggles before/after each test so they never leak."""
    from sqlalchemy import delete

    from app.modules.administration.models import SystemSetting

    yield
    await db_session.execute(
        delete(SystemSetting).where(SystemSetting.group_name == "telegram")
    )
    await db_session.commit()


@pytest.fixture
def captured_sends(monkeypatch):
    """Capture every Telegram broadcast at the client boundary."""
    sent: list[tuple[str, str]] = []

    async def fake_send(chat_id: str, text: str, **kwargs) -> bool:
        sent.append((chat_id, text))
        return True

    monkeypatch.setattr("app.shared.telegram.client.send_message", fake_send)
    # One verified recipient so broadcasts actually reach the sender.
    async def fake_recipients(session):
        return ["12345"]

    monkeypatch.setattr("app.shared.telegram.service.recipients", fake_recipients)
    return sent


async def _enable(session, key: str, value=True) -> None:
    from sqlalchemy import delete

    from app.modules.administration.models import SystemSetting

    await session.execute(delete(SystemSetting).where(SystemSetting.key == f"telegram.{key}"))
    session.add(SystemSetting(group_name="telegram", key=f"telegram.{key}", value={"v": value}))
    await session.commit()


async def _cash_sale(client, headers, product_id, *, method="CASH"):
    response = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": method,
            "amount_received": "100.00",
            "items": [{"product_id": product_id, "quantity": "2"}],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


@pytest.mark.asyncio
async def test_sale_notification_sent_after_commit(client, captured_sends, db_session):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-1", name="Notify Widget")
    await _enable(db_session, "sale_enabled")

    sale = await _cash_sale(client, headers, product["id"], method="CASH")

    assert len(captured_sends) == 1
    chat_id, text = captured_sends[0]
    assert chat_id == "12345"
    assert sale["invoice_no"] in text
    # Receipt-style card: emoji + bold title, products section, HTML parse mode.
    assert "New Checkout Completed" in text
    assert '🧾' in text and '<pre>' not in text and '├──' in text
    assert "Products:" in text
    assert "Notify Widget" in text
    # No invoice files/PDFs — text only.
    assert ".pdf" not in text.lower()


@pytest.mark.asyncio
async def test_sale_notification_disabled_by_default(client, captured_sends):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-2", name="Quiet Widget")

    await _cash_sale(client, headers, product["id"], method="CASH")

    assert captured_sends == []


@pytest.mark.asyncio
async def test_sale_notification_toggle_respected(client, captured_sends, db_session):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-3", name="Toggled Widget")
    await _enable(db_session, "sale_enabled", False)

    await _cash_sale(client, headers, product["id"])
    assert captured_sends == []


@pytest.mark.asyncio
async def test_khr_sale_notification_keeps_currency(client, captured_sends, db_session):
    """KHR sale notification shows the currency + rate, never mixed with USD."""
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-K", name="KHR Widget")
    await _enable(db_session, "sale_enabled")

    response = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "100000",
            "currency": "KHR",
            "exchange_rate": "4100",
            "items": [{"product_id": product["id"], "quantity": "1"}],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text

    assert len(captured_sends) == 1
    _, text = captured_sends[0]
    # KHR amounts keep their own currency symbol — never shown as USD.
    assert "\u17db" in text
    assert "$" not in text


@pytest.mark.asyncio
async def test_debt_sale_notifies_with_deposit_and_debt(client, captured_sends, db_session):
    """Credit checkout sends one sale tree; collections are separate events."""
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-4", name="Debt Notify Widget")
    customer = await make_customer(client, headers, code="TG-C-1", name="TG Customer")
    await _enable(db_session, "sale_enabled")

    response = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CUSTOMER_DEBT",
            "customer_id": customer["id"],
            "amount_received": "5.00",
            "items": [{"product_id": product["id"], "quantity": "2"}],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    assert len(captured_sends) == 1
    assert 'Paid: $5.00' in captured_sends[0][1]
    assert 'Debt: $15.00' in captured_sends[0][1]


@pytest.mark.asyncio
async def test_purchase_notification_sent(client, captured_sends, db_session):
    """Stock In notification is settings-gated and post-commit."""
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-5", name="Purchase Widget")
    await _enable(db_session, "purchase_enabled")
    captured_sends.clear()  # make_stocked_product itself performs a stock-in

    response = await client.post(
        "/api/v1/stock/in",
        json={
            "items": [
                {
                    "product_id": product["id"],
                    "quantity": "5",
                    "unit_cost": "2.00",
                    "line_total": "10.00",
                }
            ],
            "paid_amount": "10.00",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    document_no = response.json()["data"]["document_no"]

    assert len(captured_sends) == 1
    _, text = captured_sends[0]
    assert "Stock In Received" in text
    assert document_no in text
    assert "Purchase Widget" in text


@pytest.mark.asyncio
async def test_debt_payment_notification_sent(client, captured_sends, db_session):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-6", name="Debt Pay Widget")
    customer = await make_customer(client, headers, code="TG-C-2", name="TG Payer")
    await _enable(db_session, "sale_enabled")

    sale = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CUSTOMER_DEBT",
            "customer_id": customer["id"],
            "amount_received": "5.00",
            "items": [{"product_id": product["id"], "quantity": "2"}],
        },
        headers=headers,
    )
    assert sale.status_code == 201, sale.text
    assert len(captured_sends) == 1  # credit checkout has its own sale tree
    captured_sends.clear()
    debt_sale = sale.json()["data"]

    debts = await client.get(f"/api/v1/customers/{customer['id']}/debts", headers=headers)
    debt = debts.json()["data"][0]

    payment = await client.post(
        f"/api/v1/customers/{customer['id']}/debts/{debt['id']}/payments",
        json={"amount": "7.00", "payment_method": "BANK_QR"},
        headers=headers,
    )
    assert payment.status_code == 201, payment.text

    assert len(captured_sends) == 1
    _, text = captured_sends[0]
    assert debt_sale["invoice_no"] in text
    assert "Debt Payment" in text
    assert "CDP-" in text


@pytest.mark.asyncio
async def test_sale_commits_even_when_telegram_down(client, monkeypatch, db_session):
    """Telegram failure NEVER rolls back the committed sale."""
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-7", name="Resilient Widget")
    await _enable(db_session, "sale_enabled")

    async def broken_send(chat_id: str, text: str) -> bool:
        raise RuntimeError("telegram down")

    monkeypatch.setattr("app.shared.telegram.client.send_message", broken_send)

    sale = await _cash_sale(client, headers, product["id"], method="CASH")

    detail = await client.get(f"/api/v1/pos/sales/{sale['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["payment_status"] == "PAID"


# ------------------------------------------------------------------ summaries


@pytest.mark.asyncio
async def test_daily_summary_totals_never_mix_currencies(client, captured_sends, db_session):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku="TG-S1", name="Summary Widget")
    customer = await make_customer(client, headers, code="TG-S-C", name="Summary Customer")

    # One USD cash sale and one KHR debt sale on "today".
    usd = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CASH",
            "amount_received": "30.00",
            "items": [{"product_id": product["id"], "quantity": "3"}],
        },
        headers=headers,
    )
    assert usd.status_code == 201, usd.text
    khr = await client.post(
        "/api/v1/pos/sales",
        json={
            "payment_method": "CUSTOMER_DEBT",
            "customer_id": customer["id"],
            "currency": "KHR",
            "exchange_rate": "4100",
            "amount_received": "0",
            "items": [{"product_id": product["id"], "quantity": "1"}],
        },
        headers=headers,
    )
    assert khr.status_code == 201, khr.text

    from app.core.database import SessionFactory
    from app.shared.telegram.service import daily_summary_totals

    async with SessionFactory() as session:
        summary = await daily_summary_totals(session, day=datetime.now(timezone.utc).date())

    assert summary["sales"]["USD"]["count"] >= 1
    assert Decimal(summary["sales"]["USD"]["total"]) >= Decimal("15.00")
    assert summary["sales"]["KHR"]["count"] >= 1
    assert summary["customer_debt_total"]  # KHR debt recorded separately
    # The summary dict keeps per-currency buckets; no combined USD+KHR field exists.
    assert "total" not in summary["sales"]


@pytest.mark.asyncio
async def test_daily_summary_format_separates_currencies():
    from app.shared.telegram.service import format_daily_summary_text

    text = format_daily_summary_text(
        {
            "day": "2026-09-10",
            "sales": {
                "USD": {"count": 3, "total": "45.00"},
                "KHR": {"count": 2, "total": "82000.00"},
            },
            "purchases": {"USD": {"count": 1, "total": "100.00"}},
            "customer_debt_total": "12.00",
            "supplier_debt_total": "0.00",
            "out_of_stock_count": 1,
        }
    )
    assert "Daily Summary" in text
    assert "Sales: 5" in text
    assert "USD: $45.00" in text
    assert "KHR: ៛82000.00" in text
    assert "Purchases: 1" in text
    assert "USD: $100.00" in text
    assert "Customer debt outstanding" in text and "USD: $12.00" in text
    assert "Out-of-stock products: 1" in text
    # Never a blind USD+KHR sum.
    assert "82045" not in text


@pytest.mark.asyncio
async def test_daily_summary_send_gated_and_delivered(client, captured_sends, db_session, monkeypatch):
    from app.core.config import settings as app_settings

    from app.core.database import SessionFactory
    from app.shared.telegram.service import send_daily_summary

    monkeypatch.setattr(app_settings, "telegram_bot_token", "test-token")
    monkeypatch.setattr(app_settings, "telegram_enabled", True)

    async with SessionFactory() as session:
        result = await send_daily_summary(session, day=datetime.now(timezone.utc).date())
    assert result == {"enabled": False, "sent": 0}

    await _enable(db_session, "daily_summary_enabled")
    async with SessionFactory() as session:
        result = await send_daily_summary(session, day=datetime.now(timezone.utc).date())
    assert result["enabled"] is True
    assert result["sent"] == 1
    assert "Daily Summary" in captured_sends[0][1]


@pytest.mark.asyncio
async def test_test_notification_endpoint(client, captured_sends, db_session, monkeypatch):
    headers = await admin_headers(client)

    # Disabled by default → soft "enabled: False" result, nothing sent.
    response = await client.post("/api/v1/admin/settings/telegram-test", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["enabled"] is False
    assert captured_sends == []

    from app.core.config import settings as app_settings

    monkeypatch.setattr(app_settings, "telegram_bot_token", "test-token")
    monkeypatch.setattr(app_settings, "telegram_enabled", True)

    await _enable(db_session, "enabled")
    response = await client.post("/api/v1/admin/settings/telegram-test", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["enabled"] is True
    assert data["sent"] == 1
    assert "Test Notification" in captured_sends[0][1]


# ------------------------------------------------------------------ formatters


def test_sale_formatter_renders_fields_in_app_timezone():
    from app.shared.telegram.service import format_sale_text

    text = format_sale_text(
        {
            "invoice_no": "INV-000001",
            "occurred_at": "2026-09-04T12:00:00+00:00",
            "customer": "Dara",
            "currency": "USD",
            "exchange_rate": "1",
            "item_count": 3,
            "subtotal": "30.00",
            "delivery_price": "0.00",
            "total": "30.00",
            "paid": "30.00",
            "payment_method": "CASH",
            "debt": "0.00",
            "cashier": "Sok",
        },
        timezone_name="Asia/Phnom_Penh",
    )
    assert "New Checkout Completed" in text
    assert "Invoice ID: INV-000001" in text
    assert "Date: 2026-09-04 19:00:00" in text  # UTC+07 conversion
    assert "Customer: Dara" in text
    assert "Total: $30.00" in text and '│   ├──' in text
    assert "Paid: $30.00" in text
    assert "Payment: Cash" in text
    assert "By: Sok" in text


def test_purchase_formatter_renders_fields():
    from app.shared.telegram.service import format_purchase_text

    text = format_purchase_text(
        {
            "document_no": "STI-000001",
            "occurred_at": "2026-09-04T03:00:00+00:00",
            "supplier": "Angkor Wholesale",
            "currency": "KHR",
            "exchange_rate": "4100",
            "item_count": 4,
            "subtotal": "410000.00",
            "tax": "0.00",
            "total": "410000.00",
            "paid": "410000.00",
            "debt": "0.00",
            "user": "Sok",
        },
        timezone_name="Asia/Phnom_Penh",
    )
    assert "Stock In Received" in text
    assert "Document: STI-000001" in text
    assert "Supplier: Angkor Wholesale" in text
    assert "Total: \u17db410000.00" in text and '<pre>' not in text
    assert "By: Sok" in text


def test_formatters_render_khmer_labels_and_products():
    """The Settings notification language switches every card to Khmer."""
    from app.shared.telegram.service import format_sale_text

    text = format_sale_text(
        {
            "invoice_no": "INV-000009",
            "occurred_at": "2026-09-04T12:00:00+00:00",
            "customer": None,
            "currency": "USD",
            "subtotal": "10.00",
            "delivery_price": "0.00",
            "total": "10.00",
            "paid": "10.00",
            "payment_method": "CASH",
            "debt": "0.00",
            "cashier": "Sok",
            "items": [
                {"name": "Paracetamol", "quantity": "2.0000", "unit_price": "5.00", "line_total": "10.00"}
            ],
        },
        lang="km",
    )
    # Title, walk-in label and Products heading are in Khmer.
    assert "\u1780\u17b6\u179a\u179b\u1780\u17cb\u1794\u17b6\u1793\u179f\u1798\u17d2\u179a\u17c1\u1785" in text
    assert "\u17a2\u178f\u17b7\u1790\u17b7\u1787\u1793\u1791\u17bc\u1791\u17c5" in text
    assert "\u1791\u17c6\u1793\u17b7\u1789:" in text
    # Decimals are trimmed in product rows.
    assert "Paracetamol 2 @ $5.00 = $10.00" in text


async def test_daily_summary_local_leap_day_confirmed_purchases_and_currency_debts(client, db_session, monkeypatch):
    from datetime import date
    from app.shared.telegram import service as notifications

    original_setting = notifications.get_setting_value

    async def local_setting(session, group, key, default=None):
        if (group, key) == ('system', 'timezone'):
            return 'Asia/Phnom_Penh'
        return await original_setting(session, group, key, default)

    monkeypatch.setattr(notifications, 'get_setting_value', local_setting)
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku='TG-LEAP', name='Local day product', qty='20')
    customer = await make_customer(client, headers, code='TG-LEAP-C', name='Local day customer')
    supplier = (await client.post('/api/v1/suppliers', headers=headers, json={'name': 'Local day supplier'})).json()['data']
    day = date(2032, 2, 29)
    baseline = await notifications.daily_summary_totals(db_session, day=day)
    for stamp, currency, method in (
        ('2032-02-28T16:59:59Z', 'USD', 'CASH'),
        ('2032-02-28T17:00:00Z', 'USD', 'CUSTOMER_DEBT'),
        ('2032-02-29T16:59:59Z', 'KHR', 'CUSTOMER_DEBT'),
        ('2032-02-29T17:00:00Z', 'USD', 'CASH'),
    ):
        response = await client.post('/api/v1/pos/sales', headers=headers, json={
            'sale_date': stamp, 'customer_id': customer['id'], 'payment_method': method,
            'currency': currency, 'exchange_rate': '4100' if currency == 'KHR' else '1',
            'amount_received': '0' if method == 'CUSTOMER_DEBT' else '10',
            'items': [{'product_id': product['id'], 'quantity': '1'}],
        })
        assert response.status_code == 201, response.text
    for currency, quantity, cost in (('USD', '2', '3'), ('KHR', '1', '12300')):
        response = await client.post('/api/v1/stock/in', headers=headers, json={
            'transaction_date': '2032-02-28T17:00:00Z', 'supplier_id': supplier['id'], 'paid_amount': '0',
            'currency': currency, 'exchange_rate': '4100' if currency == 'KHR' else '1',
            'items': [{'product_id': product['id'], 'quantity': quantity, 'unit_cost': cost}],
        })
        assert response.status_code == 201, response.text
    draft = await client.post('/api/v1/stock/in/drafts', headers=headers, json={
        'transaction_date': '2032-02-28T17:00:00Z', 'supplier_id': supplier['id'],
        'items': [{'product_id': product['id'], 'quantity': '1', 'unit_cost': '100'}],
    })
    assert draft.status_code == 201, draft.text
    summary = await notifications.daily_summary_totals(db_session, day=day)
    assert summary['sales'] == {'USD': {'count': 1, 'total': '10.00'}, 'KHR': {'count': 1, 'total': '41000.00'}}
    assert summary['purchases'] == {'USD': {'count': 1, 'total': '6.00'}, 'KHR': {'count': 1, 'total': '12300.00'}}
    for key, expected in (('customer_debt_by_currency', {'USD': 10, 'KHR': 41000}),
                          ('supplier_debt_by_currency', {'USD': 6, 'KHR': 12300})):
        for currency, amount in expected.items():
            assert Decimal(summary[key].get(currency, '0')) - Decimal(baseline[key].get(currency, '0')) == amount


async def test_purchase_draft_confirmation_notifies_once_on_replay(client, captured_sends, db_session):
    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku='TG-DRAFT', name='Draft notification product')
    await _enable(db_session, 'purchase_enabled')
    draft = await client.post('/api/v1/stock/in/drafts', headers=headers, json={
        'paid_amount': '4', 'items': [{'product_id': product['id'], 'quantity': '2', 'unit_cost': '2'}],
    })
    assert draft.status_code == 201, draft.text
    assert captured_sends == []
    path = f"/api/v1/stock/in/{draft.json()['data']['id']}/confirm"
    for _ in range(2):
        response = await client.post(path, headers=headers, json={})
        assert response.status_code == 200, response.text
    assert len(captured_sends) == 1
    assert 'Stock In Received' in captured_sends[0][1] and '├──' in captured_sends[0][1]


@pytest.mark.parametrize('kind', ['sale', 'purchase'])
async def test_notification_is_not_resent_for_idempotent_post_retry(client, captured_sends, db_session, kind):
    from uuid import uuid4

    headers = await admin_headers(client)
    product = await make_stocked_product(client, headers, sku=f'TG-REPLAY-{kind}', name='Replay notification product')
    await _enable(db_session, 'sale_enabled' if kind == 'sale' else 'purchase_enabled')
    payload = {'idempotency_key': uuid4().hex, 'items': [{'product_id': product['id'], 'quantity': '1'}]}
    if kind == 'sale':
        path = '/api/v1/pos/sales'
        payload.update(payment_method='CASH', amount_received='10')
    else:
        path = '/api/v1/stock/in'
        payload['paid_amount'] = '2'
        payload['items'][0]['unit_cost'] = '2'
    first = await client.post(path, headers=headers, json=payload)
    second = await client.post(path, headers=headers, json=payload)
    assert first.status_code == second.status_code == 201
    assert first.json()['data']['id'] == second.json()['data']['id']
    assert len(captured_sends) == 1


@pytest.mark.parametrize('invalid', ['25:00', '12:99', '7:30', '', 'tomorrow'])
async def test_daily_summary_setting_rejects_invalid_clock_time(client, invalid):
    headers = await admin_headers(client)
    response = await client.patch('/api/v1/admin/settings', headers=headers, json={
        'values': {'telegram': {'daily_summary_time': invalid}},
    })
    assert response.status_code == 422, response.text
    assert 'telegram.daily_summary_time' in response.json()['detail']['field_errors']


async def test_reset_switch_prevents_delivery_and_enabled_reset_is_private(client, db_session, monkeypatch):
    from sqlalchemy import select
    from app.modules.auth.models import User

    headers = await admin_headers(client)
    admin = await db_session.scalar(select(User).where(User.email == 'admin@gmail.com'))
    previous = admin.telegram_chat_id
    admin.telegram_chat_id = 'private-reset-chat'
    await db_session.commit()
    deliveries = []

    def capture(chat_id, code, **kwargs):
        deliveries.append(chat_id)
        return True

    monkeypatch.setattr('app.shared.telegram.queue_reset_code_delivery', capture)
    try:
        await _enable(db_session, 'enable_password_reset', False)
        response = await client.post('/api/v1/auth/forgot-password', json={'email': admin.email})
        assert response.status_code == 200 and deliveries == []
        await _enable(db_session, 'enable_password_reset', True)
        await _enable(db_session, 'chat_id', 'business-group')
        response = await client.post('/api/v1/auth/forgot-password', json={'email': admin.email})
        assert response.status_code == 200
        assert deliveries == ['private-reset-chat']
    finally:
        admin.telegram_chat_id = previous
        await db_session.commit()
