"""Setup routers — every setup entity's API routes in one place.

A single generic factory (``make_setup_router``) builds the standard
list / create / options / read / update / delete endpoints from each
entity's :class:`~app.modules.setups.service.SetupSpec`; domain extras
(customer & supplier debts, UOM conversion) are added on top.

URLs are unchanged so the SPA, purchases, sales, POS and reports keep
working; there is no Active/Inactive status anywhere.

Note: this module intentionally does NOT use `from __future__ import
annotations` — FastAPI must see the schema classes directly.
"""

import uuid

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
from app.modules.pos.schemas import CustomerDebtOut, DebtPaymentRequest, PaymentOut
from app.modules.setups.schemas import (
    ConversionOut,
    ConversionRequest,
    SupplierDebtOut,
    SupplierDebtPaymentRequest,
)
from app.modules.setups.models import UnitOfMeasure
from app.modules.setups.transactions import party_transactions
from app.modules.setups.service import (
    CATEGORY_SETUP,
    CUSTOMER_SETUP,
    BRAND_SETUP,
    SUPPLIER_SETUP,
    UOM_SETUP,
    CustomerService,
    SetupService,
    SupplierService,
    UomService,
)
from app.shared.pagination.params import list_meta, parse_date_range


def _date_param(value: str | None, field: str):
    """Parse one ISO date/datetime query param; rejects invalid values."""
    start, end = parse_date_range(value, None)
    parsed = start or end
    if value and parsed is None:
        from app.core.exceptions import ValidationError

        raise ValidationError(f"Invalid {field}: {value}")
    return parsed

# ------------------------------------------------------------ route factory


def make_setup_router(spec) -> APIRouter:
    """Build the standard CRUD + options router for one setup entity."""
    router = APIRouter(prefix=spec.prefix, tags=[spec.tag])

    if "list" not in spec.custom_routes:

        @router.get("")
        async def list_items(
            params: ListParams = Depends(list_params),
            db: AsyncSession = Depends(get_db_session),
            _: User = Depends(require_permission(spec.perms.view)),
        ) -> dict:
            service = SetupService(db, spec)
            rows, total = await service.list(q=params.q, page=params.page, limit=params.limit)
            return envelope(
                [await service.serialize(row) for row in rows],
                {"page": params.page, "limit": params.limit, "total": total},
            )

    if "create" not in spec.custom_routes:

        @router.post("", status_code=http_status.HTTP_201_CREATED)
        async def create_item(
            payload: spec.create_schema,  # type: ignore[valid-type]
            db: AsyncSession = Depends(get_db_session),
            _: User = Depends(require_permission(spec.perms.create)),
        ) -> dict:
            service = SetupService(db, spec)
            return envelope(await service.create(payload))

    if "options" not in spec.custom_routes:

        @router.get("/options")
        async def item_options(
            q: str | None = None,
            limit: int = 50,
            db: AsyncSession = Depends(get_db_session),
            _: User = Depends(require_permission(spec.perms.view)),
        ) -> dict:
            """Options for product / purchase / sale / POS form selectors."""
            service = SetupService(db, spec)
            rows, _total = await service.list(q=q, page=1, limit=limit)
            return envelope(service.options(rows))

    if "get" not in spec.custom_routes:

        @router.get("/{item_id}")
        async def get_item(
            item_id: uuid.UUID,
            db: AsyncSession = Depends(get_db_session),
            _: User = Depends(require_permission(spec.perms.view)),
        ) -> dict:
            service = SetupService(db, spec)
            return envelope(await service.serialize(await service.get(item_id)))

    if "update" not in spec.custom_routes:

        @router.patch("/{item_id}")
        async def update_item(
            item_id: uuid.UUID,
            payload: spec.update_schema,  # type: ignore[valid-type]
            db: AsyncSession = Depends(get_db_session),
            _: User = Depends(require_permission(spec.perms.update)),
        ) -> dict:
            service = SetupService(db, spec)
            return envelope(await service.update(item_id, payload))

    if "delete" not in spec.custom_routes:

        @router.delete("/{item_id}")
        async def delete_item(
            item_id: uuid.UUID,
            db: AsyncSession = Depends(get_db_session),
            _: User = Depends(require_permission(spec.perms.delete)),
        ) -> dict:
            service = SetupService(db, spec)
            await service.delete(item_id)
            return envelope({"message": f"{spec.label} deleted"})

    return router


# ------------------------------------------- per-entity routers (standard)


brands_router = make_setup_router(BRAND_SETUP)
categories_router = make_setup_router(CATEGORY_SETUP)


# --------------------------------------------------------------- UOM extras


uoms_router = make_setup_router(UOM_SETUP)


@uoms_router.get("")
async def list_uoms(
    params: ListParams = Depends(list_params),
    category: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("uom.view")),
) -> dict:
    service = SetupService(db, UOM_SETUP)
    extra = (UnitOfMeasure.category == category.upper(),) if category else ()
    rows, total = await service.list(
        q=params.q, page=params.page, limit=params.limit, extra=extra
    )
    return envelope(
        [await service.serialize(row) for row in rows],
        {"page": params.page, "limit": params.limit, "total": total},
    )


