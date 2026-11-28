"""SPA Settings projections over the grouped system settings catalogue.

The SPA reads two documents — App Info (`shop` identity/branding) and App Config
(general/localization/email/telegram/stock/notifications/security/system) — but
the backend persists a small grouped catalogue (`SETTING_GROUPS`). This module
assembles the SPA shapes from the catalogue and maps writes back onto the
approved groups so auditing, masking and the secret rules stay unchanged.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select, update

from app.modules.accounting.models import AccountingPeriod
from app.modules.administration.service import SETTING_GROUPS, AdministrationService
from app.modules.pos.models import (
    Payment,
    Sale,
    SaleItem,
    SaleReturn,
    SaleReturnItem,
)
from app.modules.reports.models import Expense
from app.modules.setups.models import (
    Brand,
    Category,
    Customer,
    CustomerDebt,
    ProductUomPrice,
    Supplier,
    SupplierDebt,
    UnitOfMeasure,
)
from app.modules.stock.models import (
    Product,
    PurchaseReturn,
    PurchaseReturnItem,
    StockBalance,
    StockMovement,
    StockTransaction,
    StockTransactionItem,
)
from app.shared.audit.models import AuditLog
from app.shared.audit.service import record_audit
from app.shared.documents import allocate_document_number, ensure_default_sequences
from app.shared.documents.models import DocumentSequence

_MASK = "********"
_DEFAULT_SHOP_NAME = "MJ Printing"

# Document rows deleted by both maintenance actions. Children come before
# parents so RESTRICT foreign keys never block the delete:
#   * sale returns reference sale items (RESTRICT) and sales (RESTRICT);
#   * customer debts reference sales (RESTRICT);
#   * supplier debts and purchase returns reference stock transactions
#     (RESTRICT); purchase return items reference stock transaction items
#     (RESTRICT).
# Stock movements and stock balances are deliberately NOT here: they are the
# inventory ledger that keeps Stock In / Stock Out / Damage / Opening Stock
# totals on the product list.
_TRANSACTION_MODELS = (
    SaleReturnItem,
    SaleReturn,
    Payment,
    CustomerDebt,
    SaleItem,
    Sale,
    Expense,
    PurchaseReturnItem,
    PurchaseReturn,
    SupplierDebt,
    StockTransactionItem,
    StockTransaction,
)

# Everything a factory reset clears (users, roles, permissions, settings and
# document sequence rows are kept).
_RESET_MODELS = _TRANSACTION_MODELS + (
    StockMovement,
    StockBalance,
    ProductUomPrice,
    Product,
    Customer,
    Supplier,
    Category,
    Brand,
    UnitOfMeasure,
    AccountingPeriod,
    AuditLog,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bool(value: Any, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _str(value: Any, default: str = "") -> str:
    return value if isinstance(value, str) else default


# --------------------------------------------------------------- App Info


def build_app_info(groups: dict[str, dict[str, object]]) -> dict:
    shop = groups.get("shop", {})
    name = _str(shop.get("shop_name"), _DEFAULT_SHOP_NAME) or _DEFAULT_SHOP_NAME
    logo = _str(shop.get("logo"))
    branding: dict[str, Any] = {"primaryColor": "#057351", "secondaryColor": "#1f2937"}
    if logo:
        branding["mainLogoUrl"] = logo
    return {
        "applicationName": name,
        "shortName": name,
        "businessName": name,
        "description": _str(shop.get("description")),
        "supportEmail": _str(shop.get("email")),
        "supportPhone": _str(shop.get("phone")),
        "website": "",
        "address": _str(shop.get("address")),
        "branding": branding,
        "footer": {"copyrightText": f"\u00a9 {name}. All rights reserved."},
        "updatedAt": _now(),
    }


async def get_app_info(service: AdministrationService) -> dict:
    return build_app_info(await service.get_settings())


async def update_app_info(
    service: AdministrationService, payload: dict, *, actor: Any
) -> dict:
    shop: dict[str, object] = {}
    field_map = {
        "applicationName": "shop_name",
        "businessName": "shop_name",
        "shortName": "shop_name",
        "supportEmail": "email",
        "supportPhone": "phone",
        "address": "address",
        "description": "description",
    }
    for source, target in field_map.items():
        value = payload.get(source)
        if isinstance(value, str):
            shop[target] = value
    branding = payload.get("branding")
    if isinstance(branding, dict) and "mainLogoUrl" in branding:
        shop["logo"] = _str(branding.get("mainLogoUrl"))
    if shop:
        await service.update_settings({"shop": shop}, actor=actor)
    return build_app_info(await service.get_settings())


async def reset_app_info(service: AdministrationService, *, actor: Any) -> dict:
    defaults = {key: value for key, value in SETTING_GROUPS["shop"].items()}
    await service.update_settings({"shop": defaults}, actor=actor)
    return build_app_info(await service.get_settings())


async def clear_transactions(service: AdministrationService, *, actor: Any) -> dict:
    """Delete sales, purchases and finance history; keep inventory + master data.

    Removes sales, sale returns, purchase documents, purchase returns,
    payments, customer/supplier debts and operating expenses. Master data
    (products, customers, suppliers, categories, brands, UOMs), settings,
    audit logs, document sequences, stock movements and stock balances are
    kept, so the Inventory page still shows Stock In / Stock Out / Damage /
    Opening Stock totals.
    """
    session = service.session
    for model in _TRANSACTION_MODELS:
        await session.execute(delete(model))
    await record_audit(
        session,
        action="transactions_cleared",
        module="administration",
        user_id=actor.id,
        entity_type="system",
        entity_id=actor.id,
        new_values={"scope": "sales_purchases_finance", "inventory_kept": True},
    )
    await session.commit()
    return {
        "cleared": True,
        "message": "Sales, purchase and finance transactions cleared",
    }


async def reset_all_data(service: AdministrationService, *, actor: Any) -> dict:
    """Factory reset: clear all business data, keep users/roles/settings.

    Deletes products, master data, every transaction (sales, purchases,
    returns, payments, debts, expenses), stock movements/balances, accounting
    periods and audit history. Users, roles, permissions, system settings,
    document sequence rows (counters reset to 1) and local backup files are
    kept. The Walk-in Customer and default UOM catalog are re-created so POS
    and product entry keep working immediately.
    """
    session = service.session
    for model in _RESET_MODELS:
        await session.execute(delete(model))

    # Keep the sequence definitions (administration data) but start numbering
    # from 1 again; ensure_default_sequences self-heals any missing rows.
    await session.execute(update(DocumentSequence).values(next_number=1))
    await ensure_default_sequences(session)

    # Bootstrap master data the app needs to function on an empty database.
    from app.modules.setups.service import seed_default_uoms

    await seed_default_uoms(session)
    walk_in = await session.scalar(select(Customer).where(Customer.is_walk_in.is_(True)))
    if walk_in is None:
        session.add(
            Customer(
                code=await allocate_document_number(session, "CUSTOMER"),
                name="Walk-in Customer",
                is_walk_in=True,
            )
        )
        await session.flush()

    await record_audit(
        session,
        action="data_reset",
        module="administration",
        user_id=actor.id,
        entity_type="system",
        entity_id=actor.id,
        new_values={"scope": "all_business_data", "kept": ["users", "roles", "settings", "backups"]},
    )
    await session.commit()
    return {
        "cleared": True,
        "requiresReauth": True,
        "message": "All business data reset. Users, roles, settings and backups were kept.",
    }


# ------------------------------------------------------------- App Config


def _localization(groups: dict[str, dict[str, object]]) -> dict:
    system = groups.get("system", {})
    currency = groups.get("currency", {})
    return {
        "defaultLanguage": "km" if _str(system.get("language"), "en") == "km" else "en",
        "availableLanguages": ["en", "km"],
        "timezone": _str(system.get("timezone"), "Asia/Phnom_Penh") or "Asia/Phnom_Penh",
        "dateFormat": _str(system.get("date_format"), "YYYY-MM-DD") or "YYYY-MM-DD",
        "timeFormat": _str(system.get("time_format"), "HH:mm") or "HH:mm",
        "firstDayOfWeek": _int(system.get("first_day_of_week"), 1),
        "numberFormat": _str(system.get("number_format"), "1,234.56") or "1,234.56",
        "currency": _str(currency.get("code"), "USD") or "USD",
        "locale": _str(system.get("display_locale"), "en-US") or "en-US",
    }


def _telegram(
    groups: dict[str, dict[str, object]], *, shop_name: str, environment_token_configured: bool
) -> dict:
    telegram = groups.get("telegram", {})
    language = _str(telegram.get("notification_language"), "en")
    token_configured = bool(_str(telegram.get("bot_token"))) or environment_token_configured
    return {
        "enabled": _bool(telegram.get("enabled")),
        "botDisplayName": shop_name,
        "botToken": _MASK if token_configured else "",
        "chatId": _str(telegram.get("chat_id")),
        "messageLanguage": "km" if language == "km" else "en",
        "passwordResetEnabled": _bool(telegram.get("enable_password_reset")),
        "paymentInvoiceNotifyEnabled": _bool(telegram.get("payment_invoice_notify_enabled")),
        "stockInquiryEnabled": _bool(telegram.get("stock_inquiry_enabled")),
        "saleNotificationsEnabled": _bool(telegram.get("sale_enabled")),
        "purchaseNotificationsEnabled": _bool(telegram.get("purchase_enabled")),
        "dailySummaryEnabled": _bool(telegram.get("daily_summary_enabled")),
        "dailySummaryTime": _str(telegram.get("daily_summary_time"), "07:00") or "07:00",
        "connectionStatus": "disabled",
    }


def _stock(groups: dict[str, dict[str, object]]) -> dict:
    stock = groups.get("stock", {})
    return {
        "lowStockLevel": _int(stock.get("low_stock_level"), 5),
    }


def _backup(groups: dict[str, dict[str, object]], latest_job: dict | None = None) -> dict:
    backup = groups.get("backup", {})
    interval = _int(backup.get("interval_hours"), 24)
    if interval not in (1, 3, 6, 12, 24):
        interval = 24
    has_key = bool(_str(backup.get("service_account_json")))
    spreadsheet_id = _str(backup.get("spreadsheet_id"))
    job = latest_job or {}
    return {
        "enabled": _bool(backup.get("enabled")),
        "intervalHours": interval,
        "spreadsheetId": spreadsheet_id,
        "serviceAccountJson": _MASK if has_key else "",
        "configured": bool(has_key and spreadsheet_id),
        "lastRunAt": _str(job.get("finished_at") or job.get("started_at")),
        "lastStatus": _str(job.get("status")),
        "lastMessage": _str(job.get("error_message")),
    }


def _security(groups: dict[str, dict[str, object]]) -> dict:
    sec = groups.get("security", {})
    exts = sec.get("allowed_upload_extensions")
    if not isinstance(exts, list) or not exts:
        exts = ["jpg", "jpeg", "png", "webp", "gif"]
    return {
        "sessionTimeoutMinutes": 120,
        "maxLoginAttempts": _int(sec.get("max_login_attempts"), 5),
        "accountLockMinutes": _int(sec.get("account_lock_minutes"), 15),
        "passwordExpiryDays": _int(sec.get("password_expiry_days"), 180),
        "requirePasswordChange": _bool(sec.get("require_password_change")),
        "allowedUploadExtensions": [str(ext) for ext in exts],
        "auditRetentionDays": _int(sec.get("audit_retention_days"), 365),
        "passwordResetChannel": _str(sec.get("password_reset_channel"), "telegram") or "telegram",
        "passwordResetCodeExpiryMinutes": _int(sec.get("password_reset_code_expiry_minutes"), 10),
        "jwtAccessTokenMinutes": 30,
        "jwtRefreshTokenDays": _int(sec.get("jwt_refresh_token_days"), 14),
        "frontendOnly": False,
    }


def build_app_config(
    groups: dict[str, dict[str, object]],
    *,
    environment: str = "development",
    environment_token_configured: bool = False,
    backup_job: dict | None = None,
) -> dict:
    shop = groups.get("shop", {})
    shop_name = _str(shop.get("shop_name"), _DEFAULT_SHOP_NAME) or _DEFAULT_SHOP_NAME
    env = environment if environment in {"development", "staging", "production"} else "development"
    return {
        "general": {
            "defaultLandingPage": "/",
            "defaultPageSize": 20,
            "defaultRecordView": "table",
            "enableComments": False,
            "enableSharing": False,
            "enableExport": True,
            "maxUploadSizeMb": 10,
        },
        "localization": _localization(groups),
        "email": {
            "enabled": False,
            "smtpHost": "",
            "smtpPort": 587,
            "username": "",
            "password": "",
            "encryption": "tls",
            "fromName": shop_name,
            "fromEmail": "",
            "timeoutSeconds": 15,
            "connectionStatus": "disabled",
        },
        "telegram": _telegram(
            groups,
            shop_name=shop_name,
            environment_token_configured=environment_token_configured,
        ),
        "stock": _stock(groups),
        "backup": _backup(groups, backup_job),
        "notifications": {
            "inAppEnabled": True,
            "emailEnabled": False,
            "telegramEnabled": False,
            "deliveryRetries": 3,
            "quietHoursEnabled": False,
            "language": "en",
            "rules": [],
        },
        "security": _security(groups),
        "system": {
            "maintenanceMode": False,
            "readOnlyMode": False,
            "paginationDefault": 20,
            "configurationVersion": "1.0.0",
            "environment": env,
            "cacheStatus": "healthy",
            "backgroundJobStatus": "unknown",
        },
        "updatedAt": _now(),
    }


def app_config_to_groups(payload: dict) -> dict[str, dict[str, object]]:
    """Map a partial App Config body onto known settings groups (unknown keys dropped)."""
    groups: dict[str, dict[str, object]] = {}

    stock = payload.get("stock")
    if isinstance(stock, dict):
        group: dict[str, object] = {}
        if "lowStockLevel" in stock:
            group["low_stock_level"] = _int(stock.get("lowStockLevel"), 5)
        if group:
            groups["stock"] = group

    backup = payload.get("backup")
    if isinstance(backup, dict):
        group = {}
        if "enabled" in backup:
            group["enabled"] = _bool(backup.get("enabled"))
        if "intervalHours" in backup:
            interval = _int(backup.get("intervalHours"), 24)
            if interval in (1, 3, 6, 12, 24):
                group["interval_hours"] = interval
        if "spreadsheetId" in backup:
            group["spreadsheet_id"] = _str(backup.get("spreadsheetId")).strip()
        if "serviceAccountJson" in backup:
            key = _str(backup.get("serviceAccountJson")).strip()
            if key != _MASK:
                group["service_account_json"] = key
        if group:
            groups["backup"] = group

    telegram = payload.get("telegram")
    if isinstance(telegram, dict):
        group = groups.setdefault("telegram", {})
        if "enabled" in telegram:
            group["enabled"] = _bool(telegram.get("enabled"))
        if "botToken" in telegram:
            token = _str(telegram.get("botToken")).strip()
            if token != _MASK:
                group["bot_token"] = token
        if "chatId" in telegram:
            group["chat_id"] = _str(telegram.get("chatId")).strip()
        if "passwordResetEnabled" in telegram:
            group["enable_password_reset"] = _bool(telegram.get("passwordResetEnabled"))
        if "paymentInvoiceNotifyEnabled" in telegram:
            group["payment_invoice_notify_enabled"] = _bool(
                telegram.get("paymentInvoiceNotifyEnabled")
            )
        if "stockInquiryEnabled" in telegram:
            group["stock_inquiry_enabled"] = _bool(telegram.get("stockInquiryEnabled"))
        if "saleNotificationsEnabled" in telegram:
            group["sale_enabled"] = _bool(telegram.get("saleNotificationsEnabled"))
        if "purchaseNotificationsEnabled" in telegram:
            group["purchase_enabled"] = _bool(telegram.get("purchaseNotificationsEnabled"))
        if "dailySummaryEnabled" in telegram:
            group["daily_summary_enabled"] = _bool(telegram.get("dailySummaryEnabled"))
        time_value = telegram.get("dailySummaryTime")
        if isinstance(time_value, str) and time_value.strip():
            group["daily_summary_time"] = time_value.strip()
        language = telegram.get("messageLanguage")
        if language in {"en", "km"}:
            group["notification_language"] = language

    localization = payload.get("localization")
    if isinstance(localization, dict):
        system = groups.setdefault("system", {})
        if localization.get("defaultLanguage") in {"en", "km"}:
            system["language"] = localization["defaultLanguage"]
        timezone_value = localization.get("timezone")
        if isinstance(timezone_value, str) and timezone_value:
            system["timezone"] = timezone_value
        date_format = localization.get("dateFormat")
        if isinstance(date_format, str) and date_format:
            system["date_format"] = date_format
        time_format = localization.get("timeFormat")
        if isinstance(time_format, str) and time_format:
            system["time_format"] = time_format
        if "firstDayOfWeek" in localization:
            system["first_day_of_week"] = _int(localization.get("firstDayOfWeek"), 1)
        number_format = localization.get("numberFormat")
        if isinstance(number_format, str) and number_format:
            system["number_format"] = number_format
        display_locale = localization.get("locale")
        if isinstance(display_locale, str) and display_locale:
            system["display_locale"] = display_locale
        currency = localization.get("currency")
        if isinstance(currency, str) and currency:
            groups.setdefault("currency", {})["code"] = currency

    security = payload.get("security")
    if isinstance(security, dict):
        sec = groups.setdefault("security", {})
        if "maxLoginAttempts" in security:
            sec["max_login_attempts"] = _int(security.get("maxLoginAttempts"), 5)
        if "accountLockMinutes" in security:
            sec["account_lock_minutes"] = _int(security.get("accountLockMinutes"), 15)
        if "passwordExpiryDays" in security:
            sec["password_expiry_days"] = _int(security.get("passwordExpiryDays"), 180)
        if "auditRetentionDays" in security:
            sec["audit_retention_days"] = _int(security.get("auditRetentionDays"), 365)
        if "requirePasswordChange" in security:
            sec["require_password_change"] = _bool(security.get("requirePasswordChange"))
        if "passwordResetChannel" in security:
            sec["password_reset_channel"] = _str(security.get("passwordResetChannel"), "telegram") or "telegram"
        if "passwordResetCodeExpiryMinutes" in security:
            sec["password_reset_code_expiry_minutes"] = _int(
                security.get("passwordResetCodeExpiryMinutes"), 10
            )
        if "jwtRefreshTokenDays" in security:
            sec["jwt_refresh_token_days"] = _int(security.get("jwtRefreshTokenDays"), 14)
        exts = security.get("allowedUploadExtensions")
        if isinstance(exts, list):
            sec["allowed_upload_extensions"] = [
                str(ext).strip().lstrip(".").lower() for ext in exts if str(ext).strip()
            ]
        elif isinstance(exts, str):
            sec["allowed_upload_extensions"] = [
                ext.strip().lstrip(".").lower() for ext in exts.split(",") if ext.strip()
            ]

    return {group: values for group, values in groups.items() if values}
