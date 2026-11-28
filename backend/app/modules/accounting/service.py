"""Accounting period service — the open/close posting cycle.

Rules (approved design §11):
- serialized overlap checks keep period ranges disjoint;
- closing stamps who/when in one transaction and refuses unclosed fields;
- reopening is an explicit authorized action;
- `assert_period_open` is the shared posting guard called by the financial
  services (sale, returns, stock confirmations, expenses, debt payments) — a
  confirmed transaction inside a CLOSED period is refused.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, PeriodClosedError, ValidationError
from app.modules.accounting.models import AccountingPeriod
from app.modules.accounting.schemas import PeriodCreate
from app.modules.auth.models import User
from app.shared.audit.service import record_audit

logger = logging.getLogger("mj.accounting")

# Shared by posting guards; exclusive for period-management transactions.
# Closing waits for in-flight postings before freezing the timeline.
_PERIOD_LOCK = 71402398


def _snapshot(period: AccountingPeriod) -> dict:
    return {
        "period_name": period.period_name,
        "start_date": period.start_date.isoformat(), "end_date": period.end_date.isoformat(),
        "status": period.status, "closed_by": str(period.closed_by) if period.closed_by else None,
        "closed_at": period.closed_at.isoformat() if period.closed_at else None,
    }


async def lock_posting_timeline(session: AsyncSession) -> None:
    """Take the shared timeline lock before locking a transaction being edited."""
    await session.execute(text(f"SELECT pg_advisory_xact_lock_shared({_PERIOD_LOCK})"))


async def assert_period_open(
    session: AsyncSession, *, on_date: date | datetime | None, entity: str
) -> None:
    """Refuse confirmed financial posting inside a CLOSED accounting period.

    A shared transaction lock coordinates with close/reopen, then the date
    query checks the Cambodia business day without blocking other postings.
    """

    if on_date is None:
        return
    await lock_posting_timeline(session)
    day = (
        on_date.astimezone(ZoneInfo("Asia/Phnom_Penh")).date()
        if isinstance(on_date, datetime) and on_date.tzinfo else
        on_date.date() if isinstance(on_date, datetime) else on_date
    )
    result = await session.execute(
        select(AccountingPeriod).where(
            AccountingPeriod.status == "CLOSED",
            AccountingPeriod.start_date <= day,
            AccountingPeriod.end_date >= day,
        ).limit(1)
    )
    closed = result.scalar_one_or_none()
    if closed is not None:
        # The rejection is logged (docs/05: closed-period mutations are
        # refused with an actionable message AND logged).
        logger.warning(
            "Closed-period posting refused: entity=%s day=%s period_id=%s",
            entity, day.isoformat(), closed.id,
        )
        raise PeriodClosedError(
            f'{entity} dated {day.isoformat()} is inside a closed accounting period '
            f'"{closed.period_name}" ({closed.start_date.isoformat()} to {closed.end_date.isoformat()}). '
            'This change was not saved. Ask an authorized administrator to reopen the period '
            'with a reason, or record an approved correction in an open period.'
        )


class AccountingService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------ read

    async def list(self, *, q: str | None, status: str | None = None, page: int, limit: int):
        stmt = select(AccountingPeriod)
        if q and q.strip():
            stmt = stmt.where(AccountingPeriod.period_name.ilike(f"%{q.strip()}%"))
        if status and status.strip().upper():
            stmt = stmt.where(AccountingPeriod.status == status.strip().upper())
        count_stmt = select(func.count()).select_from(AccountingPeriod)
        if q and q.strip():
            count_stmt = count_stmt.where(AccountingPeriod.period_name.ilike(f"%{q.strip()}%"))
        if status and status.strip().upper():
            count_stmt = count_stmt.where(AccountingPeriod.status == status.strip().upper())
        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = (
            await self.session.execute(
                stmt.order_by(AccountingPeriod.start_date.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        ).scalars()
        periods = list(rows)
        await self._attach_closer_names(periods)
        return periods, int(total)

    async def get(self, period_id: uuid.UUID) -> AccountingPeriod:
        period = await self.session.get(AccountingPeriod, period_id)
        if period is None:
            raise NotFoundError("Accounting period not found")
        await self._attach_closer_names([period])
        return period

    async def _attach_closer_names(self, periods: list[AccountingPeriod]) -> None:
        ids = {p.closed_by for p in periods if p.closed_by}
        ids.update(p.created_by for p in periods if p.created_by)
        names: dict[str, str] = {}
        if ids:
            users = (
                await self.session.execute(select(User).where(User.id.in_(ids)))
            ).scalars()
            for user in users:
                names[str(user.id)] = user.full_name
        for period in periods:
            period.closed_by_name = names.get(str(period.closed_by or "")) or None

    # ------------------------------------------------------------ write

    async def create(self, payload: PeriodCreate, *, actor: User) -> AccountingPeriod:
        await self._lock_timeline()
        await self._validate_range(payload.start_date, payload.end_date)
        await self._validate_name(payload.period_name)
        period = AccountingPeriod(
            period_name=payload.period_name.strip(),
            start_date=payload.start_date,
            end_date=payload.end_date,
            status="OPEN",
            created_by=actor.id,
        )
        self.session.add(period)
        await self.session.flush()
        await self._audit("CREATE", period, actor)
        await self.session.commit()
        await self.session.refresh(period)
        await self._attach_closer_names([period])
        return period

    async def _lock_timeline(self) -> None:
        await self.session.execute(text(f"SELECT pg_advisory_xact_lock({_PERIOD_LOCK})"))

    async def _locked_period(self, period_id) -> AccountingPeriod:
        await self._lock_timeline()
        period = (await self.session.execute(
            select(AccountingPeriod).where(AccountingPeriod.id == period_id).with_for_update()
        )).scalar_one_or_none()
        if period is None:
            raise NotFoundError("Accounting period not found")
        return period

    async def _audit(self, action, period, actor, *, before=None, reason=None):
        after = _snapshot(period)
        if reason:
            after["reason"] = reason
        await record_audit(self.session, action=action, module="accounting",
                           entity_type="AccountingPeriod", entity_id=period.id,
                           user_id=actor.id, old_values=before, new_values=after)

    async def _validate_name(self, name: str, *, exclude=None):
        if not name.strip():
            raise ValidationError("Period name is required", field_errors={"period_name": "Period name is required"})
        statement = select(AccountingPeriod.id).where(AccountingPeriod.period_name == name.strip())
        if exclude:
            statement = statement.where(AccountingPeriod.id != exclude)
        if (await self.session.execute(statement)).scalar_one_or_none():
            raise ConflictError("An accounting period with this name already exists",
                                field_errors={"period_name": "Use a different accounting period name"})

    async def _validate_range(self, start: date, end: date, *, exclude: uuid.UUID | None = None) -> None:
        if start >= end:
            raise ValidationError("start_date must be before end_date")
        stmt = select(AccountingPeriod).where(
            AccountingPeriod.start_date <= end, AccountingPeriod.end_date >= start
        )
        if exclude:
            stmt = stmt.where(AccountingPeriod.id != exclude)
        overlapping = (await self.session.execute(stmt)).scalars().first()
        if overlapping is not None:
            message = (
                f"Period overlaps {overlapping.period_name} "
                f"({overlapping.start_date} – {overlapping.end_date}). Choose a date range outside this period."
            )
            raise ConflictError(
                message, field_errors={"start_date": message, "end_date": message},
            )

    async def close(self, period_id: uuid.UUID, *, actor: User) -> AccountingPeriod:
        period = await self._locked_period(period_id)
        if period.status == "CLOSED":
            raise ConflictError("This accounting period is already closed. Refresh the period list to see its current status.")
        before = _snapshot(period)
        period.status = "CLOSED"
        period.closed_by = actor.id
        period.closed_at = datetime.now(timezone.utc)
        await self._audit("CLOSE", period, actor, before=before)
        await self.session.commit()
        await self.session.refresh(period)
        await self._attach_closer_names([period])
        return period

    async def reopen(self, period_id: uuid.UUID, *, actor: User, reason: str) -> AccountingPeriod:
        if not reason.strip():
            raise ValidationError("A reason is required to reopen an accounting period")
        period = await self._locked_period(period_id)
        if period.status == "OPEN":
            raise ConflictError("This accounting period is already open. Refresh the period list to see its current status.")
        before = _snapshot(period)
        period.status = "OPEN"
        period.closed_by = None
        period.closed_at = None
        await self._audit("REOPEN", period, actor, before=before, reason=reason.strip())
        await self.session.commit()
        await self.session.refresh(period)
        return period

    async def update(
        self, period_id: uuid.UUID, start: date, end: date, *, actor: User, period_name: str | None = None
    ) -> AccountingPeriod:
        """Rename/re-range only while open; closed periods are frozen."""
        period = await self._locked_period(period_id)
        if period.status == "CLOSED":
            raise PeriodClosedError(
                f'Closed accounting period "{period.period_name}" '
                f'({period.start_date.isoformat()} to {period.end_date.isoformat()}) cannot be edited. '
                'This change was not saved. Ask an authorized administrator to reopen it with a reason first.'
            )
        await self._validate_range(start, end, exclude=period.id)
        before = _snapshot(period)
        if period_name is not None:
            await self._validate_name(period_name, exclude=period.id)
            period.period_name = period_name.strip()
        period.start_date = start
        period.end_date = end
        period.updated_at = datetime.now(timezone.utc)
        await self._audit("UPDATE", period, actor, before=before)
        await self.session.commit()
        await self.session.refresh(period)
        return period