@uoms_router.get("/options")
async def uom_options(
    q: str | None = None,
    category: str | None = None,
    limit: int = 500,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("uom.view")),
) -> dict:
    """UOM options for product selectors / tables."""
    service = SetupService(db, UOM_SETUP)
    extra = (UnitOfMeasure.category == category.upper(),) if category else ()
    rows, _total = await service.list(
        q=q, page=1, limit=min(max(limit, 1), 500), extra=extra
    )
    return envelope([
        {
            "id": str(row.id),
            "value": str(row.id),
            "label": f"{row.code} — {row.name}" if row.name else row.code,
            "name": row.name,
            "code": row.code,
            "symbol": row.symbol,
            "category": row.category,
            "conversionFactor": row.conversion_factor,
            "conversion_factor": row.conversion_factor,
            "decimalPrecision": row.decimal_precision,
            "isBase": row.base_uom_id is None,
            "baseUomId": str(row.base_uom_id) if row.base_uom_id else None,
        }
        for row in rows
    ])


@uoms_router.post("/convert")
async def convert_uom(
    payload: ConversionRequest,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("uom.view")),
) -> dict:
    """Convert a quantity between two UOMs of the same category."""
    service = UomService(db)
    result = await service.convert(
        from_uom_id=payload.from_uom_id,
        to_uom_id=payload.to_uom_id,
        quantity=payload.quantity,
    )
    return envelope(ConversionOut.model_validate(result))


@uoms_router.get("/{uom_id}")
async def get_uom(
    uom_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("uom.view")),
) -> dict:
    service = SetupService(db, UOM_SETUP)
    return envelope(await service.serialize(await service.get(uom_id)))



# -------------------------------------------------- customer debt endpoints


customers_router = make_setup_router(CUSTOMER_SETUP)


@customers_router.get("/{customer_id}/debts")
async def list_customer_debts(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("customer.view")),
) -> dict:
    service = CustomerService(db)
    debts = await service.list_debts(customer_id)
    rows = []
    for debt, sale_date in debts:
        row = CustomerDebtOut.model_validate(debt).model_dump(mode="json")
        row["date"] = sale_date
        row["sale_date"] = sale_date
        rows.append(row)
    return envelope(rows)


@customers_router.get("/{customer_id}/transactions")
async def customer_transactions(
    customer_id: uuid.UUID,
    params: ListParams = Depends(list_params),
    page_size: int = Query(default=None, ge=1, le=100, alias="pageSize"),
    transaction_type: str | None = Query(default=None, alias="transactionType"),
    date_from: str | None = Query(default=None, alias="dateFrom"),
    date_to: str | None = Query(default=None, alias="dateTo"),
    currency: str | None = Query(default=None),
    sort_by: str | None = Query(default=None, alias="sortBy"),
    sort_order: str | None = Query(default=None, alias="sortOrder"),
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("customer.view")),
) -> dict:
    """Unified, paginated customer transaction history (sales, sale returns,
    sale payments and customer-debt payments — exactly one row per payment)."""
    await SetupService(db, CUSTOMER_SETUP).assert_exists(customer_id)
    result = await party_transactions(
        db,
        "customer",
        customer_id,
        page=params.page,
        page_size=page_size or params.limit,
        q=params.q,
        transaction_type=transaction_type,
        date_from=_date_param(date_from, "dateFrom"),
        date_to=_date_param(date_to, "dateTo"),
        currency=currency,
        status=params.status,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return envelope(
        result.items,
        list_meta(params.page, page_size or params.limit, result.total),
    )


@customers_router.get("/{customer_id}/purchase-history")
async def customer_purchase_history(
    customer_id: uuid.UUID,
    params: ListParams = Depends(list_params),
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("customer.view")),
) -> dict:
    service = CustomerService(db)
    history, total = await service.purchase_history(
        customer_id, page=params.page, limit=params.limit
    )
    return envelope(history, {"page": params.page, "limit": params.limit, "total": total})


@customers_router.get("/{customer_id}/payments")
async def list_customer_payments(
    customer_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("customer.view")),
) -> dict:
    service = CustomerService(db)
    payments = await service.list_payments(customer_id)
    return envelope([PaymentOut.model_validate(p) for p in payments])


@customers_router.post("/{customer_id}/payments", status_code=http_status.HTTP_201_CREATED)
async def pay_customer_open_debts(
    customer_id: uuid.UUID,
    payload: DebtPaymentRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("customer.debt.pay")),
) -> dict:
    """Settle a customer's open debts oldest-first (frontend fallback when no
    specific debt row is selected). Immutable payments, one transaction."""
    service = CustomerService(db)
    payments = await service.pay_open_debts(customer_id, payload, actor=actor)
    return envelope([PaymentOut.model_validate(p) for p in payments])


@customers_router.get("/{customer_id}/debts/{debt_id}/payments")
async def list_customer_debt_payments(
    customer_id: uuid.UUID,
    debt_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("customer.view")),
) -> dict:
    service = CustomerService(db)
    payments = await service.list_debt_payments(customer_id, debt_id)
    return envelope([PaymentOut.model_validate(p) for p in payments])


