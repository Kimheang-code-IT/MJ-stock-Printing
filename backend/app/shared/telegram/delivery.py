"""In-process Telegram delivery. The API sends HTTP to Telegram — no Celery worker."""

import asyncio
import logging
from html import escape

from app.core.config import settings
from app.shared.telegram.tree import leaf, tree_message

logger = logging.getLogger("mj.telegram")

_RESET_TITLES = {
    "en": "Password Reset Code",
    "km": "លេខកូដកំណត់ពាក្យសម្ងាត់ឡើងវិញ",
}
_RESET_LINKS = {
    "en": "Or reset directly:",
    "km": "ឬកំណត់ឡើងវិញដោយផ្ទាល់:",
}


def normalize_language(value) -> str:
    return "km" if str(value or "").strip().lower() == "km" else "en"


def format_reset_code_text(
    code: str, minutes: int, *, handoff_url: str | None = None, lang: str = "en"
) -> str:
    """Private reset tree; never part of a business-message broadcast."""
    language = normalize_language(lang)
    text = tree_message(f"🔐 {_RESET_TITLES[language]}", [
        leaf('Code' if language == 'en' else 'លេខកូដ', code),
        leaf('Expires in' if language == 'en' else 'ផុតកំណត់ក្នុង',
             f'{minutes} minutes' if language == 'en' else f'{minutes} នាទី'),
        leaf('Security' if language == 'en' else 'សុវត្ថិភាព',
             'Do not share this code.' if language == 'en' else 'កុំចែករំលែកលេខកូដនេះ។'),
    ])
    if handoff_url:
        text += f'\n<a href="{escape(handoff_url, quote=True)}">{_RESET_LINKS[language]}</a>'
    return text


async def _notification_language(session) -> str:
    from app.modules.administration.service import get_setting_value

    return normalize_language(
        await get_setting_value(session, "telegram", "notification_language", "en")
    )


async def password_reset_enabled(session) -> bool:
    from app.modules.administration.service import get_setting_value

    return bool(settings.telegram_enabled
                and await get_setting_value(session, 'telegram', 'enabled', True)
                and await get_setting_value(session, 'telegram', 'enable_password_reset', True))


def queue_reset_code_delivery(
    chat_id: str, code: str, *, handoff_token: str | None = None, minutes: int | None = None
) -> bool:
    """Send a password-reset code from this API process (best effort).

    Returns True when a send task was scheduled. Delivery errors must never
    leak to the HTTP caller beyond a logged failure.
    """
    if not settings.telegram_enabled:
        logger.warning("Telegram reset-code delivery skipped: Telegram is disabled")
        return False
    ttl = minutes if minutes and minutes > 0 else settings.telegram_reset_code_expire_minutes
    base = settings.frontend_base_url.rstrip("/") if settings.frontend_base_url else ""
    handoff_url = (
        f"{base}/auth/reset-password?handoff={handoff_token}"
        if handoff_token and base
        else None
    )
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.error("Telegram reset-code send skipped: no running event loop")
        return False

    async def _send() -> None:
        from app.core.database import SessionFactory
        from app.shared.telegram.client import send_message

        language = "en"
        try:
            async with SessionFactory() as session:
                if not await password_reset_enabled(session):
                    return
                language = await _notification_language(session)
        except Exception:  # noqa: BLE001 - never bypass a disabled reset setting
            logger.warning("Could not read password-reset delivery settings; delivery skipped")
            return
        text = format_reset_code_text(code, ttl, handoff_url=handoff_url, lang=language)
        ok = await send_message(str(chat_id), text, parse_mode="HTML")
        if not ok:
            logger.error("Telegram reset-code send failed for chat %s", chat_id)

    loop.create_task(_send())
    return True
