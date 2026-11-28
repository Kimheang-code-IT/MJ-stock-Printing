"""Canonical Telegram notification service (spec §3.6).

One service owns every business notification: sale
notifications, purchase (Stock In) notifications, the daily summary and the
test message. Rules:

- Every notification type is gated by a Settings toggle
  (telegram.*_enabled) read per send — changing a toggle takes effect
  immediately.
- Delivery failures NEVER raise into business flows: callers invoke this
  module after their transaction has committed, and every send swallows and
  logs errors.
- No invoice/receipt files or PDFs are ever sent — plain text only.
- Recipients are every ACTIVE user with a verified telegram_chat_id.
"""

from __future__ import annotations

import html
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.administration.service import get_setting_value
from app.modules.auth.models import User
from app.shared.telegram.tree import Branch, leaf, tree_message

logger = logging.getLogger("mj.telegram")

Sender = callable

# ------------------------------------------------------- bilingual text tables
#
# Tree notification cards (Telegram HTML). The language is the
# `telegram.notification_language` setting (English by default) so an operator
# can switch every bot message to Khmer from Settings.

_EMOJI = {
    "sale": "🧾",
    "purchase": "📥",
    "payment": "💵",
    "supplier_payment": "💸",
    "daily": "📊",
    "test": "✅",
}

_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "sale": "New Checkout Completed",
        "purchase": "Stock In Received",
        "payment": "Debt Payment Received",
        "supplier_payment": "Supplier Payment",
        "daily": "Daily Summary",
        "test": "Test Notification",
        "invoice_id": "Invoice ID",
        "document": "Document",
        "customer": "Customer",
        "supplier": "Supplier",
        "phone": "Phone",
        "payment_method": "Payment",
        "delivery": "Delivery",
        "products": "Products",
        "totals": "Totals",
        "more_items": "More items",
        "subtotal": "Subtotal",
        "delivery_fee": "Delivery Fee",
        "tax": "Tax",
        "total": "Total",
        "paid": "Paid",
        "debt": "Debt",
        "remaining": "Remaining debt",
        "date": "Date",
        "by": "By",
        "walkin": "Walk-in Customer",
        "sales": "Sales",
        "purchases": "Purchases",
        "customer_debt": "Customer debt outstanding",
        "supplier_debt": "Supplier debt outstanding",
        "out_of_stock": "Out-of-stock products",
    },
    "km": {
        "sale": "ការលក់បានសម្រេច",
        "purchase": "ទទួលស្តុកចូល",
        "payment": "ទទួលប្រាក់បង់បំណុល",
        "supplier_payment": "ការបង់ប្រាក់ទៅអ្នកផ្គត់ផ្គង់",
        "daily": "សេចក្តីសង្ខេបប្រចាំថ្ងៃ",
        "test": "សារសាកល្បង",
        "invoice_id": "លេខវិក្កយបត្រ",
        "document": "ឯកសារ",
        "customer": "អតិថិជន",
        "supplier": "អ្នកផ្គត់ផ្គង់",
        "phone": "ទូរស័ព្ទ",
        "payment_method": "ការបង់ប្រាក់",
        "delivery": "ដឹកជញ្ជូន",
        "products": "ទំនិញ",
        "totals": "ទឹកប្រាក់សរុប",
        "more_items": "ទំនិញបន្ថែម",
        "subtotal": "សរុបរង",
        "delivery_fee": "តម្លៃដឹកជញ្ជូន",
        "tax": "ពន្ធ",
        "total": "សរុប",
        "paid": "បានបង់",
        "debt": "បំណុល",
        "remaining": "បំណុលនៅសល់",
        "date": "កាលបរិច្ឆេទ",
        "by": "ដោយ",
        "walkin": "អតិថិជនទូទៅ",
        "sales": "ការលក់",
        "purchases": "ការទិញ",
        "customer_debt": "បំណុលអតិថិជននៅសល់",
        "supplier_debt": "បំណុលអ្នកផ្គត់ផ្គង់នៅសល់",
        "out_of_stock": "ទំនិញអស់ស្តុក",
    },
}