@customers_router.post(
    "/{customer_id}/debts/{debt_id}/payments", status_code=http_status.HTTP_201_CREATED
)
async def pay_customer_debt(
    customer_id: uuid.UUID,
    debt_id: uuid.UUID,
    payload: DebtPaymentRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("customer.debt.pay")),
) -> dict:
    service = CustomerService(db)
    payment = await service.pay_debt(customer_id, debt_id, payload, actor=actor)
    return envelope(PaymentOut.model_validate(payment))


# -------------------------------------------------- supplier debt endpoints


suppliers_router = make_setup_router(SUPPLIER_SETUP)


@suppliers_router.get("/{supplier_id}/debts")
async def list_supplier_debts(
    supplier_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("supplier.view")),
) -> dict:
    service = SupplierService(db)
    debts = await service.list_debts(supplier_id)
    rows = []
    for debt, transaction_date in debts:
        row = SupplierDebtOut.model_validate(debt).model_dump(mode="json")
        row["date"] = transaction_date
        rows.append(row)
    return envelope(rows)


@suppliers_router.get("/{supplier_id}/payments")
async def list_supplier_payments(
    supplier_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("supplier.view")),
) -> dict:
    service = SupplierService(db)
    payments = await service.list_payments(supplier_id)
    return envelope([PaymentOut.model_validate(p) for p in payments])


@suppliers_router.post("/{supplier_id}/payments", status_code=http_status.HTTP_201_CREATED)
async def pay_supplier_open_debts(
    supplier_id: uuid.UUID,
    payload: SupplierDebtPaymentRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("supplier.debt.pay")),
) -> dict:
    """Settle a supplier's open debts oldest-first (frontend fallback when no
    specific debt row is selected). Immutable payments, one transaction."""
    service = SupplierService(db)
    payments = await service.pay_open_debts(supplier_id, payload, actor=actor)
    return envelope([PaymentOut.model_validate(p) for p in payments])


@suppliers_router.get("/{supplier_id}/debts/{debt_id}/payments")
async def list_supplier_debt_payments(
    supplier_id: uuid.UUID,
    debt_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("supplier.view")),
) -> dict:
    service = SupplierService(db)
    payments = await service.list_debt_payments(supplier_id, debt_id)
    return envelope([PaymentOut.model_validate(p) for p in payments])


@suppliers_router.post(
    "/{supplier_id}/debts/{debt_id}/payments", status_code=http_status.HTTP_201_CREATED
)
async def pay_supplier_debt(
    supplier_id: uuid.UUID,
    debt_id: uuid.UUID,
    payload: SupplierDebtPaymentRequest,
    db: AsyncSession = Depends(get_db_session),
    actor: User = Depends(require_permission("supplier.debt.pay")),
) -> dict:
    service = SupplierService(db)
    payment = await service.pay_debt(supplier_id, debt_id, payload, actor=actor)
    return envelope(PaymentOut.model_validate(payment))


@suppliers_router.get("/{supplier_id}/transactions")
async def supplier_transactions(
    supplier_id: uuid.UUID,
    params: ListParams = Depends(list_params),
    page_size: int = Query(default=None, ge=1, le=100, alias="pageSize"),
    transaction_type: str | None = Query(default=None, alias="transactionType"),
    date_from: str | None = Query(default=None, alias="dateFrom"),
    date_to: str | None = Query(default=None, alias="dateTo"),
    currency: str | None = Query(default=None),
    sort_by: str | None = Query(default=None, alias="sortBy"),
    sort_order: str | None = Query(default=None, alias="sortOrder"),
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("supplier.view")),
) -> dict:
    """Unified, paginated supplier transaction history (purchases/Stock In,
    purchase returns and supplier payments — no supplier-less adjustments)."""
    await SetupService(db, SUPPLIER_SETUP).assert_exists(supplier_id)
    result = await party_transactions(
        db,
        "supplier",
        supplier_id,
        page=params.page,
        page_size=page_size or params.limit,
        q=params.q,
        transaction_type=transaction_type,
        date_from=_date_param(date_from, "dateFrom"),
        date_to=_date_param(date_to, "dateTo"),
        currency=currency,
        status=params.status,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return envelope(
        result.items,
        list_meta(params.page, page_size or params.limit, result.total),
    )


@suppliers_router.get("/{supplier_id}/history")
async def supplier_history(
    supplier_id: uuid.UUID,
    params: ListParams = Depends(list_params),
    db: AsyncSession = Depends(get_db_session),
    _: User = Depends(require_permission("supplier.view")),
) -> dict:
    from app.modules.stock.service import list_stock_in_transactions_for_supplier

    data, total = await list_stock_in_transactions_for_supplier(
        db, supplier_id, page=params.page, limit=params.limit
    )
    return envelope(data, {"page": params.page, "limit": params.limit, "total": total})


# ------------------------------------------------------------ module router


router = APIRouter()  # /api/v1 setups
router.include_router(brands_router)
router.include_router(categories_router)
router.include_router(uoms_router)
router.include_router(customers_router)
router.include_router(suppliers_router)
