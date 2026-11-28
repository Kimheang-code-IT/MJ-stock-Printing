"""Setup services — ONE generic CRUD service for all five setup entities.

``SetupSpec`` declares how an entity behaves (model, schemas, permissions,
search/order, delete-reference rules, optional hooks); ``SetupService``
implements the shared create / read / update / delete flow once.

There is deliberately NO Active/Inactive lifecycle: a setup record exists or
it does not. Deleting is refused only while transactions (products,
purchases, sales, debts, dependencies) still reference the row, so purchase,
sale, POS and inventory history always keeps its master-data links.

Domain logic that is not plain CRUD stays in this module too: customer /
supplier debt payments, the supplier-debt factory used by stock-in, the UOM
conversion calculator and the default UOM catalog seeder.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.setups.models import (
    UOM_CATEGORIES,
    Brand,
    Category,
    Customer,
    CustomerDebt,
    ProductUomPrice,
    Supplier,
    SupplierDebt,
    UnitOfMeasure,
)
from app.modules.setups.schemas import (
    BrandCreate,
    BrandOut,
    BrandUpdate,
    CategoryCreate,
    CategoryOut,
    CategoryUpdate,
    CustomerCreate,
    CustomerOut,
    CustomerUpdate,
    SupplierCreate,
    SupplierOut,
    SupplierUpdate,
    UomCreate,
    UomOut,
    UomUpdate,
)
from app.modules.setups.repository import SetupRepository, UomRepository, uom_to_out
from app.shared.audit.service import record_audit
from app.shared.documents import allocate_document_number

logger = logging.getLogger("mj.setups")

# Guard / debt models live in stock and pos: these are the transactions that
# keep a referenced setup record alive (deletion is blocked while they exist).
from app.modules.pos.models import Payment, Sale  # noqa: E402  isort:skip
from app.modules.stock.models import (  # noqa: E402  isort:skip
    Product,
    PurchaseReturn,
    StockTransaction,
)


# ------------------------------------------------------------ spec


@dataclass(frozen=True)
class SetupRefCheck:
    """Declarative delete guard.

    Rows of ``model`` whose columns in ``attrs`` point at the setup record
    block the delete with ``message``. Multiple attributes are OR-ed (e.g. a
    product's base / purchase / sale UOM columns).
    """

    model: Any
    attrs: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class SetupPerms:
    """Permission codes guarding the setup routes."""

    view: str
    create: str
    update: str
    delete: str


ValidateHook = Callable[[AsyncSession, Any, dict, bool, frozenset[str] | None], Any]


@dataclass(frozen=True)
class SetupSpec:
    """Everything one setup entity customises."""

    key: str                                  # "brand", "category", ...
    label: str                                # "Brand" — used in messages
    model: Any                                # SQLAlchemy model class
    prefix: str                               # API prefix, "/brands"
    tag: str                                  # OpenAPI tag
    perms: SetupPerms                         # permission codes for the routes
    out_schema: Any                           # row serializer (list / read)
    create_schema: Any
    update_schema: Any
    search_fields: tuple[str, ...] = ("code", "name")
    order_by: tuple[str, ...] = ("name",)
    option_label_field: str = "name"          # /options label source
    ref_checks: tuple[SetupRefCheck, ...] = ()
    # Optional hooks ------------------------------------------------------
    auto_code: Callable[[AsyncSession], Any] | None = None
    locked_update: Callable[[Any], str | None] = None          # refuse editing
    locked_delete: Callable[[Any], str | None] = None          # refuse deleting
    map_payload: Callable[[dict, bool], dict] | None = None    # (data, creating) -> data
    validate: ValidateHook | None = None                       # extra domain checks
    serialize: Callable[[AsyncSession, Any], Any] | None = None
    eager: Callable[[Any], Any] | None = None  # applies select options (selectinload)
    # ORM keys whose value may be explicitly set to None on update
    nullable_updatable: frozenset[str] = frozenset()
    # routes replaced by the entity's own endpoint implementations (router.py)
    custom_routes: frozenset[str] = frozenset()

    @property
    def lower_label(self) -> str:
        return self.label.lower()


def _orm_attrs(spec: SetupSpec, data: dict[str, Any]) -> dict[str, Any]:
    """Keep only payload keys that are real database attributes of the model."""
    return {key: value for key, value in data.items() if hasattr(spec.model, key)}


# ------------------------------------------------------------ service


class SetupService:
    """Generic create / read / update / delete driven by one SetupSpec."""

    def __init__(self, session: AsyncSession, spec: SetupSpec) -> None:
        self.session = session
        self.spec = spec
        self.repo = SetupRepository(session, spec)

    # ------------------------------------------------------------- read

    async def list(
        self, *, q: str | None, page: int, limit: int, extra: tuple[Any, ...] = ()
    ) -> tuple[list[Any], int]:
        return await self.repo.list(q=q, page=page, limit=limit, extra=extra)

    async def get(self, item_id: uuid.UUID) -> Any:
        item = await self.repo.get(item_id)
        if item is None:
            raise NotFoundError(f"{self.spec.label} not found")
        return item

    async def assert_exists(self, item_id: uuid.UUID) -> None:
        """404 when the party record does not exist (party history routes)."""
        await self.get(item_id)

    async def serialize(self, item: Any) -> Any:
        if self.spec.serialize is not None:
            raw = await self.spec.serialize(self.session, item)
            return self.spec.out_schema.model_validate(raw) if self.spec.out_schema else raw
        return self.spec.out_schema.model_validate(item)

    def options(self, rows: list[Any]) -> list[dict]:
        """Map rows to the standard selector payload used by form dropdowns."""
        return [
            {
                "id": str(row.id),
                "value": str(row.id),
                "label": getattr(row, self.spec.option_label_field),
                **({"name": row.name} if hasattr(self.spec.model, "name") else {}),
            }
            for row in rows
        ]

    # ------------------------------------------------------------- write

    async def create(self, payload) -> Any:
        data = self._payload(payload.model_dump(), creating=True)
        code = await self._resolve_code(data)
        item = self.spec.model(**{**_orm_attrs(self.spec, data), "code": code})
        if self.spec.validate is not None:
            await self.spec.validate(self.session, item, data, True, None)
        self.repo.add(item)
        await self.session.commit()
        # Re-fetch so eagerly-loaded relationships (e.g. a UOM's base unit)
        # are populated for serialization — never lazy-load on async sessions.
        return await self.serialize(await self.repo.get(item.id) or item)

    async def update(self, item_id: uuid.UUID, payload) -> Any:
        item = await self.get(item_id)
        if self.spec.locked_update is not None:
            message = self.spec.locked_update(item)
            if message:
                raise ConflictError(message)

        fields_set = frozenset(payload.model_fields_set)
        data = self._payload(payload.model_dump(exclude_unset=True), creating=False)
        await self._reject_duplicate_code(item, data)

        if self.spec.validate is not None:
            await self.spec.validate(self.session, item, data, False, fields_set)

        for key, value in data.items():
            if not hasattr(self.spec.model, key):
                continue
            if value is None and key not in self.spec.nullable_updatable:
                continue
            setattr(item, key, value)

        await self.session.commit()
        fresh = await self.repo.get(item.id)
        return await self.serialize(fresh or item)

    async def delete(self, item_id: uuid.UUID) -> None:
        item = await self.get(item_id)
        if self.spec.locked_delete is not None:
            message = self.spec.locked_delete(item)
            if message:
                raise ConflictError(message)
        check = await self.repo.find_reference(item)
        if check is not None:
            raise ConflictError(check.message)
        await self.session.delete(item)
        await self.session.commit()

    # ---------------------------------------------------------- helpers

    def _payload(self, raw: dict[str, Any], *, creating: bool) -> dict[str, Any]:
        data = {key: value for key, value in raw.items() if key != "status"}
        if self.spec.map_payload is not None:
            data = self.spec.map_payload(data, creating)
        return data

    async def _resolve_code(self, data: dict[str, Any]) -> str:
        """Explicit non-empty code (uniqueness-checked) or an auto code."""
        code = data.get("code")
        code = code.strip() if isinstance(code, str) else None
        if code:
            if await self.repo.get_by_code(code) is not None:
                raise ConflictError(
                    f"A {self.spec.lower_label} with this code already exists"
                )
            return code
        if self.spec.auto_code is not None:
            return await self.spec.auto_code(self.session)
        raise ValidationError(
            f"{self.spec.label} requires a code", field_errors={"code": "Required"}
        )

    async def _reject_duplicate_code(self, item: Any, data: dict[str, Any]) -> None:
        """409 when the payload re-numbers the record onto an existing code."""
        code = data.get("code")
        if not isinstance(code, str) or not code.strip():
            return
        code = code.strip()
        if code == getattr(item, "code", None):
            return
        existing = await self.repo.get_by_code(code)
        if existing is not None and existing.id != item.id:
            raise ConflictError(f"A {self.spec.lower_label} with this code already exists")


# ------------------------------------------------------------ payload hooks


def party_map_payload(data: dict, _creating: bool) -> dict:
    """The SPA party form exposes a single ``location`` field, stored as the
    party's ``address`` column."""
    location = data.get("location")
    if location is not None:
        data["address"] = location
    data.pop("location", None)
    return data


# ------------------------------------------------------------ UOM hooks


def _eager_base_unit(stmt):
    return stmt.options(selectinload(UnitOfMeasure.base_uom_ref))


async def _validate_base(
    repo: UomRepository, base_id: uuid.UUID, *, category: str
) -> UnitOfMeasure:
    base = await repo.get_with_base(base_id)
    if base is None:
        raise ValidationError(
            "Base unit of measure not found", field_errors={"base_uom_id": "Not found"}
        )
    if base.category != category:
        raise ValidationError(
            "Base UOM must belong to the same category.",
            field_errors={"base_uom_id": "Category mismatch"},
        )
    if base.base_uom_id is not None:
        raise ValidationError(
            "Base UOM must itself be a base unit of its category.",
            field_errors={"base_uom_id": "Not a base unit"},
        )
    return base


async def validate_uom(
    session: AsyncSession,
    uom: UnitOfMeasure,
    data: dict,
    creating: bool,
    fields_set: frozenset[str] | None,
) -> None:
    """Create/update guard rails: one base unit per category, bases stay in
    their category, and category moves are blocked while units/products
    depend on the record. Runs before the generic flow applies the payload."""
    repo = UomRepository(session)

    if creating:
        base_id = data.get("base_uom_id")
        if base_id is None:
            if await repo.base_for_category(data["category"]) is not None:
                raise ConflictError(
                    f"Category {data['category']} already has a base unit. "
                    "Set Base UOM to add a derived unit."
                )
        else:
            await _validate_base(repo, base_id, category=data["category"])
        return

    category = data.get("category", uom.category)
    if category not in UOM_CATEGORIES:
        raise ValidationError("Unknown UOM category", field_errors={"category": "Unknown category"})
    if data.get("category") is not None and data["category"] != uom.category:
        if await repo.count_dependents(uom.id):
            raise ConflictError(
                "Cannot change the category of a base unit that other units convert through."
            )
        if await repo.count_product_usage(uom.id):
            raise ConflictError("Cannot change the category of a UOM used by products.")

    # Base UOM handling: explicit null promotes this record to a base unit.
    if fields_set and "base_uom_id" in fields_set:
        base_id = data.get("base_uom_id")
        if base_id is None:
            existing = await repo.base_for_category(uom.category, exclude_id=uom.id)
            if existing is not None:
                raise ConflictError(
                    f"Category {uom.category} already has a base unit ({existing.code})."
                )
        else:
            if base_id == uom.id:
                raise ValidationError(
                    "A unit cannot be its own base unit",
                    field_errors={"base_uom_id": "Invalid base unit"},
                )
            await _validate_base(repo, base_id, category=uom.category)


async def serialize_uom(session: AsyncSession, uom: UnitOfMeasure) -> dict:
    """uom_to_out plus the live product-usage count."""
    usage = await UomRepository(session).count_product_usage(uom.id)
    return uom_to_out(uom, product_usage_count=usage)


# ------------------------------------------------------------ entity specs

BRAND_SETUP = SetupSpec(
    key="brand",
    label="Brand",
    model=Brand,
    prefix="/brands",
    tag="brands",
    perms=SetupPerms(
        view="brand.view", create="brand.create", update="brand.update", delete="brand.delete"
    ),
    out_schema=BrandOut,
    create_schema=BrandCreate,
    update_schema=BrandUpdate,
    search_fields=("code", "name"),
    order_by=("name",),
    ref_checks=(
        SetupRefCheck(
            model=Product,
            attrs=("brand_id",),
            message="Cannot delete this brand because products reference it.",
        ),
    ),
)

CATEGORY_SETUP = SetupSpec(
    key="category",
    label="Category",
    model=Category,
    prefix="/categories",
    tag="categories",
    perms=SetupPerms(
        view="category.view", create="category.create", update="category.update", delete="category.delete"
    ),
    out_schema=CategoryOut,
    create_schema=CategoryCreate,
    update_schema=CategoryUpdate,
    search_fields=("code", "name"),
    order_by=("name",),
    ref_checks=(
        SetupRefCheck(
            model=Product,
            attrs=("category_id",),
            message="Cannot delete this category because products reference it.",
        ),
    ),
)

CUSTOMER_SETUP = SetupSpec(
    key="customer",
    label="Customer",
    model=Customer,
    prefix="/customers",
    tag="customers",
    perms=SetupPerms(
        view="customer.view", create="customer.create", update="customer.update", delete="customer.delete"
    ),
    out_schema=CustomerOut,
    create_schema=CustomerCreate,
    update_schema=CustomerUpdate,
    search_fields=("name", "code", "phone"),
    order_by=("name",),
    auto_code=lambda session: allocate_document_number(session, "CUSTOMER"),
    locked_update=lambda item: (
        "The walk-in customer is a system record and cannot be edited"
        if item.is_walk_in else None
    ),
    locked_delete=lambda item: (
        "The walk-in customer cannot be deleted" if item.is_walk_in else None
    ),
    map_payload=party_map_payload,
    ref_checks=(
        SetupRefCheck(
            model=CustomerDebt,
            attrs=("customer_id",),
            message="Cannot delete this customer because debt history exists.",
        ),
        SetupRefCheck(
            model=Sale,
            attrs=("customer_id",),
            message="Cannot delete this customer because sales history exists.",
        ),
        SetupRefCheck(
            model=Payment,
            attrs=("customer_id",),
            message="Cannot delete this customer because payment history exists.",
        ),
    ),
)

SUPPLIER_SETUP = SetupSpec(
    key="supplier",
    label="Supplier",
    model=Supplier,
    prefix="/suppliers",
    tag="suppliers",
    perms=SetupPerms(
        view="supplier.view", create="supplier.create", update="supplier.update", delete="supplier.delete"
    ),
    out_schema=SupplierOut,
    create_schema=SupplierCreate,
    update_schema=SupplierUpdate,
    search_fields=("name", "code", "phone"),
    order_by=("name",),
    auto_code=lambda session: allocate_document_number(session, "SUPPLIER"),
    map_payload=party_map_payload,
    ref_checks=(
        SetupRefCheck(
            model=SupplierDebt,
            attrs=("supplier_id",),
            message="Cannot delete this supplier because debt history exists.",
        ),
        SetupRefCheck(
            model=StockTransaction,
            attrs=("supplier_id",),
            message="Cannot delete this supplier because purchase history exists.",
        ),
        SetupRefCheck(
            model=PurchaseReturn,
            attrs=("supplier_id",),
            message="Cannot delete this supplier because purchase return history exists.",
        ),
        SetupRefCheck(
            model=Payment,
            attrs=("supplier_id",),
            message="Cannot delete this supplier because payment history exists.",
        ),
    ),
)

UOM_SETUP = SetupSpec(
    key="uom",
    label="Unit of measure",
    model=UnitOfMeasure,
    prefix="/uoms",
    tag="uoms",
    perms=SetupPerms(
        view="uom.view", create="uom.create", update="uom.update", delete="uom.delete"
    ),
    out_schema=UomOut,  # wraps the uom_to_out dict (camelCase aliases)
    create_schema=UomCreate,
    update_schema=UomUpdate,
    search_fields=("code", "name", "symbol"),
    order_by=("category", "code"),
    eager=_eager_base_unit,
    nullable_updatable=frozenset({"base_uom_id", "symbol", "description"}),
    validate=validate_uom,
    serialize=serialize_uom,
    ref_checks=(
        SetupRefCheck(
            model=Product,
            attrs=("base_uom_id", "purchase_uom_id", "sale_uom_id"),
            message="Cannot delete this unit of measure because products use it.",
        ),
        SetupRefCheck(
            model=ProductUomPrice,
            attrs=("uom_id",),
            message="Cannot delete this unit of measure because product UOM prices use it.",
        ),
        SetupRefCheck(
            model=UnitOfMeasure,
            attrs=("base_uom_id",),
            message=(
                "Cannot delete this unit of measure because other units convert "
                "through it. Reassign them first."
            ),
        ),
    ),
    # list, options and detail carry UOM filters / eager base loading, so the
    # domain re-implements them (in router.py, registered before /{item_id})
    custom_routes=frozenset({"list", "options", "get"}),
)

SETUP_SPECS: dict[str, SetupSpec] = {
    spec.key: spec
    for spec in (BRAND_SETUP, CATEGORY_SETUP, CUSTOMER_SETUP, SUPPLIER_SETUP, UOM_SETUP)
}


# --------------------------------------------- customer debt domain logic


class CustomerService:
    """Customer debt/payment flows; master CRUD stays with SetupService."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, customer_id) -> Customer:
        customer = await self.session.get(Customer, customer_id)
        if customer is None:
            raise NotFoundError("Customer not found")
        return customer

    async def list_debts(self, customer_id) -> list[tuple[CustomerDebt, object]]:
        """Open/all debts of one customer with the invoice (sale) date so every
        row shows Date + Invoice No (spec: Setup detail tables)."""
        customer = await self.get(customer_id)
        result = await self.session.execute(
            select(CustomerDebt, Sale.sale_date)
            .join(Sale, Sale.id == CustomerDebt.sale_id)
            .where(CustomerDebt.customer_id == customer.id)
            # Oldest first so the list agrees with pay_open_debts (oldest settled first).
            .order_by(CustomerDebt.created_at.asc(), CustomerDebt.id.asc())
        )
        return [(debt, sale_date) for debt, sale_date in result.all()]

    async def purchase_history(self, customer_id, *, page: int, limit: int):
        from sqlalchemy import func

        customer = await self.get(customer_id)
        count_stmt = (
            select(func.count()).select_from(Sale).where(Sale.customer_id == customer.id)
        )
        total = (await self.session.execute(count_stmt)).scalar_one()
        stmt = (
            select(Sale)
            .where(Sale.customer_id == customer.id)
            .order_by(Sale.sale_date.desc())
            .offset((page - 1) * limit)
            .limit(limit)
        )
        rows = await self.session.execute(stmt)
        return [
            {
                "id": str(sale.id),
                "invoice_no": sale.invoice_no,
                "sale_date": sale.sale_date.isoformat(),
                "grand_total": str(sale.grand_total),
                "paid_amount": str(sale.paid_amount),
                "debt_amount": str(sale.debt_amount),
                "payment_status": sale.payment_status,
                "sale_status": sale.sale_status,
                "currency": sale.currency,
            }
            for sale in rows.scalars().all()
        ], int(total)

    async def pay_debt(self, customer_id, debt_id, payload, *, actor) -> Payment:
        """Canonical customer-debt payment: locks the debt row, rejects
        overpayment, and records an immutable payment transaction."""
        from app.modules.accounting.service import assert_period_open

        # A payment posts in the CURRENT open period even when the original
        # sale date is old (spec §5 accounting periods).
        await assert_period_open(
            self.session, on_date=datetime.now(timezone.utc), entity="Customer debt payment"
        )
        customer = await self.get(customer_id)
        result = await self.session.execute(
            select(CustomerDebt)
            .where(CustomerDebt.id == debt_id, CustomerDebt.customer_id == customer.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        debt = result.scalar_one_or_none()
        if debt is None:
            raise NotFoundError("Debt not found for this customer")
        if debt.status == "PAID" or debt.remaining_amount <= 0:
            raise ConflictError("This debt is already settled")

        amount = Decimal(payload.amount).quantize(Decimal("0.01"))
        # Cross-currency tender: the debt stays in its document currency; the
        # tender snapshot records the money actually handed over.
        from app.shared.money import resolve_tender

        tender = resolve_tender(
            document_currency=debt.currency,
            amount=amount,
            exchange_rate=payload.exchange_rate or debt.exchange_rate,
            payment_currency=payload.payment_currency,
            tendered_amount=payload.tendered_amount,
        )
        amount = tender.document_amount
        if amount <= 0:
            raise ValidationError("Payment must be greater than zero", field_errors={"amount": "Invalid amount"})
        if amount > debt.remaining_amount:
            raise ValidationError(
                f"Payment exceeds the remaining debt ({debt.remaining_amount})",
                field_errors={"amount": "Overpayment rejected"},
            )

        payment = Payment(
            payment_no=await allocate_document_number(self.session, "CUSTOMER_DEBT_PAYMENT"),
            sale_id=debt.sale_id,
            customer_id=customer.id,
            customer_debt_id=debt.id,
            payment_type="CUSTOMER_DEBT_PAYMENT",
            payment_method=payload.payment_method,
            amount=amount,
            currency=debt.currency,
            exchange_rate=tender.exchange_rate,
            document_currency=tender.document_currency,
            tendered_currency=tender.tendered_currency,
            tendered_amount=tender.tendered_amount,
            reference_no=payload.reference_no,
            note=payload.note,
            created_by=actor.id,
        )
        self.session.add(payment)
        await self.session.flush()

        debt.paid_amount = debt.paid_amount + amount
        debt.remaining_amount = debt.remaining_amount - amount
        debt.status = "PAID" if debt.remaining_amount == 0 else "PARTIAL"

        await record_audit(
            self.session,
            action="customer_debt_payment",
            module="customers",
            user_id=actor.id,
            entity_type="customer_debt",
            entity_id=debt.id,
            new_values={
                "payment_no": payment.payment_no,
                "amount": str(amount),
                "remaining": str(debt.remaining_amount),
            },
        )
        await self.session.commit()
        await self._queue_payment_notify(payment, debt=debt, customer=customer, amount=amount, actor=actor)
        return payment

    async def pay_open_debts(self, customer_id, payload, *, actor) -> list[Payment]:
        """Customer-level payment (no debt id chosen by the caller): settles
        open debts oldest-first in ONE transaction. Overpayment is rejected —
        there is no customer credit account."""
        from app.modules.accounting.service import assert_period_open

        await assert_period_open(
            self.session, on_date=datetime.now(timezone.utc), entity="Customer debt payment"
        )
        customer = await self.get(customer_id)
        result = await self.session.execute(
            select(CustomerDebt)
            .where(
                CustomerDebt.customer_id == customer.id,
                CustomerDebt.remaining_amount > 0,
            )
            .order_by(CustomerDebt.created_at.asc(), CustomerDebt.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        open_debts = list(result.scalars().all())
        total_outstanding = sum((debt.remaining_amount for debt in open_debts), Decimal("0.00"))
        # One payment applies oldest-first across debts; mixed document
        # currencies would make that allocation ambiguous, so require per-debt
        # payments instead of guessing an exchange rate per row.
        currencies = {str(debt.currency or "USD") for debt in open_debts}
        if len(currencies) > 1:
            raise ValidationError(
                "Open debts use different currencies; pay each invoice separately",
                field_errors={"amount": "Mixed currency debts"},
            )

        amount = Decimal(payload.amount).quantize(Decimal("0.01"))
        if amount <= 0:
            raise ValidationError("Payment must be greater than zero", field_errors={"amount": "Invalid amount"})
        from app.shared.money import resolve_tender

        document_currency = next(iter(currencies), "USD")
        debt_rate = open_debts[0].exchange_rate if open_debts else Decimal("1")
        tender = resolve_tender(
            document_currency=document_currency,
            amount=amount,
            exchange_rate=payload.exchange_rate or debt_rate,
            payment_currency=payload.payment_currency,
            tendered_amount=payload.tendered_amount,
        )
        amount = tender.document_amount
        if amount > total_outstanding:
            raise ValidationError(
                f"Payment exceeds the total outstanding debt ({total_outstanding})",
                field_errors={"amount": "Overpayment rejected"},
            )

        payments: list[Payment] = []
        to_apply = amount
        remaining_tender = tender.tendered_amount
        for debt in open_debts:
            if to_apply <= 0:
                break
            applied = min(to_apply, debt.remaining_amount)
            row_tender = resolve_tender(
                document_currency=debt.currency,
                amount=applied,
                exchange_rate=tender.exchange_rate,
                payment_currency=tender.tendered_currency,
            )
            if row_tender.tendered_amount > remaining_tender:
                row_tender = resolve_tender(
                    document_currency=debt.currency,
                    amount=applied,
                    exchange_rate=tender.exchange_rate,
                    payment_currency=tender.tendered_currency,
                    tendered_amount=remaining_tender,
                )
            remaining_tender -= row_tender.tendered_amount
            payment = Payment(
                payment_no=await allocate_document_number(self.session, "CUSTOMER_DEBT_PAYMENT"),
                sale_id=debt.sale_id,
                customer_id=customer.id,
                customer_debt_id=debt.id,
                payment_type="CUSTOMER_DEBT_PAYMENT",
                payment_method=payload.payment_method,
                amount=applied,
                currency=debt.currency,
                exchange_rate=row_tender.exchange_rate,
                document_currency=row_tender.document_currency,
                tendered_currency=row_tender.tendered_currency,
                tendered_amount=row_tender.tendered_amount,
                reference_no=payload.reference_no,
                note=payload.note,
                created_by=actor.id,
            )
            self.session.add(payment)
            await self.session.flush()

            debt.paid_amount = debt.paid_amount + applied
            debt.remaining_amount = debt.remaining_amount - applied
            debt.status = "PAID" if debt.remaining_amount == 0 else "PARTIAL"
            payments.append(payment)
            to_apply -= applied

        await record_audit(
            self.session,
            action="customer_debt_payment",
            module="customers",
            user_id=actor.id,
            entity_type="customer_debt",
            entity_id=payments[0].customer_debt_id,
            new_values={
                "payments": [p.payment_no for p in payments],
                "amount": str(amount),
                "allocation": "oldest_first",
            },
        )
        await self.session.commit()
        for payment in payments:
            debt = next(d for d in open_debts if d.id == payment.customer_debt_id)
            await self._queue_payment_notify_safe(payment, debt=debt, customer=customer, amount=payment.amount, actor=actor)
        return payments

    async def _queue_payment_notify_safe(self, payment, **kwargs) -> None:
        try:
            await self._queue_payment_notify(payment, **kwargs)
        except Exception:
            logger.exception("Telegram payment notify hook failed")

    async def _queue_payment_notify(self, payment, *, debt, customer, amount, actor) -> None:
        """Best-effort Telegram debt-payment text after a committed payment
        (spec §3.6.2). Never raises after the transaction has committed."""
        from app.shared.telegram.service import notify_payment_text

        await notify_payment_text(
            self.session,
            invoice_no=debt.invoice_no,
            payment_no=payment.payment_no,
            customer=customer.name,
            total=debt.original_amount,
            paid=amount,
            payment_method=payment.payment_method,
            remaining=debt.remaining_amount,
            cashier=actor.full_name,
            currency=debt.currency,
        )

    async def list_debt_payments(self, customer_id, debt_id) -> list[Payment]:
        """Immutable payment history for one customer debt (deposit + payments)."""
        customer = await self.get(customer_id)
        result = await self.session.execute(
            select(CustomerDebt)
            .where(CustomerDebt.id == debt_id, CustomerDebt.customer_id == customer.id)
        )
        debt = result.scalar_one_or_none()
        if debt is None:
            raise NotFoundError("Debt not found for this customer")
        rows = await self.session.execute(
            select(Payment)
            .where(Payment.customer_debt_id == debt.id)
            .order_by(Payment.created_at.asc())
        )
        return list(rows.scalars().all())

    async def list_payments(self, customer_id) -> list[Payment]:
        """All debt payments of one customer, newest first."""
        customer = await self.get(customer_id)
        rows = await self.session.execute(
            select(Payment)
            .where(Payment.customer_id == customer.id)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
        )
        return list(rows.scalars().all())


# --------------------------------------------- supplier debt domain logic


class SupplierService:
    """Supplier debt/payment flows; master CRUD stays with SetupService."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, supplier_id) -> Supplier:
        from app.modules.setups.models import Supplier as SupplierModel

        supplier = await self.session.get(SupplierModel, supplier_id)
        if supplier is None:
            raise NotFoundError("Supplier not found")
        return supplier

    async def list_debts(self, supplier_id) -> list[tuple[SupplierDebt, object]]:
        """All debts of one supplier with the purchase (stock-in) date so every
        row shows Date + Document No (spec: Setup detail tables)."""
        supplier = await self.get(supplier_id)
        result = await self.session.execute(
            select(SupplierDebt, StockTransaction.transaction_date)
            .join(StockTransaction, StockTransaction.id == SupplierDebt.stock_transaction_id)
            .where(SupplierDebt.supplier_id == supplier.id)
            # Oldest first so the list agrees with pay_open_debts (oldest settled first).
            .order_by(SupplierDebt.created_at.asc(), SupplierDebt.id.asc())
        )
        return [(debt, transaction_date) for debt, transaction_date in result.all()]

    async def pay_debt(self, supplier_id, debt_id, payload, *, actor) -> Payment:
        """Canonical supplier-debt payment: locks the debt row, rejects
        overpayment, and records an immutable payment transaction."""
        from app.modules.accounting.service import assert_period_open

        await assert_period_open(
            self.session, on_date=datetime.now(timezone.utc), entity="Supplier debt payment"
        )
        supplier = await self.get(supplier_id)
        result = await self.session.execute(
            select(SupplierDebt)
            .where(SupplierDebt.id == debt_id, SupplierDebt.supplier_id == supplier.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        debt = result.scalar_one_or_none()
        if debt is None:
            raise NotFoundError("Debt not found for this supplier")
        if debt.status == "PAID" or debt.remaining_amount <= 0:
            raise ConflictError("This debt is already settled")

        amount = Decimal(payload.amount).quantize(Decimal("0.01"))
        from app.shared.money import resolve_tender

        tender = resolve_tender(
            document_currency=debt.currency,
            amount=amount,
            exchange_rate=payload.exchange_rate or debt.exchange_rate,
            payment_currency=payload.payment_currency,
            tendered_amount=payload.tendered_amount,
        )
        amount = tender.document_amount
        if amount <= 0:
            raise ValidationError("Payment must be greater than zero", field_errors={"amount": "Invalid amount"})
        if amount > debt.remaining_amount:
            raise ValidationError(
                f"Payment exceeds the remaining debt ({debt.remaining_amount})",
                field_errors={"amount": "Overpayment rejected"},
            )

        payment = Payment(
            payment_no=await allocate_document_number(self.session, "SUPPLIER_DEBT_PAYMENT"),
            sale_id=None,
            supplier_id=supplier.id,
            supplier_debt_id=debt.id,
            payment_type="SUPPLIER_DEBT_PAYMENT",
            payment_method=payload.payment_method,
            amount=amount,
            currency=debt.currency,
            exchange_rate=tender.exchange_rate,
            document_currency=tender.document_currency,
            tendered_currency=tender.tendered_currency,
            tendered_amount=tender.tendered_amount,
            reference_no=payload.reference_no,
            note=payload.note,
            created_by=actor.id,
        )
        self.session.add(payment)
        await self.session.flush()

        debt.paid_amount = debt.paid_amount + amount
        debt.remaining_amount = debt.remaining_amount - amount
        debt.status = "PAID" if debt.remaining_amount == 0 else "PARTIAL"

        await record_audit(
            self.session,
            action="supplier_debt_payment",
            module="suppliers",
            user_id=actor.id,
            entity_type="supplier_debt",
            entity_id=debt.id,
            new_values={
                "payment_no": payment.payment_no,
                "amount": str(amount),
                "remaining": str(debt.remaining_amount),
            },
        )
        await self.session.commit()

        # Telegram supplier-payment text strictly AFTER commit (best effort).
        from app.shared.telegram.service import notify_supplier_payment_text

        await notify_supplier_payment_text(
            self.session,
            document_no=debt.document_no,
            payment_no=payment.payment_no,
            supplier=supplier.name,
            total=debt.original_amount,
            paid=amount,
            payment_method=payment.payment_method,
            remaining=debt.remaining_amount,
            cashier=actor.full_name,
            currency=debt.currency,
        )
        return payment

    async def pay_open_debts(self, supplier_id, payload, *, actor) -> list[Payment]:
        """Supplier-level payment (no debt id chosen by the caller): settles
        open debts oldest-first in ONE transaction. Overpayment is rejected."""
        from app.modules.accounting.service import assert_period_open

        await assert_period_open(
            self.session, on_date=datetime.now(timezone.utc), entity="Supplier debt payment"
        )
        supplier = await self.get(supplier_id)
        result = await self.session.execute(
            select(SupplierDebt)
            .where(
                SupplierDebt.supplier_id == supplier.id,
                SupplierDebt.remaining_amount > 0,
            )
            .order_by(SupplierDebt.created_at.asc(), SupplierDebt.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        open_debts = list(result.scalars().all())
        total_outstanding = sum((debt.remaining_amount for debt in open_debts), Decimal("0.00"))
        currencies = {str(debt.currency or "USD") for debt in open_debts}
        if len(currencies) > 1:
            raise ValidationError(
                "Open debts use different currencies; pay each purchase separately",
                field_errors={"amount": "Mixed currency debts"},
            )

        amount = Decimal(payload.amount).quantize(Decimal("0.01"))
        if amount <= 0:
            raise ValidationError("Payment must be greater than zero", field_errors={"amount": "Invalid amount"})
        from app.shared.money import resolve_tender

        document_currency = next(iter(currencies), "USD")
        debt_rate = open_debts[0].exchange_rate if open_debts else Decimal("1")
        tender = resolve_tender(
            document_currency=document_currency,
            amount=amount,
            exchange_rate=payload.exchange_rate or debt_rate,
            payment_currency=payload.payment_currency,
            tendered_amount=payload.tendered_amount,
        )
        amount = tender.document_amount
        if amount > total_outstanding:
            raise ValidationError(
                f"Payment exceeds the total outstanding debt ({total_outstanding})",
                field_errors={"amount": "Overpayment rejected"},
            )

        payments: list[Payment] = []
        to_apply = amount
        remaining_tender = tender.tendered_amount
        for debt in open_debts:
            if to_apply <= 0:
                break
            applied = min(to_apply, debt.remaining_amount)
            row_tender = resolve_tender(
                document_currency=debt.currency,
                amount=applied,
                exchange_rate=tender.exchange_rate,
                payment_currency=tender.tendered_currency,
            )
            if row_tender.tendered_amount > remaining_tender:
                row_tender = resolve_tender(
                    document_currency=debt.currency,
                    amount=applied,
                    exchange_rate=tender.exchange_rate,
                    payment_currency=tender.tendered_currency,
                    tendered_amount=remaining_tender,
                )
            remaining_tender -= row_tender.tendered_amount
            payment = Payment(
                payment_no=await allocate_document_number(self.session, "SUPPLIER_DEBT_PAYMENT"),
                sale_id=None,
                supplier_id=supplier.id,
                supplier_debt_id=debt.id,
                payment_type="SUPPLIER_DEBT_PAYMENT",
                payment_method=payload.payment_method,
                amount=applied,
                currency=debt.currency,
                exchange_rate=row_tender.exchange_rate,
                document_currency=row_tender.document_currency,
                tendered_currency=row_tender.tendered_currency,
                tendered_amount=row_tender.tendered_amount,
                reference_no=payload.reference_no,
                note=payload.note,
                created_by=actor.id,
            )
            self.session.add(payment)
            await self.session.flush()

            debt.paid_amount = debt.paid_amount + applied
            debt.remaining_amount = debt.remaining_amount - applied
            debt.status = "PAID" if debt.remaining_amount == 0 else "PARTIAL"
            payments.append(payment)
            to_apply -= applied

        await record_audit(
            self.session,
            action="supplier_debt_payment",
            module="suppliers",
            user_id=actor.id,
            entity_type="supplier_debt",
            entity_id=payments[0].supplier_debt_id,
            new_values={
                "payments": [p.payment_no for p in payments],
                "amount": str(amount),
                "allocation": "oldest_first",
            },
        )
        await self.session.commit()

        # Telegram supplier-payment summary AFTER commit (best effort).
        from app.shared.telegram.service import notify_supplier_payment_text

        await notify_supplier_payment_text(
            self.session,
            document_no=payments[0].payment_no if len(payments) == 1 else None,
            payment_no=", ".join(p.payment_no for p in payments),
            supplier=supplier.name,
            total=total_outstanding,
            paid=amount,
            payment_method=payload.payment_method,
            remaining=total_outstanding - amount,
            cashier=actor.full_name,
            currency=open_debts[0].currency if open_debts else "USD",
        )
        return payments

    async def list_debt_payments(self, supplier_id, debt_id) -> list[Payment]:
        """Immutable payment history for one supplier debt."""
        supplier = await self.get(supplier_id)
        result = await self.session.execute(
            select(SupplierDebt)
            .where(SupplierDebt.id == debt_id, SupplierDebt.supplier_id == supplier.id)
        )
        debt = result.scalar_one_or_none()
        if debt is None:
            raise NotFoundError("Debt not found for this supplier")
        rows = await self.session.execute(
            select(Payment)
            .where(Payment.supplier_debt_id == debt.id)
            .order_by(Payment.created_at.asc())
        )
        return list(rows.scalars().all())

    async def list_payments(self, supplier_id) -> list[Payment]:
        """All debt payments of one supplier, newest first."""
        supplier = await self.get(supplier_id)
        rows = await self.session.execute(
            select(Payment)
            .where(Payment.supplier_id == supplier.id)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
        )
        return list(rows.scalars().all())


async def create_supplier_debt_for_stock_in(
    session: AsyncSession,
    *,
    supplier_id,
    stock_transaction_id,
    document_no: str,
    original_amount,
    paid_amount,
    currency: str = "USD",
    exchange_rate=1,
) -> SupplierDebt:
    """Public interface: stock-in transactions create supplier debts in their
    own transaction when the purchase is not fully paid. The debt inherits the
    source document's currency AND exchange rate so KHR debts are never
    normalized as USD in reports."""
    from app.modules.setups.models import Supplier as SupplierModel

    supplier = await session.get(SupplierModel, supplier_id)
    if supplier is None:
        raise NotFoundError("Supplier not found")

    original = Decimal(original_amount).quantize(Decimal("0.01"))
    paid = min(Decimal(paid_amount).quantize(Decimal("0.01")), original)
    remaining = original - paid
    rate = Decimal(str(exchange_rate if exchange_rate is not None else 1))
    if rate <= 0:
        rate = Decimal("1")
    debt = SupplierDebt(
        supplier_id=supplier.id,
        stock_transaction_id=stock_transaction_id,
        document_no=document_no,
        original_amount=original,
        paid_amount=paid,
        remaining_amount=remaining,
        due_date=None,
        currency=currency,
        exchange_rate=rate,
        status="UNPAID" if paid == 0 else "PARTIAL",
    )
    session.add(debt)
    await session.flush()
    return debt


# ------------------------------------------------- UOM conversion & seeding


class UomService:
    """UOM quantity conversion calculator (spec §2.1.3)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = UomRepository(session)

    async def convert(self, *, from_uom_id: uuid.UUID, to_uom_id: uuid.UUID, quantity) -> dict:
        from_uom = await self._get(from_uom_id)
        to_uom = await self._get(to_uom_id)
        if from_uom.category != to_uom.category:
            raise ValidationError(
                f"Cannot convert {from_uom.code} ({from_uom.category}) to "
                f"{to_uom.code} ({to_uom.category}): incompatible categories.",
                field_errors={"to_uom_id": "Incompatible UOM category"},
            )
        converted = (quantity * from_uom.conversion_factor) / to_uom.conversion_factor
        return {
            "quantity": quantity,
            "converted": converted,
            "from_uom_id": from_uom.id,
            "to_uom_id": to_uom.id,
            "category": from_uom.category,
        }

    async def _get(self, uom_id: uuid.UUID) -> UnitOfMeasure:
        uom = await self.repo.get_with_base(uom_id)
        if uom is None:
            raise NotFoundError("Unit of measure not found")
        return uom


# (code, name, category, symbol, conversion_factor, decimal_precision, base_code)
DEFAULT_UOMS: tuple[tuple[str, str, str, str, Decimal, int, str | None], ...] = (
    ("PCS", "Piece", "QUANTITY", "pcs", Decimal("1"), 0, None),
    ("BOX", "Box", "QUANTITY", "box", Decimal("1"), 0, "PCS"),
    ("PACK", "Pack", "QUANTITY", "pack", Decimal("1"), 0, "PCS"),
    ("CASE", "Case", "QUANTITY", "case", Decimal("1"), 0, "PCS"),
    ("KG", "Kilogram", "WEIGHT", "kg", Decimal("1"), 3, None),
    ("G", "Gram", "WEIGHT", "g", Decimal("0.001"), 3, "KG"),
    ("TON", "Tonne", "WEIGHT", "t", Decimal("1000"), 3, "KG"),
    ("M", "Meter", "LENGTH", "m", Decimal("1"), 3, None),
    ("MM", "Millimeter", "LENGTH", "mm", Decimal("0.001"), 3, "M"),
    ("CM", "Centimeter", "LENGTH", "cm", Decimal("0.01"), 3, "M"),
    ("INCH", "Inch", "LENGTH", "in", Decimal("0.0254"), 4, "M"),
    ("FT", "Foot", "LENGTH", "ft", Decimal("0.3048"), 4, "M"),
    ("M2", "Square Meter", "AREA", "m²", Decimal("1"), 4, None),
    ("MM2", "Square Millimeter", "AREA", "mm²", Decimal("0.000001"), 6, "M2"),
    ("CM2", "Square Centimeter", "AREA", "cm²", Decimal("0.0001"), 4, "M2"),
    ("IN2", "Square Inch", "AREA", "in²", Decimal("0.00064516"), 6, "M2"),
    ("FT2", "Square Foot", "AREA", "ft²", Decimal("0.09290304"), 6, "M2"),
    ("L", "Liter", "VOLUME", "L", Decimal("1"), 3, None),
    ("ML", "Milliliter", "VOLUME", "ml", Decimal("0.001"), 3, "L"),
    ("M3", "Cubic Meter", "VOLUME", "m³", Decimal("1000"), 3, "L"),
)


async def seed_default_uoms(session) -> None:
    """Insert the default UOM catalog when the table is empty (idempotent).

    Shared by `app.seed` (tests / manual bootstrap); the Alembic migration
    keeps its own copy so it stays self-contained and reproducible.
    """
    existing = await session.scalar(select(UnitOfMeasure.id).limit(1))
    if existing is not None:
        return

    by_code: dict[str, UnitOfMeasure] = {}
    for code, name, category, symbol, factor, precision, base_code in DEFAULT_UOMS:
        if base_code is not None:
            continue
        uom = UnitOfMeasure(
            code=code,
            name=name,
            symbol=symbol,
            category=category,
            conversion_factor=factor,
            decimal_precision=precision,
        )
        session.add(uom)
        by_code[code] = uom
    await session.flush()

    for code, name, category, symbol, factor, precision, base_code in DEFAULT_UOMS:
        if base_code is None:
            continue
        session.add(
            UnitOfMeasure(
                code=code,
                name=name,
                symbol=symbol,
                category=category,
                base_uom_id=by_code[base_code].id,
                conversion_factor=factor,
                decimal_precision=precision,
            )
        )
    await session.flush()