_METHOD_LABELS: dict[str, dict[str, str]] = {
    "en": {"CASH": "Cash", "BANK_QR": "Bank/QR", "CUSTOMER_DEBT": "Credit"},
    "km": {"CASH": "សាច់ប្រាក់", "BANK_QR": "ធនាគារ/QR", "CUSTOMER_DEBT": "ជំពាក់"},
}


def normalize_language(value) -> str:
    """Map any stored setting value onto a supported message language."""
    return "km" if str(value or "").strip().lower() == "km" else "en"


def _esc(value) -> str:
    """Escape dynamic text for Telegram HTML parse mode."""
    return html.escape(str(value if value is not None else ""), quote=False)


def _method_label(method, lang: str) -> str:
    raw = str(method or "").upper()
    return _METHOD_LABELS[lang].get(raw, raw or "-")


def _money(amount, currency) -> str:
    text = str(amount if amount is not None else "").strip()
    if not text:
        return "-"
    try:
        value = f"{Decimal(text):.2f}"
    except (ValueError, ArithmeticError):
        value = text
    return f"${value}" if str(currency or "USD").upper() == "USD" else f"៛{value}"


def _nonzero(value) -> bool:
    try:
        return Decimal(str(value or "0")) != 0
    except (ValueError, ArithmeticError):
        return False


def _fmt_qty(value) -> str:
    """Trim trailing zeros on a decimal quantity (2.0000 → 2)."""
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except (ValueError, ArithmeticError):
        return str(value if value is not None else "-")


def _product_branches(items, currency, label: dict) -> list[Branch]:
    """Bound detail rows so large invoices still fit Telegram's text limit."""
    items = items or []
    lines = []
    for index, item in enumerate(items[:12], start=1):
        name = str(item.get("name") or "-")[:70]
        quantity = _fmt_qty(item.get("quantity"))
        quantity_text = quantity
        price = _money(item.get("unit_price", item.get("unit_cost")), currency)
        line_total = _money(item.get("line_total"), currency)
        lines.append(Branch(f"{index}. {name} {quantity_text} @ {price} = {line_total}"))
    if len(items) > 12:
        lines.append(leaf(label['more_items'], len(items) - 12))
    return lines


async def telegram_enabled(session: AsyncSession) -> bool:
    """Master switch: settings.telegram.enabled and a saved/env bot token."""
    from app.core.config import settings as app_settings
    from app.shared.telegram.client import resolve_bot_token

    if not app_settings.telegram_enabled or not await resolve_bot_token(session):
        return False
    return bool(await get_setting_value(session, "telegram", "enabled", True))


async def recipients(session: AsyncSession) -> list[str]:
    result = await session.execute(
        select(User.telegram_chat_id).where(
            User.status == "ACTIVE",
            User.telegram_verified.is_(True),
            User.telegram_chat_id.is_not(None),
            User.telegram_chat_id != "",
        )
    )
    recipient_list = list(dict.fromkeys(str(chat_id).strip() for chat_id in result.scalars().all() if str(chat_id).strip()))
    # The Settings Telegram "Chat/Group ID" is a global fallback recipient
    # (e.g. a group chat) in addition to the verified per-user chats.
    configured = str(await get_setting_value(session, "telegram", "chat_id", "") or "").strip()
    if configured and configured not in recipient_list:
        recipient_list.append(configured)
    return recipient_list


async def _broadcast(session: AsyncSession, text: str, *, sender=None) -> int:
    """Send one text to every recipient. Returns the delivered count."""
    sender = sender or _default_sender
    delivered = 0
    for chat_id in await recipients(session):
        try:
            if await sender(chat_id, text):
                delivered += 1
        except Exception:  # noqa: BLE001 — one bad recipient must not stop the broadcast
            logger.exception("Telegram send failed for chat %s", chat_id)
    return delivered


