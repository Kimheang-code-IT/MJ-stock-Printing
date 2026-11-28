"""Generic table export — the SPA posts the page's filtered rows and downloads
an Excel (.xlsx) or PDF file. Authentication is required; the rows are the ones
the signed-in user already sees, so page-level permissions still apply."""

from typing import Literal
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_current_user, get_db_session
from app.core.database import SessionFactory
from app.core.exceptions import ValidationError
from app.modules.auth.models import User
from app.shared.export.render import export_filename, render_table, render_report_bundle
from app.shared.export.letterhead import report_letterhead
from app.modules.reports.export_service import ReportExportService, resolve_period

router = APIRouter(prefix="/export", tags=["export"])

MAX_EXPORT_ROWS = 20000


class ExportColumn(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=200)
    # text | number | money | date — drives alignment, Excel formats and totals.
    type: Literal["text", "number", "money", "date"] = "text"


class ExportTableRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    company: str = Field(default="Stock & POS", max_length=200)
    format: Literal["xlsx", "pdf"] = "xlsx"
    subtitle: str | None = Field(default=None, max_length=300)
    columns: list[ExportColumn] = Field(min_length=1, max_length=80)
    # Rows are the resolved, already-filtered page rows (capped for safety).
    rows: list[dict] = Field(default_factory=list, max_length=MAX_EXPORT_ROWS)


@router.post("/table")
async def export_table(
    payload: ExportTableRequest,
    actor: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    """Render the posted table to Excel or PDF and stream it as a download."""
    columns = [{"key": column.key, "label": column.label, "type": column.type} for column in payload.columns]
    try:
        identity = await report_letterhead(db)
        content, media_type, extension = await run_in_threadpool(
            render_table,
            fmt=payload.format,
            title=payload.title,
            columns=columns,
            rows=payload.rows,
            subtitle=payload.subtitle,
            letterhead=identity,
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    filename = export_filename(payload.title, extension)
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(content)),
        },
    )


class SystemExportRequest(BaseModel):
    scope: Literal["all", "sales", "purchases", "receivables", "payables", "payments", "expenses", "inventory", "customer", "supplier"] = "all"
    format: Literal["xlsx", "pdf"] = "xlsx"
    period_id: UUID | None = None
    start_date: date | None = None
    end_date: date | None = None
    customer_id: UUID | None = None
    supplier_id: UUID | None = None


@router.post("/system")
async def export_system(payload: SystemExportRequest, actor: User = Depends(get_current_user)):
    """All rows from one repeatable, read-only snapshot. No posting side effects.

    XLSX is one workbook; PDF is a ZIP with one A4 report per dataset.
    Every requested dataset requires its existing page permission.
    """
    async with SessionFactory() as session:
        async with session.begin():
            await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            start, end, period_name = await resolve_period(session, payload.period_id, payload.start_date, payload.end_date,
                                                           customer_id=payload.customer_id, supplier_id=payload.supplier_id)
            tables = await ReportExportService(session, actor).tables(
                scope=payload.scope, customer_id=payload.customer_id, supplier_id=payload.supplier_id,
                start=start, end=end,
            )
            party_label = ""
            if payload.customer_id or payload.supplier_id:
                from app.modules.setups.models import Customer, Supplier
                from app.core.exceptions import NotFoundError
                party = await session.get(Customer if payload.customer_id else Supplier, payload.customer_id or payload.supplier_id)
                if not party:
                    raise NotFoundError("Customer/supplier not found")
                party_label = f"{party.name} · {party.phone or ''} · {party.address or ''}"
            identity = await report_letterhead(session)
    subtitle = f"All dates · Asia/Phnom_Penh" if period_name == "All dates" else f"{period_name}: {start} to {end} · Asia/Phnom_Penh"
    party_id = payload.customer_id or payload.supplier_id
    if party_id:
        subtitle += f" · {party_label}"
    content, media_type, extension = await run_in_threadpool(
        render_report_bundle, tables=tables, fmt=payload.format, subtitle=subtitle, letterhead=identity,
    )
    name_span = "all" if period_name == "All dates" else f"{start}-{end}"
    filename = export_filename(f"{payload.scope}-{name_span}", extension)
    return Response(content, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Length": str(len(content)), "Cache-Control": "no-store",
    })
