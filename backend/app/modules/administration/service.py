import logging
import re
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AccessDeniedError, ConflictError, NotFoundError, ValidationError
from app.core.permissions import (
    SUPER_ADMIN_PERMISSION,
    SUPER_ADMIN_ROLE,
    normalize_role_permissions,
    permission_catalog,
    user_has_permission,
)
from app.modules.administration.models import SystemSetting
from app.modules.administration.repository import RoleRepository, SettingsRepository, UserRepository
from app.modules.auth.models import User
from app.shared.audit.models import AuditLog
from app.shared.audit.service import record_audit
from app.shared.documents.models import DocumentSequence
from app.shared.lifecycle import assert_inactive_for_delete

logger = logging.getLogger("mj.administration")

# Settings catalog: group -> {key: default}. Secrets are masked on read.
SETTING_GROUPS: dict[str, dict[str, object]] = {
    "shop": {"shop_name": "MJ Printing", "logo": "", "phone": "", "email": "", "address": "", "description": ""},
    "currency": {"code": "USD", "symbol": "$", "decimal_places": 2},
    "pos": {
        "default_customer": "",
        "allow_negative_stock": False,
        "receipt_footer": "Thank you for your purchase!",
    },
    "stock": {
        "low_stock_level": 5,
    },
    "telegram": {
        "bot_token": "",
        "chat_id": "",
        "enabled": True,
        "enable_password_reset": True,
        "payment_invoice_notify_enabled": True,
        "verification_code_expiry": 300,
        "max_verification_attempts": 5,
        "stock_inquiry_enabled": True,
        "sale_enabled": False,
        "purchase_enabled": False,
        "daily_summary_enabled": False,
        "daily_summary_time": "07:00",
        "notification_language": "en",
    },
    "invoice": {
        "logo": "",
        "footer": "",
        "paper_size": "A4",
        "auto_print": False,
        "show_exchange_rate": False,
        # Flexible print style (no code change needed to retune the paper):
        # logo_scale = % of the tuned default logo size; row heights in mm.
        "logo_scale": 100,
        "row_height_mm": 6.5,
        "header_row_mm": 5,
    },
    "system": {
        "language": "en",
        "date_format": "YYYY-MM-DD",
        "timezone": "UTC",
        "time_format": "HH:mm",
        "first_day_of_week": 1,
        "number_format": "1,234.56",
        "display_locale": "en-US",
    },
    "security": {
        "max_login_attempts": 5,
        "account_lock_minutes": 15,
        "password_expiry_days": 180,
        "audit_retention_days": 365,
        "require_password_change": False,
        "password_reset_channel": "telegram",
        "password_reset_code_expiry_minutes": 10,
        "jwt_refresh_token_days": 14,
        "allowed_upload_extensions": ["jpg", "jpeg", "png", "webp", "gif"],
    },
    "backup": {
        "enabled": False,
        "interval_hours": 24,
        "keep_versions": 7,
    },
}

SECRET_SETTING_KEYS = frozenset({"telegram.bot_token"})
_MASK = "********"


async def get_setting_value(session: AsyncSession, group: str, key: str, default=None):
    """Read one raw setting value.

    Secret values must only be used by trusted backend code and must never be
    returned directly from an API response or written to logs.
    """
    result = await session.execute(select(SystemSetting).where(SystemSetting.key == f"{group}.{key}"))
    setting = result.scalar_one_or_none()
    if setting is None:
        return SETTING_GROUPS.get(group, {}).get(key, default)
    return setting.value.get("v", SETTING_GROUPS.get(group, {}).get(key, default))