async def _default_sender(chat_id: str, text: str) -> bool:
    from app.shared.telegram.client import send_message

    # Notification cards use Telegram HTML (bold titles, monospace codes).
    return await send_message(chat_id, text, parse_mode="HTML")


async def notification_language(session: AsyncSession) -> str:
    """Active message language from Settings (`telegram.notification_language`)."""
    value = await get_setting_value(session, "telegram", "notification_language", "en")
    return normalize_language(value)


def _local_today(session_tz: str) -> date:
    try:
        tz = ZoneInfo(session_tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    return datetime.now(tz).date()


async def notify_sale(
    session: AsyncSession,
    *,
    invoice_no: str,
    occurred_at: datetime,
    customer: str | None,
    currency: str,
    exchange_rate,
    subtotal,
    delivery_price,
    total,
    paid,
    payment_method: str,
    debt,
    cashier: str | None,
    item_count: int,
    customer_phone: str | None = None,
    items: list[dict] | None = None,
    sender=None,
) -> bool:
    """Sale notification (after commit). Never raises."""
    try:
        if not await get_setting_value(session, "telegram", "enabled", True):
            return False
        if not await get_setting_value(session, "telegram", "sale_enabled", False):
            return False
        tz_name = await get_setting_value(session, "system", "timezone", "UTC")
        text = format_sale_text(
            {
                "invoice_no": invoice_no,
                "occurred_at": occurred_at.isoformat(),
                "customer": customer,
                "customer_phone": customer_phone,
                "currency": currency,
                "exchange_rate": str(exchange_rate),
                "subtotal": str(subtotal),
                "delivery_price": str(delivery_price),
                "total": str(total),
                "paid": str(paid),
                "payment_method": payment_method,
                "debt": str(debt),
                "cashier": cashier,
                "item_count": item_count,
                "items": items or [],
            },
            timezone_name=str(tz_name or "UTC"),
            lang=await notification_language(session),
        )
        sent = await _broadcast(session, text, sender=sender)
        return sent > 0
    except Exception:
        logger.exception("Telegram sale notification failed for %s", invoice_no)
        return False


async def notify_purchase(
    session: AsyncSession,
    *,
    document_no: str,
    occurred_at: datetime,
    supplier: str | None,
    currency: str,
    exchange_rate,
    subtotal,
    tax,
    total,
    paid,
    debt,
    user: str | None,
    item_count: int,
    items: list[dict] | None = None,
    sender=None,
) -> bool:
    """Stock In (purchase) notification (after commit). Never raises."""
    try:
        if not await get_setting_value(session, "telegram", "enabled", True):
            return False
        if not await get_setting_value(session, "telegram", "purchase_enabled", False):
            return False
        tz_name = await get_setting_value(session, "system", "timezone", "UTC")
        text = format_purchase_text(
            {
                "document_no": document_no,
                "occurred_at": occurred_at.isoformat(),
                "supplier": supplier,
                "currency": currency,
                "exchange_rate": str(exchange_rate),
                "subtotal": str(subtotal),
                "tax": str(tax),
                "total": str(total),
                "paid": str(paid),
                "debt": str(debt),
                "user": user,
                "item_count": item_count,
                "items": items or [],
            },
            timezone_name=str(tz_name or "UTC"),
            lang=await notification_language(session),
        )
        sent = await _broadcast(session, text, sender=sender)
        return sent > 0
    except Exception:
        logger.exception("Telegram purchase notification failed for %s", document_no)
        return False


async def notify_payment_text(
    session: AsyncSession,
    *,
    invoice_no: str,
    payment_no: str,
    customer: str | None,
    total,
    paid,
    payment_method: str,
    remaining,
    cashier: str | None,
    currency: str = "USD",
    sender=None,
) -> bool:
    """Debt-payment text notification (after commit). Never raises.

    Gated by the sale-notification toggle: debt payments are the payment
    stream of the sale, not invoice documents (no files are ever sent)."""
    try:
        if not await get_setting_value(session, "telegram", "enabled", True):
            return False
        if not await get_setting_value(session, "telegram", "sale_enabled", False):
            return False
        tz_name = await get_setting_value(session, "system", "timezone", "UTC")
        text = format_payment_text(
            {
                "invoice_no": invoice_no,
                "payment_no": payment_no,
                "occurred_at": datetime.now(timezone.utc).isoformat(),
                "customer": customer,
                "currency": currency,
                "total": str(total),
                "paid": str(paid),
                "payment_method": payment_method,
                "remaining": str(remaining),
                "cashier": cashier,
            },
            timezone_name=str(tz_name or "UTC"),
            lang=await notification_language(session),
        )
        sent = await _broadcast(session, text, sender=sender)
        return sent > 0
    except Exception:
        logger.exception("Telegram payment notification failed for %s", invoice_no)
        return False


async def notify_supplier_payment_text(
    session: AsyncSession,
    *,
    document_no: str | None,
    payment_no: str,
    supplier: str | None,
    total,
    paid,
    payment_method: str,
    remaining,
    cashier: str | None,
    currency: str = "USD",
    sender=None,
) -> bool:
    """Supplier debt-payment text notification (after commit). Never raises.

    Supplier debts originate from Stock In, so the purchase toggle gates it."""
    try:
        if not await get_setting_value(session, "telegram", "enabled", True):
            return False
        if not await get_setting_value(session, "telegram", "purchase_enabled", False):
            return False
        tz_name = await get_setting_value(session, "system", "timezone", "UTC")
        text = format_supplier_payment_text(
            {
                "document_no": document_no,
                "payment_no": payment_no,
                "occurred_at": datetime.now(timezone.utc).isoformat(),
                "supplier": supplier,
                "currency": currency,
                "total": str(total),
                "paid": str(paid),
                "payment_method": payment_method,
                "remaining": str(remaining),
                "cashier": cashier,
            },
            timezone_name=str(tz_name or "UTC"),
            lang=await notification_language(session),
        )
        sent = await _broadcast(session, text, sender=sender)
        return sent > 0
    except Exception:
        logger.exception("Telegram supplier payment notification failed for %s", payment_no)
        return False


async def send_test_notification(session: AsyncSession, *, sender=None) -> dict:
    """Settings-driven connectivity test (Administration → Settings)."""
    if not await telegram_enabled(session):
        return {"enabled": False, "sent": 0, "recipients": 0}
    tz_name = await get_setting_value(session, "system", "timezone", "UTC")
    lang = await notification_language(session)
    label = _LABELS[lang]
    text = (
        f"{_EMOJI['test']} <b>{label['test']}</b>\n\n"
        f"Stock & POS\n"
        f"{label['date']}: {_esc(datetime.now(timezone.utc).isoformat(timespec='seconds'))}\n"
        f"Timezone: {_esc(tz_name)}"
    )
    chats = await recipients(session)
    sent = await _broadcast(session, text, sender=sender)
    return {"enabled": True, "sent": sent, "recipients": len(chats)}


# ------------------------------------------------------------------ formatters


def _stamp(raw: str, timezone_name: str) -> str:
    try:
        moment = datetime.fromisoformat(str(raw))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=ZoneInfo("UTC"))
        try:
            moment = moment.astimezone(ZoneInfo(timezone_name or "UTC"))
        except (ZoneInfoNotFoundError, ValueError):
            moment = moment.astimezone(ZoneInfo("UTC"))
        return moment.strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    except ValueError:
        return str(raw)


