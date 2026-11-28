from uuid import UUID

from fastapi import APIRouter, Depends, Query, status as http_status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ListParams,
    envelope,
    get_db_session,
    list_params,
    require_permission,
)
from app.modules.auth.models import User
from app.modules.pos.schemas import (
    PaymentOut,
    PaymentReversalRequest,
    SaleCreateRequest,
    SaleReturnRequest,
    SaleUpdateRequest,
)
from app.modules.pos.reversal import reverse_payment
from app.modules.pos.service import POSService, sale_to_out

router = APIRouter(prefix="/pos", tags=["pos"])


@router.get("/products/search")
async def search_products(
    q: str | None = Query(default=None, max_length=100),
    category_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.access")),
) -> dict:
    service = POSService(db)
    return envelope(await service.search_products(q=q, category_id=category_id, limit=limit))


@router.get("/sales")
async def list_sales(
    params: ListParams = Depends(list_params),
    customer_id: UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.access")),
) -> dict:
    service = POSService(db)
    sales, total = await service.list_sales(
        q=params.q,
        customer_id=customer_id,
        start=params.start_date,
        end=params.end_date,
        page=params.page,
        limit=params.limit,
    )
    return envelope(
        [sale_to_out(s) for s in sales], {"page": params.page, "limit": params.limit, "total": total}
    )


@router.post("/sales", status_code=http_status.HTTP_201_CREATED)
async def complete_sale(
    payload: SaleCreateRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.access")),
) -> dict:
    service = POSService(db)
    return envelope(await service.complete_sale(payload, actor=actor))


@router.post("/sales/complete", status_code=http_status.HTTP_201_CREATED)
async def complete_sale_alias(
    payload: SaleCreateRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.access")),
) -> dict:
    """Alias of POST /pos/sales — the endpoint the frontend calls."""
    service = POSService(db)
    return envelope(await service.complete_sale(payload, actor=actor))


@router.get("/sales/{sale_id}")
async def get_sale(
    sale_id: UUID,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.access")),
) -> dict:
    service = POSService(db)
    return envelope(await service.get_sale_out(sale_id))


@router.patch("/sales/{sale_id}")
async def update_sale(
    sale_id: UUID,
    payload: SaleUpdateRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.access")),
) -> dict:
    """Edit a completed sale (reverse the old stock, apply the new lines)."""
    service = POSService(db)
    return envelope(await service.update_sale(sale_id, payload, actor=actor))


@router.post("/sales/{sale_id}/return", status_code=http_status.HTTP_201_CREATED)
async def return_sale(
    sale_id: UUID,
    payload: SaleReturnRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.access")),
) -> dict:
    service = POSService(db)
    return envelope(await service.return_sale(sale_id, payload, actor=actor))


@router.post("/sale-returns/{return_id}/reverse", status_code=http_status.HTTP_200_OK)
async def reverse_sale_return(
    return_id: UUID,
    payload: PaymentReversalRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.return_reverse")),
) -> dict:
    """Reverse Back a recorded sale return: quantities, stock, refund and the
    customer debt are restored; the return document stays in history."""
    service = POSService(db)
    return envelope(await service.reverse_sale_return(return_id, payload, actor=actor))


@router.post("/payments/{payment_id}/reverse", status_code=http_status.HTTP_201_CREATED)
async def reverse_payment_entry(
    payment_id: UUID,
    payload: PaymentReversalRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("payment.reverse")),
) -> dict:
    """Correct an erroneous payment: preserve the original, post one
    compensating negative entry, restore the outstanding balance atomically."""
    payment = await reverse_payment(db, payment_id, reason=payload.reason, actor=actor)
    return envelope(PaymentOut.model_validate(payment))


@router.get("/sales/{sale_id}/receipt")
async def sale_receipt(
    sale_id: UUID,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("pos.access")),
) -> dict:
    """Print-ready bilingual invoice payload (shop, invoice, lines, totals,
    payment). The frontend prints HTML — this JSON drives the paper."""
    service = POSService(db)
    sale = await service.get_sale(sale_id)
    return envelope(await service.build_receipt(sale))