class AdministrationService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)
        self.roles = RoleRepository(session)
        self.settings = SettingsRepository(session)

    # ------------------------------------------------------------------ users

    async def list_users(self, *, q, status, page, limit) -> tuple[list[User], int]:
        return await self.users.list(q=q, status=status, page=page, limit=limit)

    @staticmethod
    def _assert_privileged_role_allowed(actor: User, role) -> None:
        """Granting/keeping the system Administrator role requires role.update;
        user CRUD alone must not be an Administrator-takeover path."""
        if role is not None and role.name == SUPER_ADMIN_ROLE and not user_has_permission(actor, "role.update"):
            raise AccessDeniedError("Assigning the Administrator role requires role.update")

    async def create_user(self, payload, *, actor: User) -> User:
        if await self.users.get_by_email(payload.email):
            raise ConflictError("A user with this email already exists")
        role = await self.roles.get(payload.role_id)
        if role is None or role.status != "ACTIVE":
            raise ValidationError("Selected role does not exist or is inactive", field_errors={"role_id": "Invalid role"})
        self._assert_privileged_role_allowed(actor, role)

        from app.core.security import hash_password

        # A Chat ID entered by an administrator is trusted, so it is marked
        # verified and immediately eligible for notifications/reset codes.
        chat_id = (payload.telegram_chat_id or "").strip() or None
        user = User(
            full_name=payload.full_name.strip(),
            email=payload.email.lower(),
            password_hash=hash_password(payload.password),
            telegram_chat_id=chat_id,
            telegram_name=(payload.telegram_name or "").strip() or None,
            telegram_verified=bool(chat_id),
            role_id=role.id,
            status=payload.status,
        )
        self.session.add(user)
        await self.session.flush()
        await record_audit(
            self.session,
            action="user_created",
            module="administration",
            user_id=actor.id,
            entity_type="user",
            entity_id=user.id,
            new_values={"email": user.email, "role": role.name, "status": user.status},
        )
        await self.session.commit()
        # The freshly added user never ran through a selectin load, so its
        # `role_ref` is unloaded. Load it here (async context) or the router
        # serialization raises MissingGreenlet -> HTTP 500.
        await self.session.refresh(user, attribute_names=["role_ref"])
        return user

    async def update_user(self, user_id: UUID, payload, *, actor: User) -> User:
        user = await self.users.get(user_id)
        if user is None:
            raise NotFoundError("User not found")

        old = {"email": user.email, "role_id": str(user.role_id), "status": user.status}
        changes: dict[str, object] = {}

        if payload.email and payload.email.lower() != user.email:
            if await self.users.get_by_email(payload.email):
                raise ConflictError("A user with this email already exists")
            user.email = payload.email.lower()
            changes["email"] = user.email
        if payload.full_name is not None:
            user.full_name = payload.full_name.strip()
            changes["full_name"] = user.full_name
        if payload.telegram_name is not None:
            user.telegram_name = (payload.telegram_name or "").strip() or None
            changes["telegram_name"] = user.telegram_name
        if payload.telegram_chat_id is not None:
            # Empty clears the link; a non-empty admin-entered Chat ID is
            # trusted and marked verified so notifications start working.
            chat_id = (payload.telegram_chat_id or "").strip() or None
            user.telegram_chat_id = chat_id
            user.telegram_verified = bool(chat_id)
            changes["telegram_chat_id"] = chat_id
        if payload.status is not None and payload.status != user.status:
            if payload.status == "DISABLED" and user.id == actor.id:
                raise ValidationError("You cannot disable your own account")
            if payload.status == "DISABLED" and await self._is_last_active_admin(user):
                raise ConflictError("Cannot disable the last active administrator")
            user.status = payload.status
            changes["status"] = payload.status
        if payload.role_id is not None and payload.role_id != user.role_id:
            role = await self.roles.get(payload.role_id)
            if role is None or role.status != "ACTIVE":
                raise ValidationError("Selected role does not exist or is inactive", field_errors={"role_id": "Invalid role"})
            self._assert_privileged_role_allowed(actor, role)
            if (
                user.role_ref is not None
                and user.role_ref.name == SUPER_ADMIN_ROLE
                and not user_has_permission(actor, "role.update")
            ):
                raise AccessDeniedError("Changing an Administrator account requires role.update")
            if user.id == actor.id or await self._is_last_active_admin(user):
                raise ConflictError("Cannot change the role of the last active administrator")
            user.role_id = role.id
            # Keep the loaded relationship in sync so serialization does not
            # return the previous role name.
            user.role_ref = role
            changes["role_id"] = str(role.id)

        if changes:
            await record_audit(
                self.session,
                action="user_updated",
                module="administration",
                user_id=actor.id,
                entity_type="user",
                entity_id=user.id,
                old_values=old,
                new_values=changes,
            )
        await self.session.commit()
        return user

    async def reset_user_password(self, user_id: UUID, new_password: str, *, actor: User) -> None:
        user = await self.users.get(user_id)
        if user is None:
            raise NotFoundError("User not found")
        if (
            user.role_ref is not None
            and user.role_ref.name == SUPER_ADMIN_ROLE
            and not user_has_permission(actor, "role.update")
        ):
            raise AccessDeniedError("Resetting an Administrator password requires role.update")
        from app.core.security import hash_password

        user.password_hash = hash_password(new_password)
        user.token_version = (user.token_version or 0) + 1
        await self.session.flush()
        await record_audit(
            self.session,
            action="user_password_reset",
            module="administration",
            user_id=actor.id,
            entity_type="user",
            entity_id=user.id,
        )
        await self.session.commit()

    async def _is_last_active_admin(self, user: User) -> bool:
        # Serialize concurrent disable/demote decisions so two actors cannot
        # both observe another active administrator and leave zero admins.
        from sqlalchemy import text

        await self.session.execute(text("SELECT pg_advisory_xact_lock(914628)"))
        return (
            (user.role_ref.name == "Administrator" if user.role_ref else False)
            and user.status == "ACTIVE"
            and await self.users.count_administrators_excluding(user.id) == 0
        )

    # ------------------------------------------------------------------ roles

    async def list_roles(self) -> list:
        return await self.roles.list()

    async def create_role(self, payload, *, actor: User):
        if await self.roles.get_by_name(payload.name):
            raise ConflictError("A role with this name already exists")
        try:
            permissions = normalize_role_permissions(payload.permissions, allow_wildcard=True)
        except ValueError as exc:
            raise ValidationError(str(exc), field_errors={"permissions": str(exc)})
        role = await self.roles.create(payload.name.strip(), payload.description, permissions)
        await record_audit(
            self.session,
            action="role_created",
            module="administration",
            user_id=actor.id,
            entity_type="role",
            entity_id=role.id,
            new_values={"name": role.name, "permissions": permissions},
        )
        await self.session.commit()
        return role

    async def update_role(self, role_id: UUID, payload, *, actor: User):
        role = await self.roles.get(role_id)
        if role is None:
            raise NotFoundError("Role not found")

        old = {"name": role.name, "permissions": role.permissions, "status": role.status}
        changes: dict[str, object] = {}

        if payload.name is not None and payload.name != role.name:
            if role.is_system:
                raise ConflictError("System role names cannot be changed")
            if await self.roles.get_by_name(payload.name):
                raise ConflictError("A role with this name already exists")
            role.name = payload.name.strip()
            changes["name"] = role.name
        if payload.description is not None:
            role.description = payload.description
            changes["description"] = role.description
        if payload.status is not None and payload.status != role.status:
            if role.is_system:
                raise ConflictError("System roles cannot be disabled")
            if payload.status == "DISABLED" and await self.roles.count_users_with_role(role.id) > 0:
                raise ConflictError("Cannot disable a role that still has users")
            role.status = payload.status
            changes["status"] = payload.status
        if payload.permissions is not None:
            if role.name == "Administrator" and SUPER_ADMIN_PERMISSION not in payload.permissions:
                raise ConflictError("The Administrator role must keep full access")
            try:
                permissions = normalize_role_permissions(payload.permissions, allow_wildcard=True)
            except ValueError as exc:
                raise ValidationError(str(exc), field_errors={"permissions": str(exc)})
            await self.roles.set_permissions(role, permissions)
            changes["permissions"] = permissions

        if changes:
            await record_audit(
                self.session,
                action="role_updated",
                module="administration",
                user_id=actor.id,
                entity_type="role",
                entity_id=role.id,
                old_values=old,
                new_values=changes,
            )
        await self.session.commit()
        return role

    async def permission_catalog(self) -> list[dict[str, object]]:
        return permission_catalog()

    async def delete_role(self, role_id: UUID, *, actor: User) -> None:
        """Hard-delete a role only when it is not a built-in and no user uses it.

        History safety: a role referenced by any user is never removed — the
        caller must reassign users or keep the role instead.
        """
        role = await self.roles.get(role_id)
        if role is None:
            raise NotFoundError("Role not found")
        if role.is_system:
            raise ConflictError("System roles cannot be deleted")
        # Users must be reassigned before a role can be deactivated or deleted.
        if await self.roles.count_users_with_role(role.id) > 0:
            raise ConflictError(
                "Cannot delete this role because users still reference it. "
                "Reassign them first."
            )
        assert_inactive_for_delete(role.status, label="role")
        await self.session.delete(role)
        await record_audit(
            self.session,
            action="role_deleted",
            module="administration",
            user_id=actor.id,
            entity_type="role",
            entity_id=role.id,
            old_values={"name": role.name, "permissions": role.permissions},
        )
        await self.session.commit()

    # -------------------------------------------------------------- sequences

    async def list_sequences(self) -> list[DocumentSequence]:
        result = await self.session.execute(
            select(DocumentSequence).order_by(DocumentSequence.document_type)
        )
        return list(result.scalars().all())

    async def create_sequence(self, payload, *, actor: User) -> DocumentSequence:
        document_type = payload.document_type.strip().upper()
        existing = await self.session.execute(
            select(DocumentSequence).where(DocumentSequence.document_type == document_type)
        )
        if existing.scalar_one_or_none() is not None:
            raise ConflictError("A document sequence already exists for this document type")
        sequence = DocumentSequence(
            document_type=document_type,
            prefix=payload.prefix.strip().upper(),
            next_number=1,
            number_length=payload.number_length,
            reset_type=payload.reset_type,
            status=payload.status,
        )
        self.session.add(sequence)
        await self.session.flush()
        await record_audit(
            self.session,
            action="sequence_created",
            module="administration",
            user_id=actor.id,
            entity_type="document_sequence",
            entity_id=sequence.id,
            new_values={"document_type": sequence.document_type, "prefix": sequence.prefix},
        )
        await self.session.commit()
        await self.session.refresh(sequence)
        return sequence

    async def update_sequence(self, sequence_id: UUID, payload) -> DocumentSequence:
        sequence = await self.session.get(DocumentSequence, sequence_id)
        if sequence is None:
            raise NotFoundError("Document sequence not found")
        if payload.prefix is not None:
            sequence.prefix = payload.prefix.strip()
        if payload.next_number is not None:
            sequence.next_number = payload.next_number
        if payload.number_length is not None:
            sequence.number_length = payload.number_length
        if payload.reset_type is not None:
            sequence.reset_type = payload.reset_type
        if payload.status is not None:
            sequence.status = payload.status
        await self.session.flush()
        await self.session.commit()
        await self.session.refresh(sequence)
        return sequence

    async def delete_sequence(self, sequence_id: UUID, *, actor: User) -> None:
        """Hard-delete only a sequence that has never issued a document.

        next_number > 1 means at least one number was allocated; deleting it
        would break the numbering history of existing documents, so it is
        refused in favour of deactivation.
        """
        sequence = await self.session.get(DocumentSequence, sequence_id)
        if sequence is None:
            raise NotFoundError("Document sequence not found")
        assert_inactive_for_delete(sequence.status, label="document sequence")
        if sequence.next_number > 1:
            raise ConflictError(
                "Cannot delete this document sequence because numbers have already "
                "been issued. Deactivate it instead."
            )
        document_type = sequence.document_type
        await self.session.delete(sequence)
        await record_audit(
            self.session,
            action="sequence_deleted",
            module="administration",
            user_id=actor.id,
            entity_type="document_sequence",
            entity_id=sequence.id,
            old_values={"document_type": document_type},
        )
        await self.session.commit()

    async def list_audit_logs(
        self, *, q, user_id, module, action, start, end, page, limit
    ) -> tuple[list[AuditLog], int]:
        from app.shared.pagination.params import parse_date_range

        stmt = select(AuditLog)
        count_stmt = select(func.count()).select_from(AuditLog)
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(AuditLog.action.ilike(pattern))
            count_stmt = count_stmt.where(AuditLog.action.ilike(pattern))
        if user_id:
            stmt = stmt.where(AuditLog.user_id == user_id)
            count_stmt = count_stmt.where(AuditLog.user_id == user_id)
        if module:
            stmt = stmt.where(AuditLog.module == module)
            count_stmt = count_stmt.where(AuditLog.module == module)
        if action:
            stmt = stmt.where(AuditLog.action == action)
            count_stmt = count_stmt.where(AuditLog.action == action)
        start_at, end_at = parse_date_range(start, end)
        if start_at is not None:
            stmt = stmt.where(AuditLog.created_at >= start_at)
            count_stmt = count_stmt.where(AuditLog.created_at >= start_at)
        if end_at is not None:
            stmt = stmt.where(AuditLog.created_at <= end_at)
            count_stmt = count_stmt.where(AuditLog.created_at <= end_at)
        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = await self.session.execute(
            stmt.order_by(AuditLog.created_at.desc()).offset((page - 1) * limit).limit(limit)
        )
        return list(rows.scalars().all()), int(total)

    # --------------------------------------------------------------- settings

    async def get_settings(self) -> dict[str, dict[str, object]]:
        stored = {setting.key: setting for setting in await self.settings.all()}
        groups: dict[str, dict[str, object]] = {}
        for group, keys in SETTING_GROUPS.items():
            values: dict[str, object] = {}
            for key, default in keys.items():
                full_key = f"{group}.{key}"
                setting = stored.get(full_key)
                if setting is None:
                    values[key] = default
                elif full_key in SECRET_SETTING_KEYS and setting.value.get("v"):
                    values[key] = _MASK
                else:
                    values[key] = setting.value.get("v", default)
            groups[group] = values
        return groups

    async def update_settings(self, groups: dict[str, dict[str, object]], *, actor: User) -> dict[str, dict[str, object]]:
        for group, values in groups.items():
            if group not in SETTING_GROUPS:
                raise ValidationError(f"Unknown settings group '{group}'")
            allowed = set(SETTING_GROUPS[group].keys())
            for key, value in values.items():
                if key not in allowed:
                    raise ValidationError(f"Unknown settings key '{group}.{key}'")
                full_key = f"{group}.{key}"
                if value is _MASK or value == _MASK:
                    if full_key in SECRET_SETTING_KEYS:
                        # Masked values are round-tripped by settings forms and
                        # mean "keep the existing secret".
                        continue
                    raise ValidationError(f"Cannot write masked value for '{group}.{key}'")
                if full_key == "telegram.bot_token":
                    if not isinstance(value, str):
                        raise ValidationError(
                            "The Telegram bot token must be text",
                            field_errors={"telegram.bot_token": "Invalid bot token"},
                        )
                    value = value.strip()
                    if value and (
                        len(value) > 512
                        or ":" not in value
                        or any(character.isspace() for character in value)
                    ):
                        raise ValidationError(
                            "The Telegram bot token is invalid",
                            field_errors={"telegram.bot_token": "Paste the token provided by BotFather"},
                        )
                elif full_key == "telegram.chat_id":
                    value = str(value or "").strip()
                    if len(value) > 128:
                        raise ValidationError(
                            "The Telegram Chat ID is too long",
                            field_errors={"telegram.chat_id": "Maximum length is 128 characters"},
                        )
                elif full_key == "telegram.daily_summary_time":
                    if not isinstance(value, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value.strip()):
                        raise ValidationError('Daily summary time must use HH:mm (24-hour time)',
                                              field_errors={full_key: 'Enter a time such as 07:00 or 20:30'})
                    value = value.strip()
                elif full_key == "backup.interval_hours":
                    try:
                        value = int(value)
                    except (TypeError, ValueError):
                        raise ValidationError(
                            "The backup interval must be a number",
                            field_errors={"backup.interval_hours": "Invalid interval"},
                        )
                    if value not in (1, 3, 6, 12, 24):
                        raise ValidationError(
                            "The backup interval must be 1, 3, 6, 12 or 24 hours",
                            field_errors={"backup.interval_hours": "Choose a supported interval"},
                        )
                elif full_key == "backup.service_account_json":
                    value = str(value or "").strip()
                    if value:
                        import json

                        try:
                            info = json.loads(value)
                        except json.JSONDecodeError:
                            raise ValidationError(
                                "The Google service-account key is not valid JSON",
                                field_errors={
                                    "backup.service_account_json": "Paste the full JSON key file"
                                },
                            )
                        if not isinstance(info, dict) or not info.get("client_email") or not info.get("private_key"):
                            raise ValidationError(
                                "The Google service-account key is missing client_email or private_key",
                                field_errors={
                                    "backup.service_account_json": "Paste the full JSON key file"
                                },
                            )
                elif full_key == "backup.spreadsheet_id":
                    value = str(value or "").strip()
                    if len(value) > 200:
                        raise ValidationError(
                            "The spreadsheet ID is too long",
                            field_errors={"backup.spreadsheet_id": "Maximum length is 200 characters"},
                        )
                await self.settings.upsert(
                    group,
                    full_key,
                    value,
                    is_secret=full_key in SECRET_SETTING_KEYS,
                    updated_by=actor.id,
                )
        await record_audit(
            self.session,
            action="settings_changed",
            module="administration",
            user_id=actor.id,
            entity_type="settings",
            new_values={"groups": sorted(groups.keys())},
        )
        await self.session.commit()
        return await self.get_settings()