def format_sale_text(payload: dict, *, timezone_name: str = "UTC", lang: str = "en") -> str:
    """Tree-formatted sale snapshot, including services, deposits and debt."""
    lang = normalize_language(lang)
    label = _LABELS[lang]
    currency = payload.get("currency") or "USD"
    customer = leaf(label['customer'], payload.get('customer') or label['walkin'])
    if payload.get("customer_phone"):
        customer.children.append(leaf(label['phone'], payload['customer_phone']))
    totals = []
    if payload.get("subtotal") is not None:
        totals.append(leaf(label['subtotal'], _money(payload['subtotal'], currency)))
    if _nonzero(payload.get("delivery_price")):
        totals.append(leaf(label['delivery_fee'], _money(payload['delivery_price'], currency)))
    totals.append(leaf(label['total'], _money(payload.get('total'), currency)))
    if payload.get("paid") is not None:
        totals.append(leaf(label['paid'], _money(payload['paid'], currency)))
    totals.append(leaf(label['debt'], _money(payload.get('debt', 0), currency)))
    items = payload.get('items') or []
    branches = [leaf(label['invoice_id'], payload.get('invoice_no', '-')), customer,
                leaf(label['payment_method'], _method_label(payload.get('payment_method'), lang)),
                Branch(f"{label['products']}: {payload.get('item_count', len(items))}", _product_branches(items, currency, label)),
                Branch(label['totals'], totals),
                leaf(label['date'], _stamp(payload.get('occurred_at', ''), timezone_name))]
    if payload.get("cashier"):
        branches.append(leaf(label['by'], payload['cashier']))
    return tree_message(f"{_EMOJI['sale']} {label['sale']}", branches)


