import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from html import unescape

import httpx
import pytest

from app.core.config import settings
from app.core.scheduler import due_summary_day, run_daily_summary_once, seconds_until_next_scan
from app.shared.telegram.delivery import format_reset_code_text
from app.shared.telegram.service import format_sale_text


class MemoryLease:
    def __init__(self):
        self.values = {}

    async def set(self, key, value, *, nx=False, ex=None):
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    async def eval(self, script, count, key, owner, *args):
        if self.values.get(key) != owner:
            return 0
        if "'set'" in script:
            self.values[key] = 'sent'
        elif "'del'" in script:
            del self.values[key]
        return 1


@pytest.fixture
def scheduler_runtime(monkeypatch):
    values = {'telegram.enabled': True, 'telegram.daily_summary_enabled': True,
              'telegram.daily_summary_time': '07:00', 'system.timezone': 'Asia/Phnom_Penh'}
    lease = MemoryLease()
    calls = []
    deliveries = [1]

    @asynccontextmanager
    async def sessions():
        yield object()

    async def setting(session, group, key, default=None):
        return values.get(f'{group}.{key}', default)

    async def send(session, *, day):
        calls.append(day)
        await asyncio.sleep(0)
        return {'enabled': True, 'sent': deliveries.pop(0) if deliveries else 1}

    monkeypatch.setattr(settings, 'telegram_enabled', True)
    monkeypatch.setattr('app.core.database.SessionFactory', sessions)
    monkeypatch.setattr('app.core.redis.get_redis', lambda: lease)
    monkeypatch.setattr('app.modules.administration.service.get_setting_value', setting)
    monkeypatch.setattr('app.shared.telegram.service.send_daily_summary', send)
    return values, lease, calls, deliveries


def test_setting_time_uses_local_clock_previous_day_and_month_end():
    before = datetime(2026, 12, 1, 1, 29, tzinfo=timezone.utc)
    due = datetime(2026, 12, 1, 1, 30, tzinfo=timezone.utc)
    assert due_summary_day(before, '08:30', 'Asia/Phnom_Penh') is None
    assert due_summary_day(due, '08:30', 'Asia/Phnom_Penh') == date(2026, 11, 30)
    assert due_summary_day(datetime(2027, 1, 1, 3, tzinfo=timezone.utc), '07:00', 'Asia/Phnom_Penh') == date(2026, 12, 31)
    assert 1 <= seconds_until_next_scan(before) <= 60


async def test_daily_summary_concurrent_scans_restart_and_changed_time_do_not_duplicate(scheduler_runtime):
    values, lease, calls, _ = scheduler_runtime
    now = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    results = await asyncio.gather(run_daily_summary_once(now=now), run_daily_summary_once(now=now))
    assert sum(result['sent'] for result in results) == 1
    assert calls == [date(2026, 11, 30)]
    values['telegram.daily_summary_time'] = '08:30'
    assert (await run_daily_summary_once(now=now))['duplicate'] is True
    assert list(lease.values.values()) == ['sent']


async def test_daily_summary_retries_failed_delivery_and_respects_switches(scheduler_runtime):
    values, lease, calls, deliveries = scheduler_runtime
    now = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    deliveries[:] = [0, 1]
    assert (await run_daily_summary_once(now=now))['sent'] == 0
    assert lease.values == {}
    assert (await run_daily_summary_once(now=now))['sent'] == 1
    values['telegram.enabled'] = False
    assert (await run_daily_summary_once(now=now))['enabled'] is False
    assert len(calls) == 2


async def test_daily_summary_waits_until_current_setting_time(scheduler_runtime):
    values, _, calls, _ = scheduler_runtime
    values['telegram.daily_summary_time'] = '20:00'
    result = await run_daily_summary_once(now=datetime(2026, 12, 1, 10, tzinfo=timezone.utc))
    assert result['due'] is False and calls == []


def test_tree_reset_is_escaped_private_copy_and_sale_is_bounded():
    reset = format_reset_code_text('<123&>', 5, handoff_url='https://example.com/reset?x=1&y=2')
    assert '├── Code: &lt;123&amp;&gt;' in reset
    assert '└── Security:' in reset and '<pre>' not in reset and '<code>' not in reset
    assert 'href="https://example.com/reset?x=1&amp;y=2"' in reset
    sale = format_sale_text({'invoice_no': '<INV>', 'customer': '<script>\nFake branch', 'currency': 'USD',
        'items': [{'name': '<b>' * 200, 'quantity': 2, 'unit_price': 5, 'line_total': 10}] * 100,
        'subtotal': 1000, 'total': 1000, 'paid': 200, 'debt': 800})
    assert '<script>' not in sale and '&lt;INV&gt;' in sale
    assert '<pre>' not in sale and '<code>' not in sale
    assert 'More items: 88' in sale and 'Total: $1000.00' in sale
    assert len(unescape(sale)) < 4096
    assert '├── លេខកូដ:' in format_reset_code_text('123456', 10, lang='km')


async def test_telegram_http_failure_does_not_log_bot_secret(monkeypatch, caplog):
    from app.shared.telegram.client import send_message

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            raise httpx.ConnectError(f'Cannot connect to {url}')

    monkeypatch.setattr(settings, 'telegram_enabled', True)
    monkeypatch.setattr('app.shared.telegram.client.httpx.AsyncClient', Client)
    assert await send_message('test', 'message', bot_token='123:secret-test-token') is False
    assert 'secret-test-token' not in caplog.text


async def test_api_poller_starts_handlers_and_cleans_up_lease(monkeypatch):
    from app.telegram_bot import polling_loop

    stop = asyncio.Event()
    lease = MemoryLease()
    events = []

    @asynccontextmanager
    async def sessions():
        yield object()

    async def enabled(*args):
        return True

    async def token(*args):
        return 'test-token'

    class Updater:
        running = False

        async def start_polling(self, **kwargs):
            events.append('poll')
            assert kwargs['allowed_updates'] == ['message', 'callback_query']
            self.running = True
            stop.set()

        async def stop(self):
            events.append('stop_poll')
            self.running = False

    class Application:
        updater = Updater()
        running = False

        async def initialize(self):
            events.append('initialize')

        async def start(self):
            self.running = True
            events.append('start')

        async def stop(self):
            self.running = False
            events.append('stop')

        async def shutdown(self):
            events.append('shutdown')

    monkeypatch.setattr(settings, 'telegram_enabled', True)
    monkeypatch.setattr('app.core.database.SessionFactory', sessions)
    monkeypatch.setattr('app.modules.administration.service.get_setting_value', enabled)
    monkeypatch.setattr('app.shared.telegram.client.resolve_bot_token', token)
    monkeypatch.setattr('app.core.redis.get_redis', lambda: lease)
    monkeypatch.setattr('app.telegram_bot.build_application', lambda value: Application())
    await polling_loop(stop)
    assert events == ['initialize', 'start', 'poll', 'stop_poll', 'stop', 'shutdown']
    assert lease.values == {}


def test_bot_application_registers_link_and_existing_read_only_commands():
    from app.telegram_bot import build_application

    application = build_application('123456:notification-test-token')
    commands = {command for handlers in application.handlers.values() for handler in handlers
                for command in getattr(handler, 'commands', ())}
    assert {'start', 'help', 'menu', 'link'} <= commands
