"""Accounting period routes under the API-conventional ``/admin`` prefix.

The Accounting Period frontend page reads ``GET /admin/accounting-periods``
(the same path the SPA `accountingPeriods` collection maps to). Reads require
``report.finance`` (the page's gate) so every finance reader can see the open
timeline; create/close/reopen are administrative actions guarded by
``settings.update``, except creation which has its own ``accounting_period.create`` permission.
"""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, status as http_status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ListParams, envelope, get_db_session, list_params, require_permission
from app.modules.accounting.schemas import PeriodCreate, PeriodOut, PeriodReopenRequest
from app.modules.accounting.service import AccountingService
from app.modules.auth.models import User

router = APIRouter(prefix="/admin/accounting-periods", tags=["accounting"])


class PeriodRangePatch(BaseModel):
    start_date: date
    end_date: date
    period_name: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("period_name")
    @classmethod
    def _name(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Period name is required")
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def _range(self):
        if self.start_date >= self.end_date:
            raise ValueError("start_date must be before end_date")
        return self


@router.get("")
async def list_periods(
    params: ListParams = Depends(list_params),
    status: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("report.finance")),
) -> dict:
    service = AccountingService(db)
    periods, total = await service.list(q=params.q, status=status, page=params.page, limit=params.limit)
    return envelope(
        [PeriodOut.model_validate(p) for p in periods],
        {"page": params.page, "limit": params.limit, "total": total},
    )


@router.post("", status_code=http_status.HTTP_201_CREATED)
async def create_period(
    payload: PeriodCreate,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("accounting_period.create")),
) -> dict:
    service = AccountingService(db)
    period = await service.create(payload, actor=actor)
    return envelope(PeriodOut.model_validate(period))


@router.get("/{period_id}")
async def get_period(
    period_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("report.finance")),
) -> dict:
    service = AccountingService(db)
    period = await service.get(period_id)
    return envelope(PeriodOut.model_validate(period))


@router.patch("/{period_id}")
async def update_period(
    period_id: uuid.UUID,
    payload: PeriodRangePatch,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("settings.update")),
) -> dict:
    service = AccountingService(db)
    period = await service.update(
        period_id,
        payload.start_date,
        payload.end_date,
        actor=actor,
        period_name=payload.period_name,
    )
    return envelope(PeriodOut.model_validate(period))


@router.post("/{period_id}/close", status_code=http_status.HTTP_200_OK)
async def close_period(
    period_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("settings.update")),
) -> dict:
    service = AccountingService(db)
    period = await service.close(period_id, actor=actor)
    return envelope(PeriodOut.model_validate(period))


@router.post("/{period_id}/reopen", status_code=http_status.HTTP_200_OK)
async def reopen_period(
    period_id: uuid.UUID,
    payload: PeriodReopenRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("settings.update")),
) -> dict:
    service = AccountingService(db)
    period = await service.reopen(period_id, actor=actor, reason=payload.reason)
    return envelope(PeriodOut.model_validate(period))