def format_purchase_text(payload: dict, *, timezone_name: str = "UTC", lang: str = "en") -> str:
    """Tree-formatted confirmed purchase snapshot."""
    lang = normalize_language(lang)
    label = _LABELS[lang]
    currency = payload.get("currency") or "USD"
    branches = [leaf(label['document'], payload.get('document_no', '-'))]
    if payload.get("supplier"):
        branches.append(leaf(label['supplier'], payload['supplier']))
    items = payload.get('items') or []
    branches.append(Branch(f"{label['products']}: {payload.get('item_count', len(items))}", _product_branches(items, currency, label)))
    totals = []
    if payload.get("subtotal") is not None:
        totals.append(leaf(label['subtotal'], _money(payload['subtotal'], currency)))
    if _nonzero(payload.get("tax")):
        totals.append(leaf(label['tax'], _money(payload['tax'], currency)))
    totals.append(leaf(label['total'], _money(payload.get('total'), currency)))
    if payload.get("paid") is not None:
        totals.append(leaf(label['paid'], _money(payload['paid'], currency)))
    totals.append(leaf(label['debt'], _money(payload.get('debt', 0), currency)))
    branches.extend([Branch(label['totals'], totals), leaf(label['date'], _stamp(payload.get('occurred_at', ''), timezone_name))])
    if payload.get("user"):
        branches.append(leaf(label['by'], payload['user']))
    return tree_message(f"{_EMOJI['purchase']} {label['purchase']}", branches)


def format_payment_text(payload: dict, *, timezone_name: str = "UTC", lang: str = "en") -> str:
    """Receipt-style HTML customer debt-payment card (text only)."""
    lang = normalize_language(lang)
    label = _LABELS[lang]
    currency = payload.get("currency") or "USD"
    lines = [f"{_EMOJI['payment']} <b>{label['payment']}</b>", ""]
    lines.append(f"{label['invoice_id']}: {_esc(payload.get('invoice_no', '-'))}")
    if payload.get("payment_no"):
        lines.append(f"{label['document']}: {_esc(payload['payment_no'])}")
    lines.append(f"{label['customer']}: {_esc(payload.get('customer') or label['walkin'])}")
    lines.append(
        f"{label['payment_method']}: {_esc(_method_label(payload.get('payment_method'), lang))}"
    )
    lines.append("")
    lines.append(f"<b>{label['paid']}: {_money(payload.get('paid'), currency)}</b>")
    if payload.get("total") is not None:
        lines.append(f"{label['total']}: {_money(payload['total'], currency)}")
    if payload.get("remaining") is not None:
        lines.append(f"{label['remaining']}: {_money(payload['remaining'], currency)}")
    lines.append("")
    lines.append(f"{label['date']}: {_esc(_stamp(payload.get('occurred_at', ''), timezone_name))}")
    if payload.get("cashier"):
        lines.append(f"{label['by']}: {_esc(payload['cashier'])}")
    return "\n".join(lines)


def format_supplier_payment_text(payload: dict, *, timezone_name: str = "UTC", lang: str = "en") -> str:
    """Receipt-style HTML supplier debt-payment card."""
    lang = normalize_language(lang)
    label = _LABELS[lang]
    currency = payload.get("currency") or "USD"
    lines = [f"{_EMOJI['supplier_payment']} <b>{label['supplier_payment']}</b>", ""]
    lines.append(f"{label['document']}: {_esc(payload.get('document_no') or '-')}")
    if payload.get("payment_no"):
        lines.append(f"{label['invoice_id']}: {_esc(payload['payment_no'])}")
    if payload.get("supplier"):
        lines.append(f"{label['supplier']}: {_esc(payload['supplier'])}")
    lines.append(
        f"{label['payment_method']}: {_esc(_method_label(payload.get('payment_method'), lang))}"
    )
    lines.append("")
    lines.append(f"<b>{label['paid']}: {_money(payload.get('paid'), currency)}</b>")
    if payload.get("total") is not None:
        lines.append(f"{label['total']}: {_money(payload['total'], currency)}")
    if payload.get("remaining") is not None:
        lines.append(f"{label['remaining']}: {_money(payload['remaining'], currency)}")
    lines.append("")
    lines.append(f"{label['date']}: {_esc(_stamp(payload.get('occurred_at', ''), timezone_name))}")
    if payload.get("cashier"):
        lines.append(f"{label['by']}: {_esc(payload['cashier'])}")
    return "\n".join(lines)


# ------------------------------------------------------------- daily summary


async def daily_summary_totals(session: AsyncSession, *, day: date | None = None) -> dict:
    """Aggregated operational numbers for one local day.

    USD and KHR totals are NEVER summed together — every amount stays in its
    document currency and the summary reports both columns separately.
    """
    from app.modules.setups.models import CustomerDebt
    from app.modules.pos.models import Sale
    from app.modules.stock.models import Product, StockBalance, StockTransaction, StockTransactionItem
    from app.modules.setups.models import SupplierDebt

    tz_name = str(await get_setting_value(session, "system", "timezone", "UTC") or "UTC")
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo('UTC')
    day = day or datetime.now(tz).date()
    # Build both midnights in local time (including DST), then query UTC.
    day_start = datetime.combine(day, datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
    day_end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)

    async def currency_totals(stmt_model, date_col, total_expr=None):
        rows = await session.execute(
            select(
                stmt_model.currency,
                func.count(),
                func.coalesce(func.sum(total_expr if total_expr is not None else stmt_model.grand_total), 0),
            )
            .where(date_col >= day_start, date_col < day_end)
            .group_by(stmt_model.currency)
        )
        out: dict[str, dict[str, object]] = {}
        for currency, count, total in rows.all():
            out[str(currency)] = {"count": int(count), "total": Decimal(total).quantize(Decimal("0.01"))}
        return out

    sales = await currency_totals(Sale, Sale.sale_date)
    # Purchase total per document = sum(item.line_total) + tax.
    items_subtotal = (
        select(
            StockTransactionItem.stock_transaction_id.label("tx_id"),
            func.coalesce(func.sum(StockTransactionItem.line_total), 0).label("subtotal"),
        )
        .group_by(StockTransactionItem.stock_transaction_id)
        .subquery()
    )
    purchase_rows = await session.execute(
        select(
            StockTransaction.currency,
            func.count(),
            func.coalesce(
                func.sum(items_subtotal.c.subtotal + StockTransaction.tax_amount),
                0,
            ),
        )
        .join(items_subtotal, items_subtotal.c.tx_id == StockTransaction.id)
        .where(
            StockTransaction.transaction_date >= day_start,
            StockTransaction.transaction_date < day_end,
            StockTransaction.transaction_type == "STOCK_IN",
            StockTransaction.status == "CONFIRMED",
        )
        .group_by(StockTransaction.currency)
    )
    purchases = {
        str(currency): {"count": int(count), "total": Decimal(total).quantize(Decimal("0.01"))}
        for currency, count, total in purchase_rows.all()
    }

    async def debt_totals(model):
        rows = await session.execute(select(model.currency, func.sum(model.remaining_amount))
                                     .where(model.remaining_amount > 0).group_by(model.currency))
        return {currency: str(Decimal(total).quantize(Decimal('0.01'))) for currency, total in rows}

    customer_debts = await debt_totals(CustomerDebt)
    supplier_debts = await debt_totals(SupplierDebt)

    out_of_stock = int(
        (
            await session.execute(
                select(func.count())
                .select_from(Product)
                .join(StockBalance, StockBalance.product_id == Product.id)
                .where(
                    Product.status == "ACTIVE",
                    StockBalance.quantity <= 0,
                )
            )
        ).scalar_one()
    )

    return {
        "day": day.isoformat(),
        "sales": {currency: {"count": row["count"], "total": str(row["total"])} for currency, row in sales.items()},
        "purchases": {currency: {"count": row["count"], "total": str(row["total"])} for currency, row in purchases.items()},
        "customer_debt_by_currency": customer_debts,
        "supplier_debt_by_currency": supplier_debts,
        # Compatibility subtotals are USD-only; never add USD and KHR.
        "customer_debt_total": customer_debts.get('USD', '0.00'),
        "supplier_debt_total": supplier_debts.get('USD', '0.00'),
        "out_of_stock_count": out_of_stock,
    }


def format_daily_summary_text(summary: dict, *, lang: str = "en") -> str:
    """Render the daily summary; USD and KHR columns are kept separate."""
    lang = normalize_language(lang)
    label = _LABELS[lang]
    branches = [leaf(label['date'], summary.get('day', ''))]
    for key in ('sales', 'purchases'):
        amounts = summary.get(key) or {}
        count = sum(int(row['count']) for row in amounts.values())
        branches.append(Branch(f'{label[key]}: {count}', [
            leaf(currency, _money(amounts.get(currency, {}).get('total', 0), currency))
            for currency in ('USD', 'KHR')
        ]))
    for key in ('customer_debt', 'supplier_debt'):
        amounts = summary.get(f'{key}_by_currency', {'USD': summary.get(f'{key}_total', 0)})
        branches.append(Branch(label[key], [leaf(currency, _money(amounts.get(currency, 0), currency))
                                           for currency in ('USD', 'KHR')]))
    branches.append(leaf(label['out_of_stock'], summary.get('out_of_stock_count', 0)))
    return tree_message(f"{_EMOJI['daily']} {label['daily']}", branches)


async def send_daily_summary(session: AsyncSession, *, sender=None, day: date | None = None) -> dict:
    """Build and broadcast the daily summary. Never raises into the scheduler."""
    try:
        if not await get_setting_value(session, "telegram", "daily_summary_enabled", False):
            return {"enabled": False, "sent": 0}
        if not await telegram_enabled(session):
            return {"enabled": False, "sent": 0}
        summary = await daily_summary_totals(session, day=day)
        text = format_daily_summary_text(summary, lang=await notification_language(session))
        sent = await _broadcast(session, text, sender=sender)
        return {"enabled": True, "sent": sent, "summary": summary}
    except Exception:
        logger.exception("Telegram daily summary failed")
        return {"enabled": False, "sent": 0, "error": True}
