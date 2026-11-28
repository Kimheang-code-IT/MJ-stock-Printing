from __future__ import annotations

import uuid
import logging
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AccessDeniedError, ConflictError, NotFoundError, ValidationError
from app.core.permissions import user_has_permission
from app.modules.auth.models import User
from app.modules.setups.models import Brand, Category, SupplierDebt, ProductUomPrice, UnitOfMeasure
from app.shared.lifecycle import assert_inactive_for_delete
from app.modules.stock.models import (
    Product,
    PurchaseReturn,
    PurchaseReturnItem,
    StockBalance,
    StockMovement,
    StockTransaction,
    StockTransactionItem,
)
from app.modules.stock.repository import ProductRepository, product_to_out
from app.modules.stock.schemas import (
    AdjustmentItem,
    DamageItem,
    MovementOut,
    OperationItemOut,
    PurchaseReturnItemOut,
    PurchaseReturnOut,
    StockAdjustmentRequest,
    StockDamageRequest,
    StockInItem,
    StockInRequest,
    StockOperationOut,
)
from app.shared.audit.service import record_audit
from app.shared.documents import allocate_document_number


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ProductService:
    """Product master data. Stock quantities are never edited here — only the
    canonical stock mutation service may change balances."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ProductRepository(session)

    async def list(
        self, *, q, category_id, brand_id=None, status, page, limit, sort=None
    ) -> tuple[list[dict], int]:
        products, total = await self.repo.list(
            q=q, category_id=category_id, brand_id=brand_id, status=status, page=page, limit=limit, sort=sort
        )
        grouped = await self.repo.aggregate_movements([p.id for p in products])
        return [product_to_out(p, grouped=grouped) for p in products], total

    async def get(self, product_id: uuid.UUID) -> dict:
        product = await self.repo.get(product_id)
        if product is None:
            raise NotFoundError("Product not found")
        grouped = await self.repo.aggregate_movements([product.id])
        return product_to_out(product, grouped=grouped)

    async def create(self, payload, *, actor: User) -> dict:
        if payload.sku and await self.repo.get_by_sku(payload.sku):
            raise ConflictError("A product with this SKU already exists")
        await self._validate_category(payload.category_id)
        await self._validate_brand(payload.brand_id)
        await self._validate_supplier(payload.supplier_id)

        data = payload.model_dump()
        opening_stock = data.pop("opening_stock", Decimal("0"))
        uom_prices = data.pop("uom_prices", []) or []
        await self._validate_uom_setup(
            data.get("base_uom_id"),
            purchase_uom_id=data.get("purchase_uom_id"),
            sale_uom_id=data.get("sale_uom_id"),
            uom_prices=uom_prices,
        )

        product = Product(**data)
        product.uom_prices = [self._uom_price_row(row) for row in uom_prices]
        self.session.add(product)
        await self.session.flush()
        await self.repo.ensure_balance(product.id)
        await StockOperationService(self.session).set_opening_stock(product, opening_stock, actor=actor)
        await self.session.commit()
        await self.session.refresh(
            product,
            attribute_names=[
                "category_ref",
                "brand_ref",
                "supplier_ref",
                "balance",
                "base_uom_ref",
                "purchase_uom_ref",
                "sale_uom_ref",
                "uom_prices",
            ],
        )
        return await self.get(product.id)

    async def update(self, product_id: uuid.UUID, payload, *, actor: User) -> dict:
        product = await self.repo.get(product_id)
        if product is None:
            raise NotFoundError("Product not found")

        changes = payload.model_dump(exclude_unset=True, exclude_none=True)
        opening_stock = changes.pop("opening_stock", None)
        # image_object_key=None explicitly clears the product image.
        if "image_object_key" in payload.model_fields_set and payload.image_object_key is None:
            changes["image_object_key"] = None
        # supplier_id=None explicitly clears the product's default supplier.
        if "supplier_id" in payload.model_fields_set and payload.supplier_id is None:
            changes["supplier_id"] = None
        # UOM fields: explicit nulls clear purchase/sale/base assignments.
        for uom_field in ("base_uom_id", "purchase_uom_id", "sale_uom_id"):
            if uom_field in payload.model_fields_set and getattr(payload, uom_field) is None:
                changes[uom_field] = None
        if "sku" in changes and changes["sku"] and changes["sku"] != product.sku:
            if await self.repo.get_by_sku(changes["sku"]):
                raise ConflictError("A product with this SKU already exists")
        if "category_id" in changes:
            await self._validate_category(changes["category_id"])
        if "brand_id" in changes:
            await self._validate_brand(changes["brand_id"])
        if changes.get("supplier_id") is not None:
            await self._validate_supplier(changes["supplier_id"])

        # UOM setup: when any UOM field is sent (or a full replacement set),
        # validate the whole resulting configuration together.
        uom_prices = changes.pop("uom_prices", None)
        replacing_prices = "uom_prices" in payload.model_fields_set
        if any(key in changes for key in ("base_uom_id", "purchase_uom_id", "sale_uom_id")) or replacing_prices:
            await self._validate_uom_setup(
                changes.get("base_uom_id", product.base_uom_id),
                purchase_uom_id=changes.get("purchase_uom_id", product.purchase_uom_id),
                sale_uom_id=changes.get("sale_uom_id", product.sale_uom_id),
                uom_prices=uom_prices if replacing_prices else None,
            )

        # Products keep a single cost/selling price; POS charges selling_price.
        price_changed = {"cost_price", "selling_price"} & set(changes)
        old_prices = (
            {
                "cost_price": str(product.cost_price),
                "selling_price": str(product.selling_price),
            }
            if price_changed
            else None
        )

        if opening_stock is not None:
            await StockOperationService(self.session).set_opening_stock(product, opening_stock, actor=actor)
        for key, value in changes.items():
            setattr(product, key, value)
        if replacing_prices:
            product.uom_prices = [self._uom_price_row(row) for row in (uom_prices or [])]
        await self.session.flush()

        if price_changed:
            await record_audit(
                self.session,
                action="price_changed",
                module="stock",
                user_id=actor.id,
                entity_type="product",
                entity_id=product.id,
                old_values=old_prices,
                new_values={
                    "cost_price": str(product.cost_price),
                    "selling_price": str(product.selling_price),
                },
            )
        await self.session.commit()
        await self.session.refresh(
            product,
            attribute_names=[
                "category_ref",
                "brand_ref",
                "supplier_ref",
                "balance",
                "base_uom_ref",
                "purchase_uom_ref",
                "sale_uom_ref",
                "uom_prices",
            ],
        )
        return await self.get(product.id)

    async def delete(self, product_id: uuid.UUID) -> None:
        product = await self.repo.get(product_id)
        if product is None:
            raise NotFoundError("Product not found")
        assert_inactive_for_delete(product.status, label="product")
        referenced = (
            await self.repo.count_movements(product.id)
            + await self.repo.count_sale_items(product.id)
            + await self.repo.count_transaction_items(product.id)
            + await self.repo.count_purchase_return_items(product.id)
        )
        if referenced > 0:
            raise ConflictError(
                "Cannot delete this product because stock, purchase, sale, or return "
                "history exists. Deactivate it instead."
            )
        balance = await self.repo.ensure_balance(product.id)
        if balance.quantity != 0:
            raise ConflictError(
                "Cannot delete this product because it still has stock. Deactivate it instead."
            )
        await self.session.delete(product)
        await self.session.commit()

    async def _validate_category(self, category_id) -> None:
        if category_id is None:
            return
        if await self.session.get(Category, category_id) is None:
            raise NotFoundError("Category not found")

    async def _validate_brand(self, brand_id) -> None:
        """Brand is optional, but when set it must exist."""
        if brand_id is None:
            return
        if await self.session.get(Brand, brand_id) is None:
            raise NotFoundError("Brand not found")

    async def _validate_supplier(self, supplier_id) -> None:
        """Default supplier is optional, but when set it must exist."""
        if supplier_id is None:
            return
        from app.modules.setups.models import Supplier

        if await self.session.get(Supplier, supplier_id) is None:
            raise NotFoundError("Supplier not found")

    async def _load_uom(self, uom_id, *, field: str) -> UnitOfMeasure | None:
        if uom_id is None:
            return None
        uom = await self.session.get(UnitOfMeasure, uom_id)
        if uom is None:
            raise NotFoundError("Unit of measure not found")
        return uom

    @staticmethod
    def _uom_price_row(row: dict) -> ProductUomPrice:
        return ProductUomPrice(
            uom_id=row["uom_id"],
            factor_to_base=row["factor_to_base"],
            sale_price=row["sale_price"],
            is_default_sale=bool(row.get("is_default_sale")),
        )

    async def _validate_uom_setup(
        self,
        base_uom_id,
        *,
        purchase_uom_id=None,
        sale_uom_id=None,
        uom_prices: list | None = None,
    ) -> None:
        """Validate the product's UOM configuration as a whole.

        Every assigned UOM must exist and be ACTIVE, and every purchase / sale /
        alternative UOM must belong to the same category as the base UOM
        (cross-category conversions such as kg -> m² are rejected).
        """
        base = await self._load_uom(base_uom_id, field="base_uom_id")
        seen: set = set()
        candidates: list[tuple] = [
            (purchase_uom_id, "purchase_uom_id"),
            (sale_uom_id, "sale_uom_id"),
        ]
        for row in uom_prices or []:
            candidates.append((row["uom_id"], "uom_prices"))
        for uom_id, field in candidates:
            if uom_id is None:
                continue
            uom = await self._load_uom(uom_id, field=field)
            if uom.id in seen:
                raise ValidationError(
                    "The same unit of measure cannot be assigned twice",
                    field_errors={field: "Duplicate UOM"},
                )
            seen.add(uom.id)
            if uom.id == base_uom_id:
                raise ValidationError(
                    "The base unit is already the product's base UOM; remove the duplicate.",
                    field_errors={field: "Duplicate UOM"},
                )
            if base is not None and uom.category != base.category:
                raise ValidationError(
                    f"{uom.code} ({uom.category}) is incompatible with the product's "
                    f"base unit {base.code} ({base.category}).",
                    field_errors={field: "Incompatible UOM category"},
                )

# ============================================================================
# Canonical stock mutation service
# ============================================================================
# Every stock change (stock in, adjustment, damage, POS sale, sale return)
# goes through apply_stock_movement. It locks the balance row, enforces
# availability unless negative stock is allowed, appends an immutable movement,
# and updates the materialized balance in the SAME transaction.

MOVEMENT_TYPES = {
    "STOCK_IN",
    "SALE",
    "SALE_RETURN",
    "PURCHASE_RETURN",
    "ADJUSTMENT_IN",
    "ADJUSTMENT_OUT",
    "DAMAGE",
}

FOUR = Decimal("0.0001")
TWO = Decimal("0.01")


def _q4(value) -> Decimal:
    return Decimal(value).quantize(FOUR)


def _q2(value) -> Decimal:
    return Decimal(value).quantize(TWO, rounding=ROUND_HALF_UP)


def _usd_unit_cost(amount, currency, exchange_rate) -> Decimal:
    """Convert a document-currency unit cost to the canonical cost currency
    (USD) using the document exchange rate (KHR per 1 USD). Cost ledgers
    (movements, balances, sale-item snapshots) are ALWAYS USD so a KHR
    purchase and a USD sale never contaminate each other (F2)."""
    value = Decimal(amount)
    rate = Decimal(exchange_rate or 1)
    if str(currency or "USD").upper() == "KHR" and rate > 0:
        return (value / rate).quantize(TWO, rounding=ROUND_HALF_UP)
    return value.quantize(TWO, rounding=ROUND_HALF_UP)


async def _lock_balance(session: AsyncSession, product_id) -> StockBalance:
    # populate_existing forces the identity-mapped instance to refresh from the
    # locked row: the caller may have eager-loaded a stale balance beforehand.
    result = await session.execute(
        select(StockBalance)
        .where(StockBalance.product_id == product_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    balance = result.scalar_one_or_none()
    if balance is None:
        balance = StockBalance(product_id=product_id, quantity=Decimal("0"), average_cost=Decimal("0.00"))
        session.add(balance)
        await session.flush()
    return balance


async def allow_negative_stock(session: AsyncSession) -> bool:
    from app.modules.administration import get_setting_value

    return bool(await get_setting_value(session, "pos", "allow_negative_stock", False))


async def apply_stock_movement(
    session: AsyncSession,
    *,
    product_id,
    movement_type: str,
    quantity_delta,
    unit_cost,
    reference_type: str,
    reference_id,
    created_by,
    document_no: str | None = None,
    note: str | None = None,
    allow_negative: bool | None = None,
) -> StockBalance:
    """Canonical stock mutation. Must run inside the caller's transaction."""
    if movement_type not in MOVEMENT_TYPES:
        raise ValidationError(f"Unknown movement type '{movement_type}'")

    delta = _q4(quantity_delta)
    if delta == 0:
        raise ValidationError("Stock movement quantity cannot be zero")

    balance = await _lock_balance(session, product_id)

    if delta < 0 and not allow_negative and balance.quantity + delta < 0:
        raise ConflictError(
            f"Insufficient stock: available {balance.quantity}, requested {abs(delta)}"
        )

    if movement_type == "STOCK_IN" and delta > 0 and balance.quantity >= 0:
        total_qty = balance.quantity + delta
        if total_qty > 0:
            weighted = (balance.quantity * balance.average_cost + delta * Decimal(unit_cost)) / total_qty
            balance.average_cost = weighted.quantize(TWO, rounding=ROUND_HALF_UP)
        else:
            balance.average_cost = Decimal(unit_cost).quantize(TWO, rounding=ROUND_HALF_UP)

    movement = StockMovement(
        product_id=product_id,
        movement_type=movement_type,
        quantity_delta=delta,
        unit_cost=Decimal(unit_cost).quantize(TWO, rounding=ROUND_HALF_UP),
        reference_type=reference_type,
        reference_id=reference_id,
        document_no=document_no,
        note=note,
        created_by=created_by,
    )
    session.add(movement)
    balance.quantity = _q4(balance.quantity + delta)
    await session.flush()
    return balance


class StockOperationService:
    """Transactional stock operations: stock in, adjustment, damage."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.products = ProductRepository(session)
        self.repo = self.products

    async def set_opening_stock(self, product: Product, target: Decimal, *, actor: User) -> None:
        """Set the opening contribution, appending only its delta in this transaction."""
        from app.modules.accounting.service import assert_period_open

        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"mj.opening_stock:{product.id}"},
        )
        previous = await self.session.scalar(
            select(func.coalesce(func.sum(StockMovement.quantity_delta), 0)).where(
                StockMovement.product_id == product.id,
                StockMovement.reference_type == "opening_stock",
            )
        )
        delta = _q4(target - previous)
        if delta == 0:
            return
        if not user_has_permission(actor, "stock.adjust"):
            raise AccessDeniedError("Opening stock changes require stock.adjust permission")
        await assert_period_open(self.session, on_date=_utc_now(), entity="Opening stock")
        balance = await _lock_balance(self.session, product.id)
        cost = balance.average_cost if balance.quantity > 0 else product.cost_price
        await apply_stock_movement(
            self.session, product_id=product.id,
            movement_type="STOCK_IN" if delta > 0 else "ADJUSTMENT_OUT",
            quantity_delta=delta, unit_cost=cost,
            reference_type="opening_stock", reference_id=product.id,
            created_by=actor.id, note=f"Opening stock changed from {previous} to {target}",
        )
        await record_audit(
            self.session, action="opening_stock_changed", module="stock",
            user_id=actor.id, entity_type="product", entity_id=product.id,
            old_values={"opening_stock": str(previous)},
            new_values={"opening_stock": str(target), "quantity_delta": str(delta)},
        )

    async def _get_product(self, product_id):
        product = await self.products.get(product_id)
        if product is None:
            raise NotFoundError("Product not found")
        return product

    @staticmethod
    def _resolve_date(value: datetime | None) -> datetime:
        return value or datetime.now(timezone.utc)

    async def _find_transaction_by_idempotency_key(self, key: str | None) -> StockTransaction | None:
        """The confirmed transaction already posted for this retry key."""
        if not key:
            return None
        result = await self.session.execute(
            select(StockTransaction).where(StockTransaction.idempotency_key == key)
        )
        return result.scalar_one_or_none()

    async def _stock_in_replay_out(self, transaction: StockTransaction) -> StockOperationOut:
        """Serialize an already-confirmed Stock In for an idempotent retry.

        Totals are rebuilt from the persisted lines; the paid amount comes
        from the linked supplier debt (or the full total when fully paid)."""
        from app.modules.pos.models import Payment as PaymentModel

        items = list(transaction.items)
        subtotal = sum((Decimal(item.line_total) for item in items), Decimal("0.00"))
        total = (subtotal + Decimal(transaction.tax_amount or 0)).quantize(TWO, rounding=ROUND_HALF_UP)
        result = await self.session.execute(
            select(SupplierDebt).where(SupplierDebt.stock_transaction_id == transaction.id)
        )
        debt = result.scalar_one_or_none()
        if debt is not None:
            paid = debt.paid_amount
        else:
            paid = total
        # De-duplicate any payment rows already recorded for this document.
        payment_total = Decimal("0.00")
        if transaction.supplier_id is not None:
            rows = await self.session.execute(
                select(PaymentModel.amount).where(
                    PaymentModel.supplier_id == transaction.supplier_id,
                    PaymentModel.reference_no == transaction.document_no,
                )
            )
            payment_total = sum((Decimal(r[0]) for r in rows.all()), Decimal("0.00"))
        return self._operation_out(
            transaction,
            items=items,
            total_amount=total,
            paid_amount=max(paid, payment_total),
            debt=debt,
        )

    async def _create_transaction(self, *, transaction_type, document_no, payload, actor) -> StockTransaction:
        transaction = StockTransaction(
            document_no=document_no,
            transaction_type=transaction_type,
            transaction_date=self._resolve_date(payload.transaction_date),
            reference_no=payload.reference_no,
            note=payload.note,
            status="CONFIRMED",
            created_by=actor.id,
            confirmed_by=actor.id,
        )
        if getattr(payload, "supplier_id", None):
            transaction.supplier_id = payload.supplier_id
        # Client retry key for confirmation idempotency (spec §4.3).
        if getattr(payload, "idempotency_key", None):
            transaction.idempotency_key = payload.idempotency_key
        # Document currency (Stock In only; other payloads lack the fields).
        if hasattr(payload, "currency"):
            transaction.currency = payload.currency
            transaction.exchange_rate = payload.exchange_rate
        # Document-level purchase adjustment (Stock In only; other operation
        # payloads do not carry this field).
        if hasattr(payload, "tax_amount"):
            transaction.tax_amount = _q2(payload.tax_amount or 0)
        self.session.add(transaction)
        await self.session.flush()
        return transaction

    async def _prepare_purchase(self, payload):
        """Validate a purchase payload: unique products + existing supplier.

        Lines without a product_id are manual SERVICE rows (description +
        amount only) — they need no product lookup and cannot duplicate."""
        products: dict = {}
        seen_product_ids: set = set()
        for item in payload.items:
            if item.product_id is None:
                if not (item.description or "").strip():
                    raise ValidationError(
                        "Service lines require a description",
                        field_errors={"items": "Service description required"},
                    )
                continue
            if item.product_id in seen_product_ids:
                raise ValidationError("Duplicate product in request", field_errors={"items": "Duplicate product"})
            seen_product_ids.add(item.product_id)
            products[item.product_id] = await self._get_product(item.product_id)

        supplier_id = payload.supplier_id
        if supplier_id is not None:
            from app.modules.setups import Supplier as SupplierModel

            if await self.session.get(SupplierModel, supplier_id) is None:
                raise NotFoundError("Supplier not found")
        return products, supplier_id

    def _item_row(self, transaction: StockTransaction, item, products: dict) -> StockTransactionItem:
        """One purchase line → StockTransactionItem (product or SERVICE row).

        SERVICE rows (product_id=None) store quantity=1 with the amount as the
        unit cost, so line_total equals the entered amount; they never touch
        stock (the caller skips the movement)."""
        if item.product_id is None:
            amount = Decimal(item.unit_cost).quantize(TWO, rounding=ROUND_HALF_UP)
            return StockTransactionItem(
                stock_transaction_id=transaction.id,
                product_id=None,
                description=(item.description or "").strip(),
                quantity=Decimal("1.0000"),
                unit_cost=amount,
                line_total=amount,
            )
        product = products[item.product_id]
        quantity, unit_cost, _ledger, line_total, height, width, area_m2 = (
            self._purchase_line_values(transaction, item)
        )
        return StockTransactionItem(
            stock_transaction_id=transaction.id,
            product_id=item.product_id,
            product_ref=product,
            quantity=quantity,
            unit_cost=unit_cost,
            height=height,
            width=width,
            area_m2=area_m2,
            line_total=line_total,
        )

    def _purchase_line_values(self, transaction: StockTransaction, item):
        """Quantity/cost/area resolution shared by the confirmed and DRAFT paths."""
        height = item.height
        width = item.width
        area_m2 = None
        if (height is None) != (width is None):
            raise ValidationError(
                "Height and width must be provided together",
                field_errors={"items": "Height and width required"},
            )
        if height is not None and width is not None:
            area_m2 = (Decimal(height) * Decimal(width)).quantize(FOUR, rounding=ROUND_HALF_UP)
        quantity = _q4(Decimal(item.quantity))
        if area_m2 is not None:
            quantity = (area_m2 * quantity).quantize(FOUR, rounding=ROUND_HALF_UP)
        if quantity <= 0:
            raise ValidationError(
                "Line billed quantity (area × Qty) must be greater than zero",
                field_errors={"items": "Invalid quantity"},
            )
        # unit_cost is per unit; the transaction line keeps the
        # document-currency cost, while the cost ledger keeps the unit
        # cost converted to the canonical USD currency.
        unit_cost = Decimal(item.unit_cost).quantize(TWO, rounding=ROUND_HALF_UP)
        ledger_unit_cost = _usd_unit_cost(
            unit_cost, transaction.currency, transaction.exchange_rate
        )
        line_total = (quantity * unit_cost).quantize(TWO, rounding=ROUND_HALF_UP)
        return quantity, unit_cost, ledger_unit_cost, line_total, height, width, area_m2

    async def _notify_purchase(self, transaction, item_rows, *, actor, subtotal, tax, total, paid):
        """Shared post-commit notification for direct and legacy draft posting."""
        from app.modules.setups.models import Supplier
        from app.shared.telegram.service import notify_purchase

        try:
            supplier = await self.session.get(Supplier, transaction.supplier_id) if transaction.supplier_id else None
            await notify_purchase(
                self.session, document_no=transaction.document_no, occurred_at=transaction.transaction_date,
                supplier=supplier.name if supplier else None, currency=transaction.currency,
                exchange_rate=transaction.exchange_rate, subtotal=subtotal, tax=tax, total=total, paid=paid,
                debt=max(total - paid, Decimal('0')), user=actor.full_name, item_count=len(item_rows),
                items=[{'name': item.description if item.product_id is None else item.product_ref.name,
                        'quantity': str(item.quantity), 'unit_cost': str(item.unit_cost),
                        'line_total': str(item.line_total)} for item in item_rows],
            )
        except Exception:
            logging.getLogger('mj.telegram').exception('Post-commit purchase notification failed for %s', transaction.document_no)

    async def stock_in(self, payload, *, actor: User) -> StockOperationOut:
        from app.modules.accounting.service import assert_period_open

        await assert_period_open(self.session, on_date=payload.transaction_date or _utc_now(), entity="Purchase")
        # Idempotent retry: a repeated purchase confirmation with the same
        # client key returns the original document (no double stock-in).
        existing = await self._find_transaction_by_idempotency_key(payload.idempotency_key)
        if existing is not None:
            return await self._stock_in_replay_out(existing)
        products, supplier_id = await self._prepare_purchase(payload)
        negative_ok = await allow_negative_stock(self.session)
        document_no = await allocate_document_number(self.session, "STOCK_IN")
        transaction = await self._create_transaction(
            transaction_type="STOCK_IN", document_no=document_no, payload=payload, actor=actor
        )

        total = Decimal("0.00")
        item_rows: list[StockTransactionItem] = []
        for item in payload.items:
            row = self._item_row(transaction, item, products)
            item_rows.append(row)
            self.session.add(row)
            if row.product_id is not None:
                await apply_stock_movement(
                    self.session,
                    product_id=row.product_id,
                    movement_type="STOCK_IN",
                    quantity_delta=row.quantity,
                    unit_cost=_usd_unit_cost(
                        row.unit_cost, transaction.currency, transaction.exchange_rate
                    ),
                    reference_type="stock_transaction",
                    reference_id=transaction.id,
                    created_by=actor.id,
                    document_no=document_no,
                    allow_negative=negative_ok,
                )
            total += row.line_total
        subtotal = total.quantize(TWO, rounding=ROUND_HALF_UP)
        tax = _q2(payload.tax_amount or 0)
        total = (subtotal + tax).quantize(TWO, rounding=ROUND_HALF_UP)

        paid = min(Decimal(payload.paid_amount), total)
        if paid < Decimal("0"):
            raise ValidationError("Paid amount cannot be negative")
        # Cross-currency tender: the operator may hand over the other currency
        # (1 USD = X KHR). `paid` stays the amount applied in the document
        # currency; the tender snapshot is what actually moved.
        from app.shared.money import resolve_tender

        tender = resolve_tender(
            document_currency=transaction.currency,
            amount=paid,
            exchange_rate=transaction.exchange_rate,
            payment_currency=getattr(payload, "payment_currency", None),
            tendered_amount=getattr(payload, "tendered_amount", None),
        )
        paid = min(tender.document_amount, total)
        if paid != tender.document_amount:
            tender = resolve_tender(
                document_currency=transaction.currency,
                amount=paid,
                exchange_rate=transaction.exchange_rate,
                payment_currency=tender.tendered_currency,
            )
        debt = None
        if paid < total:
            if supplier_id is None:
                raise ValidationError(
                    "Full payment is required when no supplier is selected",
                    field_errors={"paid_amount": "Full payment required"},
                )
            from app.modules.setups import create_supplier_debt_for_stock_in

            debt = await create_supplier_debt_for_stock_in(
                self.session,
                supplier_id=supplier_id,
                stock_transaction_id=transaction.id,
                document_no=document_no,
                original_amount=total,
                paid_amount=paid,
                currency=transaction.currency,
                exchange_rate=transaction.exchange_rate,
            )

        # paid_amount > 0 → immutable payment record (spec 2.1.x Stock In).
        # Attached to the created debt when partial, otherwise to the purchase.
        if paid > 0:
            from app.modules.pos.models import Payment

            self.session.add(
                Payment(
                    payment_no=await allocate_document_number(self.session, "SUPPLIER_DEBT_PAYMENT"),
                    sale_id=None,
                    supplier_id=supplier_id,
                    supplier_debt_id=debt.id if debt is not None else None,
                    payment_type="SUPPLIER_DEBT_PAYMENT" if debt is not None else "STOCK_IN_PAYMENT",
                    payment_method=payload.payment_method or "CASH",
                    amount=paid,
                    currency=transaction.currency,
                    exchange_rate=transaction.exchange_rate,
                    document_currency=tender.document_currency,
                    tendered_currency=tender.tendered_currency,
                    tendered_amount=tender.tendered_amount,
                    reference_no=payload.reference_no or document_no,
                    note=payload.note,
                    created_by=actor.id,
                )
            )
            await self.session.flush()

        await record_audit(
            self.session,
            action="stock_in",
            module="stock",
            user_id=actor.id,
            entity_type="stock_transaction",
            entity_id=transaction.id,
            new_values={
                "document_no": document_no,
                "subtotal": str(subtotal),
                "tax": str(tax),
                "total": str(total),
                "paid": str(paid),
            },
        )
        try:
            await self.session.commit()
        except IntegrityError:
            # Concurrent duplicate confirmation with the same idempotency
            # key: the unique index rejected the second row — return the
            # original purchase instead of double-receiving stock (spec §7).
            await self.session.rollback()
            existing = await self._find_transaction_by_idempotency_key(payload.idempotency_key)
            if existing is not None:
                return await self._stock_in_replay_out(existing)
            raise

        await self._notify_purchase(transaction, item_rows, actor=actor, subtotal=subtotal, tax=tax, total=total, paid=paid)
        return self._operation_out(transaction, items=item_rows, total_amount=total, paid_amount=paid, debt=debt)

    # ------------------------------------------------------- draft lifecycle

    def _draft_totals(self, transaction: StockTransaction) -> tuple[list, Decimal, Decimal, Decimal]:
        items = list(transaction.items)
        subtotal = sum((Decimal(item.line_total) for item in items), Decimal("0.00")).quantize(
            TWO, rounding=ROUND_HALF_UP
        )
        tax = _q2(transaction.tax_amount or 0)
        return items, subtotal, tax, (subtotal + tax).quantize(TWO, rounding=ROUND_HALF_UP)

    async def save_draft(self, payload, *, actor: User) -> StockOperationOut:
        """Persist a DRAFT purchase: header + lines only.

        No stock movement, no payment row, no supplier debt and no final
        document number — the real STI number is allocated at confirmation.
        """
        existing = await self._find_transaction_by_idempotency_key(payload.idempotency_key)
        if existing is not None:
            items, _subtotal, _tax, total = self._draft_totals(existing)
            return self._operation_out(
                existing, items=items, total_amount=total, paid_amount=Decimal("0.00")
            )
        products, _supplier_id = await self._prepare_purchase(payload)
        transaction = await self._create_transaction(
            transaction_type="STOCK_IN",
            document_no=f"DRAFT-{uuid.uuid4().hex[:12].upper()}",
            payload=payload,
            actor=actor,
        )
        transaction.status = "DRAFT"
        transaction.confirmed_by = None
        transaction.draft_paid_amount = _q2(payload.paid_amount or 0)
        transaction.draft_payment_method = payload.payment_method or "CASH"
        for item in payload.items:
            self.session.add(self._item_row(transaction, item, products))
        await self.session.flush()
        await record_audit(
            self.session,
            action="purchase_draft_saved",
            module="stock",
            user_id=actor.id,
            entity_type="stock_transaction",
            entity_id=transaction.id,
            new_values={"document_no": transaction.document_no},
        )
        await self.session.commit()
        transaction = (await self.session.execute(
            select(StockTransaction)
            .where(StockTransaction.id == transaction.id)
            .execution_options(populate_existing=True)
        )).scalar_one()
        items, _subtotal, _tax, total = self._draft_totals(transaction)
        return self._operation_out(
            transaction, items=items, total_amount=total, paid_amount=Decimal("0.00")
        )

    async def update_draft(self, stock_transaction_id, payload, *, actor: User) -> StockOperationOut:
        """Replace the lines of a DRAFT purchase. Confirmed/cancelled documents
        are never rewritten here."""
        transaction = await self._locked_transaction(stock_transaction_id)
        if transaction.status == "CONFIRMED":
            raise ConflictError("A confirmed purchase is corrected by an edit or a purchase return")
        if transaction.status == "CANCELLED":
            raise ConflictError("A cancelled purchase cannot be edited")
        if getattr(payload, "supplier_id", None) is not None:
            from app.modules.setups import Supplier as SupplierModel

            if await self.session.get(SupplierModel, payload.supplier_id) is None:
                raise NotFoundError("Supplier not found")
            transaction.supplier_id = payload.supplier_id
        products: dict = {}
        for item in payload.items:
            if item.product_id is None:
                if not (item.description or "").strip():
                    raise ValidationError(
                        "Service lines require a description",
                        field_errors={"items": "Service description required"},
                    )
                continue
            if item.product_id in products:
                raise ValidationError("Duplicate product in request", field_errors={"items": "Duplicate product"})
            products[item.product_id] = await self._get_product(item.product_id)
        transaction.transaction_date = self._resolve_date(payload.transaction_date)
        transaction.reference_no = payload.reference_no
        transaction.note = payload.note
        transaction.tax_amount = _q2(payload.tax_amount or 0)
        transaction.currency = payload.currency
        transaction.exchange_rate = payload.exchange_rate
        transaction.draft_paid_amount = _q2(payload.paid_amount or 0)
        transaction.draft_payment_method = payload.payment_method or "CASH"
        for existing in list(transaction.items):
            await self.session.delete(existing)
        await self.session.flush()
        for item in payload.items:
            self.session.add(self._item_row(transaction, item, products))
        await self.session.flush()
        await record_audit(
            self.session,
            action="purchase_draft_updated",
            module="stock",
            user_id=actor.id,
            entity_type="stock_transaction",
            entity_id=transaction.id,
            new_values={"document_no": transaction.document_no},
        )
        await self.session.commit()
        transaction = (await self.session.execute(
            select(StockTransaction)
            .where(StockTransaction.id == transaction.id)
            .execution_options(populate_existing=True)
        )).scalar_one()
        items, _subtotal, _tax, total = self._draft_totals(transaction)
        return self._operation_out(
            transaction, items=items, total_amount=total, paid_amount=Decimal("0.00")
        )

    async def confirm_draft(self, stock_transaction_id, payload, *, actor: User) -> StockOperationOut:
        """Post a DRAFT exactly once: allocate the final number, apply stock
        movements, record the payment and supplier debt, and stamp CONFIRMED
        in ONE transaction. A repeated call returns the confirmed document."""
        from app.modules.accounting.service import assert_period_open
        from app.modules.pos.models import Payment
        from app.shared.money import resolve_tender

        transaction = await self._locked_transaction(stock_transaction_id)
        if transaction.transaction_type != "STOCK_IN":
            raise ValidationError("Only purchase documents can be confirmed")
        if transaction.status == "CONFIRMED":
            return await self._stock_in_replay_out(transaction)
        if transaction.status == "CANCELLED":
            raise ConflictError("A cancelled purchase cannot be confirmed")

        on_date = payload.transaction_date or transaction.transaction_date
        await assert_period_open(self.session, on_date=on_date, entity="Purchase")

        document_no = await allocate_document_number(self.session, "STOCK_IN")
        transaction.document_no = document_no
        transaction.status = "CONFIRMED"
        transaction.confirmed_by = actor.id
        if payload.transaction_date is not None:
            transaction.transaction_date = payload.transaction_date
        if payload.reference_no is not None:
            transaction.reference_no = payload.reference_no
        if payload.note is not None:
            transaction.note = payload.note

        negative_ok = await allow_negative_stock(self.session)
        item_rows = list(transaction.items)
        subtotal = Decimal("0.00")
        for item in item_rows:
            if item.product_id is None:
                # SERVICE row: no stock movement, just its cost line.
                subtotal += Decimal(item.line_total)
                continue
            ledger_unit_cost = _usd_unit_cost(
                Decimal(item.unit_cost), transaction.currency, transaction.exchange_rate
            )
            await apply_stock_movement(
                self.session,
                product_id=item.product_id,
                movement_type="STOCK_IN",
                quantity_delta=item.quantity,
                unit_cost=ledger_unit_cost,
                reference_type="stock_transaction",
                reference_id=transaction.id,
                created_by=actor.id,
                document_no=document_no,
                allow_negative=negative_ok,
            )
            subtotal += Decimal(item.line_total)
        subtotal = subtotal.quantize(TWO, rounding=ROUND_HALF_UP)
        tax = _q2(transaction.tax_amount or 0)
        total = (subtotal + tax).quantize(TWO, rounding=ROUND_HALF_UP)

        intended_paid = (
            payload.paid_amount
            if payload.paid_amount is not None
            else (transaction.draft_paid_amount or Decimal("0.00"))
        )
        tender = resolve_tender(
            document_currency=transaction.currency,
            amount=min(Decimal(intended_paid), total),
            exchange_rate=transaction.exchange_rate,
            payment_currency=payload.payment_currency,
            tendered_amount=payload.tendered_amount,
        )
        paid = min(tender.document_amount, total)
        if paid < 0:
            raise ValidationError("Paid amount cannot be negative")
        if paid != tender.document_amount:
            tender = resolve_tender(
                document_currency=transaction.currency,
                amount=paid,
                exchange_rate=transaction.exchange_rate,
                payment_currency=tender.tendered_currency,
            )

        debt = None
        if paid < total:
            if transaction.supplier_id is None:
                raise ValidationError(
                    "Full payment is required when no supplier is selected",
                    field_errors={"paid_amount": "Full payment required"},
                )
            from app.modules.setups import create_supplier_debt_for_stock_in

            debt = await create_supplier_debt_for_stock_in(
                self.session,
                supplier_id=transaction.supplier_id,
                stock_transaction_id=transaction.id,
                document_no=document_no,
                original_amount=total,
                paid_amount=paid,
                currency=transaction.currency,
                exchange_rate=transaction.exchange_rate,
            )

        if paid > 0:
            self.session.add(
                Payment(
                    payment_no=await allocate_document_number(
                        self.session, "SUPPLIER_DEBT_PAYMENT"
                    ),
                    sale_id=None,
                    supplier_id=transaction.supplier_id,
                    supplier_debt_id=debt.id if debt is not None else None,
                    payment_type=(
                        "SUPPLIER_DEBT_PAYMENT" if debt is not None else "STOCK_IN_PAYMENT"
                    ),
                    payment_method=(
                        payload.payment_method
                        or transaction.draft_payment_method
                        or "CASH"
                    ),
                    amount=paid,
                    currency=transaction.currency,
                    exchange_rate=transaction.exchange_rate,
                    document_currency=tender.document_currency,
                    tendered_currency=tender.tendered_currency,
                    tendered_amount=tender.tendered_amount,
                    reference_no=payload.reference_no or transaction.reference_no or document_no,
                    note=transaction.note,
                    created_by=actor.id,
                )
            )
            await self.session.flush()

        await record_audit(
            self.session,
            action="purchase_confirmed",
            module="stock",
            user_id=actor.id,
            entity_type="stock_transaction",
            entity_id=transaction.id,
            new_values={
                "document_no": document_no,
                "subtotal": str(subtotal),
                "tax": str(tax),
                "total": str(total),
                "paid": str(paid),
                "tendered": str(tender.tendered_amount),
                "tendered_currency": tender.tendered_currency,
            },
        )
        await self.session.commit()
        transaction = (await self.session.execute(
            select(StockTransaction)
            .where(StockTransaction.id == transaction.id)
            .execution_options(populate_existing=True)
        )).scalar_one()
        await self._notify_purchase(transaction, item_rows, actor=actor, subtotal=subtotal, tax=tax, total=total, paid=paid)
        return self._operation_out(
            transaction,
            items=item_rows,
            total_amount=total,
            paid_amount=paid,
            debt=debt,
        )

    async def cancel_draft(self, stock_transaction_id, *, reason: str, actor: User) -> StockOperationOut:
        """Cancel a DRAFT with a mandatory reason. A confirmed purchase is never
        destructively cancelled — corrections go through purchase returns."""
        transaction = await self._locked_transaction(stock_transaction_id)
        if transaction.status == "CONFIRMED":
            raise ConflictError(
                "A confirmed purchase cannot be cancelled; use a purchase return"
            )
        if transaction.status == "CANCELLED":
            raise ConflictError("This purchase is already cancelled")
        if not reason or not reason.strip():
            raise ValidationError(
                "A cancellation reason is required", field_errors={"reason": "Reason required"}
            )
        transaction.status = "CANCELLED"
        transaction.cancel_reason = reason.strip()
        transaction.cancelled_by = actor.id
        transaction.cancelled_at = _utc_now()
        await record_audit(
            self.session,
            action="purchase_draft_cancelled",
            module="stock",
            user_id=actor.id,
            entity_type="stock_transaction",
            entity_id=transaction.id,
            new_values={"document_no": transaction.document_no, "reason": transaction.cancel_reason},
        )
        await self.session.commit()
        transaction = (await self.session.execute(
            select(StockTransaction)
            .where(StockTransaction.id == transaction.id)
            .execution_options(populate_existing=True)
        )).scalar_one()
        items, _subtotal, _tax, total = self._draft_totals(transaction)
        return self._operation_out(
            transaction, items=items, total_amount=total, paid_amount=Decimal("0.00")
        )

    async def _locked_transaction(self, stock_transaction_id) -> StockTransaction:
        result = await self.session.execute(
            select(StockTransaction)
            .where(StockTransaction.id == stock_transaction_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        transaction = result.scalar_one_or_none()
        if transaction is None:
            raise NotFoundError("Purchase not found")
        return transaction

    async def update_purchase(self, stock_transaction_id, payload, *, actor: User) -> StockOperationOut:
        """Edit a confirmed Stock In: reverse the original received quantities
        (compensating PURCHASE_RETURN movements) then receive the new lines.
        The supplier and immutable payments stay; the outstanding supplier
        debt is recalculated from the new total."""
        from app.modules.accounting.service import assert_period_open, lock_posting_timeline

        await lock_posting_timeline(self.session)
        result = await self.session.execute(
            select(StockTransaction)
            .where(StockTransaction.id == stock_transaction_id)
            .with_for_update()
        )
        transaction = result.scalar_one_or_none()
        if transaction is None:
            raise NotFoundError("Stock In not found")
        if transaction.transaction_type != "STOCK_IN":
            raise ConflictError("Only Stock In documents can be edited")
        if transaction.status == "DRAFT":
            raise ConflictError("A draft purchase must be edited as a draft")
        if transaction.status == "CANCELLED":
            raise ConflictError("A cancelled purchase cannot be edited")
        # Moving the document date cannot bypass a closed original period.
        await assert_period_open(self.session, on_date=transaction.transaction_date, entity="Purchase edit")
        new_transaction_date = payload.transaction_date or transaction.transaction_date
        await assert_period_open(self.session, on_date=new_transaction_date, entity="Purchase edit")
        existing_items = list(transaction.items)
        if any(Decimal(item.returned_quantity or 0) > 0 for item in existing_items):
            raise ConflictError("Stock In documents with purchase returns cannot be edited")

        old_subtotal = sum((Decimal(item.line_total) for item in existing_items), Decimal("0.00"))
        old_total = (old_subtotal + _q2(transaction.tax_amount)).quantize(TWO, rounding=ROUND_HALF_UP)

        products: dict = {}
        for item in payload.items:
            if item.product_id is None:
                if not (item.description or "").strip():
                    raise ValidationError(
                        "Service lines require a description",
                        field_errors={"items": "Service description required"},
                    )
                continue
            if item.product_id in products:
                raise ValidationError("Duplicate product in request", field_errors={"items": "Duplicate product"})
            products[item.product_id] = await self._get_product(item.product_id)

        negative_ok = await allow_negative_stock(self.session)

        # 1) Reverse the original received quantities.
        for row in existing_items:
            if row.product_id is None:
                # SERVICE row: no stock to reverse; the line is deleted below.
                await self.session.delete(row)
                continue
            quantity = _q4(row.quantity)
            if quantity <= 0:
                continue
            # Reverse cost in canonical USD (the original document currency is
            # still on the header at this point).
            reverse_unit_cost = _usd_unit_cost(
                row.unit_cost, transaction.currency, transaction.exchange_rate
            )
            await apply_stock_movement(
                self.session,
                product_id=row.product_id,
                movement_type="PURCHASE_RETURN",
                quantity_delta=-quantity,
                unit_cost=reverse_unit_cost,
                reference_type="stock_transaction",
                reference_id=transaction.id,
                created_by=actor.id,
                document_no=transaction.document_no,
                allow_negative=negative_ok,
            )
            await self.session.delete(row)
        await self.session.flush()

        # 2) Receive the new lines with the same rules as stock_in.
        total = Decimal("0.00")
        item_rows: list[StockTransactionItem] = []
        for item in payload.items:
            row = self._item_row(transaction, item, products)
            item_rows.append(row)
            self.session.add(row)
            if row.product_id is not None:
                await apply_stock_movement(
                    self.session,
                    product_id=row.product_id,
                    movement_type="STOCK_IN",
                    quantity_delta=row.quantity,
                    unit_cost=_usd_unit_cost(row.unit_cost, payload.currency, payload.exchange_rate),
                    reference_type="stock_transaction",
                    reference_id=transaction.id,
                    created_by=actor.id,
                    document_no=transaction.document_no,
                    allow_negative=negative_ok,
                )
            total += row.line_total

        subtotal = total.quantize(TWO, rounding=ROUND_HALF_UP)
        tax = _q2(payload.tax_amount or 0)
        new_total = (subtotal + tax).quantize(TWO, rounding=ROUND_HALF_UP)

        transaction.transaction_date = new_transaction_date
        transaction.reference_no = payload.reference_no
        transaction.note = payload.note
        transaction.tax_amount = tax
        transaction.currency = payload.currency
        transaction.exchange_rate = payload.exchange_rate

        # 3) Recalculate the outstanding supplier debt (payments stay immutable).
        debt_result = await self.session.execute(
            select(SupplierDebt)
            .where(SupplierDebt.stock_transaction_id == transaction.id)
            .with_for_update()
        )
        debt = debt_result.scalars().first()
        existing_paid = _q2(debt.paid_amount) if debt is not None else _q2(old_total)
        paid = max(Decimal("0.00"), min(existing_paid, new_total))
        outstanding = new_total - paid
        if outstanding > 0 and transaction.supplier_id is None:
            raise ValidationError(
                "Full payment is required when no supplier is selected",
                field_errors={"paid_amount": "Full payment required"},
            )
        if debt is not None:
            debt.original_amount = new_total
            debt.paid_amount = paid
            debt.remaining_amount = outstanding
            debt.status = "PAID" if outstanding == 0 else ("PARTIAL" if paid > 0 else "UNPAID")
            debt.currency = transaction.currency
            debt.exchange_rate = transaction.exchange_rate
        elif outstanding > 0:
            from app.modules.setups import create_supplier_debt_for_stock_in

            debt = await create_supplier_debt_for_stock_in(
                self.session,
                supplier_id=transaction.supplier_id,
                stock_transaction_id=transaction.id,
                document_no=transaction.document_no,
                original_amount=new_total,
                paid_amount=paid,
                currency=transaction.currency,
                exchange_rate=transaction.exchange_rate,
            )

        # Batch ledger removed (business decision 2026-11): edited purchases
        # no longer void/recreate batch lots.

        await record_audit(
            self.session,
            action="stock_in_update",
            module="stock",
            user_id=actor.id,
            entity_type="stock_transaction",
            entity_id=transaction.id,
            new_values={
                "document_no": transaction.document_no,
                "subtotal": str(subtotal),
                "tax": str(tax),
                "total": str(new_total),
                "paid": str(paid),
            },
        )
        await self.session.commit()
        return self._operation_out(transaction, items=item_rows, total_amount=new_total, paid_amount=paid, debt=debt)

    async def purchase_return(self, stock_transaction_id: uuid.UUID, payload, *, actor: User):
        from app.modules.accounting.service import assert_period_open

        await assert_period_open(
            self.session, on_date=payload.return_date or _utc_now(), entity="Purchase return"
        )
        """Return to supplier (spec: Purchase Return Transaction).

        One transaction: lock the stock-in + its lines, validate returnable
        qty (received − returned) and available stock, allocate the PRT-
        sequence, create the immutable purchase_returns/items, stock OUT via
        the canonical mutation (PURCHASE_RETURN), reduce the supplier debt
        for that purchase (or record a supplier credit when fully paid),
        audit, and commit — or roll everything back."""
        from app.modules.pos.models import Payment

        result = await self.session.execute(
            select(StockTransaction)
            .where(StockTransaction.id == stock_transaction_id)
            .with_for_update()
        )
        transaction = result.scalar_one_or_none()
        if transaction is None:
            raise NotFoundError("Stock In document not found")
        if transaction.transaction_type != "STOCK_IN" or transaction.status != "CONFIRMED":
            raise ConflictError("Only confirmed Stock In documents can be returned")

        items_by_id: dict[uuid.UUID, StockTransactionItem] = {
            item.id: item for item in transaction.items
        }
        # Sum requested quantities per line first: duplicate stock_transaction_
        # item_id rows must be validated as a whole, never each independently.
        requested: dict[uuid.UUID, Decimal] = {}
        for line in payload.lines:
            item = items_by_id.get(line.stock_transaction_item_id)
            if item is None:
                raise NotFoundError("Stock In line not found on this document")
            requested[line.stock_transaction_item_id] = (
                requested.get(line.stock_transaction_item_id, Decimal("0")) + Decimal(line.quantity)
            )
        for item_id, total_quantity in requested.items():
            item = items_by_id[item_id]
            returnable = Decimal(item.quantity) - Decimal(item.returned_quantity)
            if total_quantity > returnable:
                raise ValidationError(
                    f"Cannot return more than the returnable quantity ({returnable})",
                    field_errors={"lines": "Return quantity exceeds returnable"},
                )

        negative_ok = await allow_negative_stock(self.session)
        return_no = await allocate_document_number(self.session, "PURCHASE_RETURN")
        purchase_return = PurchaseReturn(
            return_no=return_no,
            stock_transaction_id=transaction.id,
            supplier_id=transaction.supplier_id,
            return_date=payload.return_date or datetime.now(timezone.utc),
            refund_amount=Decimal("0.00"),
            reason=payload.reason,
            created_by=actor.id,
        )
        self.session.add(purchase_return)
        await self.session.flush()

        refund_total = Decimal("0.00")
        out_rows: list[PurchaseReturnItem] = []
        for line in payload.lines:
            item = items_by_id[line.stock_transaction_item_id]
            refund = (Decimal(line.quantity) * Decimal(item.unit_cost)).quantize(TWO, rounding=ROUND_HALF_UP)
            row = PurchaseReturnItem(
                purchase_return_id=purchase_return.id,
                stock_transaction_item_id=item.id,
                product_id=item.product_id,
                quantity=_q4(line.quantity),
                unit_cost=Decimal(item.unit_cost).quantize(TWO, rounding=ROUND_HALF_UP),
                line_refund=refund,
            )
            out_rows.append(row)
            self.session.add(row)
            item.returned_quantity = _q4(Decimal(item.returned_quantity) + Decimal(line.quantity))
            await apply_stock_movement(
                self.session,
                product_id=item.product_id,
                movement_type="PURCHASE_RETURN",
                quantity_delta=-Decimal(line.quantity),
                unit_cost=item.unit_cost,
                reference_type="purchase_return",
                reference_id=purchase_return.id,
                created_by=actor.id,
                document_no=return_no,
                note=payload.reason,
                allow_negative=negative_ok,
            )
            refund_total += refund
        purchase_return.refund_amount = _q2(refund_total)

        # Money: reduce the supplier debt for THIS purchase while it is open;
        # any refund beyond the open debt (fully-paid purchase or overpaid
        # debt) becomes a supplier credit recorded against the document.
        debt_reduction = Decimal("0.00")
        credit_amount = Decimal("0.00")
        if transaction.supplier_id is not None and purchase_return.refund_amount > 0:
            debt_result = await self.session.execute(
                select(SupplierDebt)
                .where(SupplierDebt.stock_transaction_id == transaction.id)
                .with_for_update()
            )
            debt = debt_result.scalar_one_or_none()
            if debt is not None and debt.remaining_amount > 0:
                debt_reduction = min(purchase_return.refund_amount, debt.remaining_amount)
                debt.remaining_amount = debt.remaining_amount - debt_reduction
                debt.paid_amount = debt.original_amount - debt.remaining_amount
                debt.status = "PAID" if debt.remaining_amount == 0 else "PARTIAL"
            credit_amount = purchase_return.refund_amount - debt_reduction
            if credit_amount > 0:
                self.session.add(
                    Payment(
                        payment_no=await allocate_document_number(self.session, "SUPPLIER_DEBT_PAYMENT"),
                        sale_id=None,
                        supplier_id=transaction.supplier_id,
                        supplier_debt_id=debt.id if debt is not None else None,
                        payment_type="SUPPLIER_RETURN_CREDIT",
                        payment_method="CREDIT",
                        amount=credit_amount,
                        currency=debt.currency if debt is not None else transaction.currency,
                        exchange_rate=debt.exchange_rate if debt is not None else transaction.exchange_rate,
                        # Ledger contract (docs/07): every payment row keeps a
                        # frozen document/tender currency snapshot.
                        document_currency=debt.currency if debt is not None else transaction.currency,
                        tendered_currency=debt.currency if debt is not None else transaction.currency,
                        tendered_amount=_q2(credit_amount),
                        reference_no=return_no,
                        note=f"Purchase return credit for {transaction.document_no}",
                        created_by=actor.id,
                    )
                )
                await self.session.flush()
        purchase_return.debt_reduction = _q2(debt_reduction)
        purchase_return.credit_amount = _q2(credit_amount)

        await record_audit(
            self.session,
            action="purchase_return",
            module="stock",
            user_id=actor.id,
            entity_type="purchase_return",
            entity_id=purchase_return.id,
            new_values={
                "return_no": return_no,
                "document_no": transaction.document_no,
                "refund_amount": str(purchase_return.refund_amount),
                "debt_reduction": str(purchase_return.debt_reduction),
                "credit_amount": str(purchase_return.credit_amount),
            },
        )
        await self.session.commit()

        return PurchaseReturnOut(
            id=purchase_return.id,
            return_no=purchase_return.return_no,
            stock_transaction_id=transaction.id,
            document_no=transaction.document_no,
            supplier_id=transaction.supplier_id,
            return_date=purchase_return.return_date,
            refund_amount=purchase_return.refund_amount,
            debt_reduction=purchase_return.debt_reduction,
            credit_amount=purchase_return.credit_amount,
            reason=purchase_return.reason,
            items=[
                PurchaseReturnItemOut(
                    id=row.id,
                    stock_transaction_item_id=row.stock_transaction_item_id,
                    product_id=row.product_id,
                    product_name=items_by_id[row.stock_transaction_item_id].product_ref.name,
                    quantity=row.quantity,
                    unit_cost=row.unit_cost,
                    line_refund=row.line_refund,
                )
                for row in out_rows
            ],
        )

    async def reverse_purchase_return(self, return_id: uuid.UUID, payload, *, actor: User):
        """Reverse Back a recorded purchase return (privileged, reason-mandated).

        The return document is preserved and marked; its effects are undone in
        ONE transaction: the returned quantities go back on the stock-in lines,
        the goods come back into stock (compensating movements), the supplier
        debt the return had reduced is restored and any supplier-credit
        payment gets ONE compensating negative entry."""
        from app.modules.accounting.service import assert_period_open
        from app.modules.pos.models import Payment

        await assert_period_open(
            self.session, on_date=datetime.now(timezone.utc), entity="Return reversal"
        )

        result = await self.session.execute(
            select(PurchaseReturn).where(PurchaseReturn.id == return_id).with_for_update()
        )
        purchase_return = result.scalar_one_or_none()
        if purchase_return is None:
            raise NotFoundError("Purchase return not found")
        if purchase_return.reversed_at is not None:
            raise ConflictError("This purchase return has already been reversed")

        result = await self.session.execute(
            select(StockTransaction)
            .where(StockTransaction.id == purchase_return.stock_transaction_id)
            .with_for_update()
        )
        transaction = result.scalar_one_or_none()
        if transaction is None:
            raise NotFoundError("The Stock In document behind this return no longer exists")

        items_by_id: dict[uuid.UUID, StockTransactionItem] = {
            item.id: item for item in transaction.items
        }
        for row in purchase_return.items:
            item = items_by_id.get(row.stock_transaction_item_id)
            if item is None:
                raise ConflictError("The returned stock-in line no longer exists")
            item.returned_quantity = _q4(
                max(Decimal("0"), Decimal(item.returned_quantity) - Decimal(row.quantity))
            )
            # Undo the stock-out: the goods come back into stock.
            await apply_stock_movement(
                self.session,
                product_id=row.product_id,
                movement_type="STOCK_IN",
                quantity_delta=Decimal(row.quantity),
                unit_cost=row.unit_cost,
                reference_type="purchase_return_reversal",
                reference_id=purchase_return.id,
                created_by=actor.id,
                document_no=purchase_return.return_no,
                note=f"Reversal of {purchase_return.return_no}: {payload.reason}",
                allow_negative=True,
            )

        # Restore the supplier debt the return had reduced.
        if transaction.supplier_id is not None and _q2(purchase_return.debt_reduction) > 0:
            debt_result = await self.session.execute(
                select(SupplierDebt)
                .where(SupplierDebt.stock_transaction_id == transaction.id)
                .with_for_update()
            )
            debt = debt_result.scalar_one_or_none()
            if debt is not None:
                debt.remaining_amount = min(
                    _q2(debt.original_amount), _q2(debt.remaining_amount) + _q2(purchase_return.debt_reduction)
                )
                debt.paid_amount = _q2(debt.original_amount) - debt.remaining_amount
                debt.status = "PAID" if debt.remaining_amount == 0 else ("PARTIAL" if debt.paid_amount > 0 else "UNPAID")

        # Reverse the supplier-credit payment with one compensating entry so
        # Finance → Payments nets back to the truth.
        credit_result = await self.session.execute(
            select(Payment).where(
                Payment.reference_no == purchase_return.return_no,
                Payment.payment_type == "SUPPLIER_RETURN_CREDIT",
                Payment.reversal_of_id.is_(None),
                Payment.reversed_at.is_(None),
            ).with_for_update()
        )
        credit = credit_result.scalars().first()
        if credit is not None and _q2(credit.amount) > 0:
            self.session.add(
                Payment(
                    payment_no=await allocate_document_number(self.session, "SUPPLIER_DEBT_PAYMENT"),
                    sale_id=None,
                    supplier_id=credit.supplier_id,
                    supplier_debt_id=credit.supplier_debt_id,
                    payment_type=credit.payment_type,
                    payment_method=credit.payment_method,
                    amount=-_q2(credit.amount),
                    currency=credit.currency,
                    exchange_rate=credit.exchange_rate,
                    document_currency=credit.document_currency,
                    tendered_currency=credit.tendered_currency,
                    tendered_amount=-_q2(credit.tendered_amount) if credit.tendered_amount is not None else -_q2(credit.amount),
                    reference_no=credit.reference_no,
                    note=f"Reversal of {credit.payment_no}: {payload.reason}",
                    reversal_of_id=credit.id,
                    created_by=actor.id,
                )
            )
            credit.reversed_at = datetime.now(timezone.utc)
            credit.reversed_by = actor.id
            credit.reversal_reason = payload.reason
            await self.session.flush()

        purchase_return.reversed_at = datetime.now(timezone.utc)
        purchase_return.reversed_by = actor.id
        purchase_return.reversal_reason = payload.reason

        await record_audit(
            self.session,
            action="purchase_return_reversed",
            module="stock",
            user_id=actor.id,
            entity_type="purchase_return",
            entity_id=purchase_return.id,
            new_values={
                "return_no": purchase_return.return_no,
                "document_no": transaction.document_no,
                "refund_amount": str(purchase_return.refund_amount),
                "reason": payload.reason,
            },
        )
        await self.session.commit()

        return purchase_return

    async def adjust(self, payload, *, actor: User) -> StockOperationOut:
        return await self._apply_counted_operation(payload, actor=actor, kind="ADJUSTMENT")

    async def damage(self, payload, *, actor: User) -> StockOperationOut:
        return await self._apply_outbound_operation(payload, actor=actor)

    async def _apply_counted_operation(self, payload, *, actor: User, kind: str) -> StockOperationOut:
        from app.modules.accounting.service import assert_period_open

        await assert_period_open(
            self.session, on_date=payload.transaction_date or _utc_now(), entity="Stock adjustment"
        )
        products: dict = {}
        for item in payload.items:
            if item.product_id in products:
                raise ValidationError("Duplicate product in request", field_errors={"items": "Duplicate product"})
            products[item.product_id] = await self._get_product(item.product_id)

        document_type = "STOCK_ADJUSTMENT" if kind == "ADJUSTMENT" else kind
        negative_ok = await allow_negative_stock(self.session)
        document_no = await allocate_document_number(self.session, document_type)
        transaction = await self._create_transaction(
            transaction_type=kind, document_no=document_no, payload=payload, actor=actor
        )

        total = Decimal("0.00")
        item_rows: list[StockTransactionItem] = []
        for item in payload.items:
            balance = await _lock_balance(self.session, item.product_id)
            system_quantity = (
                item.system_quantity if item.system_quantity is not None else balance.quantity
            )
            difference = item.actual_quantity - system_quantity
            product = products[item.product_id]
            unit_cost = balance.average_cost

            line_total = (abs(difference) * unit_cost).quantize(TWO, rounding=ROUND_HALF_UP)
            row = StockTransactionItem(
                    stock_transaction_id=transaction.id,
                    product_id=item.product_id,
                product_ref=product,
                quantity=difference,
                unit_cost=unit_cost,
                system_quantity=system_quantity,
                actual_quantity=item.actual_quantity,
                reason=item.reason,
                line_total=line_total,
            )
            item_rows.append(row)
            self.session.add(row)
            if difference != 0:
                await apply_stock_movement(
                    self.session,
                    product_id=item.product_id,
                    movement_type="ADJUSTMENT_IN" if difference > 0 else "ADJUSTMENT_OUT",
                    quantity_delta=difference,
                    unit_cost=unit_cost,
                    reference_type="stock_transaction",
                    reference_id=transaction.id,
                    created_by=actor.id,
                    document_no=document_no,
                    note=item.reason,
                    allow_negative=negative_ok,
                )
            total += line_total

        await record_audit(
            self.session,
            action="stock_adjustment",
            module="stock",
            user_id=actor.id,
            entity_type="stock_transaction",
            entity_id=transaction.id,
            new_values={"document_no": document_no, "total": str(total.quantize(TWO))},
        )
        await self.session.commit()
        return self._operation_out(
            transaction, items=item_rows, total_amount=total.quantize(TWO), paid_amount=total.quantize(TWO)
        )

    async def _apply_outbound_operation(self, payload, *, actor: User) -> StockOperationOut:
        from app.modules.accounting.service import assert_period_open

        await assert_period_open(
            self.session, on_date=payload.transaction_date or _utc_now(), entity="Damage/expiry"
        )
        products: dict = {}
        for item in payload.items:
            if item.product_id in products:
                raise ValidationError("Duplicate product in request", field_errors={"items": "Duplicate product"})
            products[item.product_id] = await self._get_product(item.product_id)

        negative_ok = await allow_negative_stock(self.session)
        document_no = await allocate_document_number(self.session, "STOCK_DAMAGE")
        transaction = await self._create_transaction(
            transaction_type="DAMAGE", document_no=document_no, payload=payload, actor=actor
        )

        total = Decimal("0.00")
        item_rows: list[StockTransactionItem] = []
        for item in payload.items:
            product = products[item.product_id]

            quantity = _q4(Decimal(item.quantity))
            if quantity <= 0:
                raise ValidationError(
                    "Line quantity must be greater than zero",
                    field_errors={"quantity": "Invalid quantity"},
                )
            balance = await _lock_balance(self.session, item.product_id)
            if item.unit_cost is not None:
                unit_cost = Decimal(item.unit_cost).quantize(TWO, rounding=ROUND_HALF_UP)
            else:
                unit_cost = balance.average_cost
            line_total = (quantity * unit_cost).quantize(TWO, rounding=ROUND_HALF_UP)
            reason = getattr(item, "reason", None)
            row = StockTransactionItem(
                stock_transaction_id=transaction.id,
                product_id=item.product_id,
                product_ref=product,
                quantity=quantity,
                unit_cost=unit_cost,
                reason=reason,
                line_total=line_total,
            )
            item_rows.append(row)
            self.session.add(row)
            await apply_stock_movement(
                self.session,
                product_id=item.product_id,
                movement_type="DAMAGE",
                quantity_delta=-quantity,
                unit_cost=unit_cost,
                reference_type="stock_transaction",
                reference_id=transaction.id,
                created_by=actor.id,
                document_no=document_no,
                note=reason,
                allow_negative=negative_ok,
            )
            total += line_total

        await record_audit(
            self.session,
            action="stock_damage",
            module="stock",
            user_id=actor.id,
            entity_type="stock_transaction",
            entity_id=transaction.id,
            new_values={"document_no": document_no, "total_loss": str(total.quantize(TWO))},
        )
        await self.session.commit()
        return self._operation_out(
            transaction, items=item_rows, total_amount=total.quantize(TWO), paid_amount=total.quantize(TWO)
        )

    async def quick_operation(self, *, payload, actor: User) -> dict:
        """Single-product quick operation from the Stock list
        (POST /stock/operations): stock_in | adjustment | damage.
        Reuses the canonical transactional operations; never writes balances."""
        operation_type = (payload.type or "stock_in").strip().lower()
        product = await self._get_product(payload.product_id)
        quantity = (Decimal(payload.quantity)).quantize(Decimal("0.0001"))

        if operation_type == "stock_in":
            if quantity <= 0:
                raise ValidationError("Quantity must be greater than zero")
            balance = await self.repo.ensure_balance(product.id)
            if payload.unit_cost is not None:
                unit_cost = Decimal(str(payload.unit_cost)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            else:
                unit_cost = balance.average_cost or Decimal("0.00")
            quantity_abs = abs(quantity)
            line_total = (quantity_abs * unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            request = StockInRequest(
                transaction_date=payload.transaction_date,
                note=payload.note,
                paid_amount=line_total,
                items=[
                    StockInItem(
                        product_id=product.id,
                        quantity=quantity_abs,
                        unit_cost=unit_cost,
                    )
                ],
            )
            result = await self.stock_in(request, actor=actor)
        elif operation_type == "adjustment":
            if Decimal(payload.quantity) == 0:
                raise ValidationError("Quantity cannot be zero")
            balance = await self.repo.ensure_balance(product.id)
            request = StockAdjustmentRequest(
                transaction_date=payload.transaction_date,
                note=payload.note,
                items=[
                    AdjustmentItem(
                        product_id=product.id,
                        system_quantity=balance.quantity,
                        actual_quantity=balance.quantity + Decimal(payload.quantity),
                        reason=payload.note or "Quick adjustment",
                    )
                ],
            )
            result = await self.adjust(request, actor=actor)
        elif operation_type == "damage":
            if quantity <= 0:
                raise ValidationError("Quantity must be greater than zero")
            request = StockDamageRequest(
                transaction_date=payload.transaction_date,
                note=payload.note,
                items=[
                    DamageItem(
                        product_id=product.id,
                        quantity=quantity,
                        unit_cost=None,
                        reason=payload.note or "Damaged",
                    )
                ],
            )
            result = await self.damage(request, actor=actor)
        else:
            raise ValidationError(f"Unknown stock operation type '{operation_type}'")

        return {
            "id": result.id,
            "document_no": result.document_no,
            "reference": result.document_no,
            "type": operation_type,
            "product": product.name,
            "product_id": product.id,
            "quantity": payload.quantity,
            "total_amount": result.total_amount,
        }

    async def list_operations(self, *, q, operation_type, supplier_id, status, start, end, page, limit):
        """Stock operation documents (GET /stock/operations) — the read model
        behind the Stock In / purchase list and the Cost Price history dialog."""
        from app.shared.pagination.params import parse_date_range

        stmt = select(StockTransaction)
        count_stmt = select(func.count()).select_from(StockTransaction)
        if operation_type and operation_type != "all":
            stmt = stmt.where(StockTransaction.transaction_type == operation_type)
            count_stmt = count_stmt.where(StockTransaction.transaction_type == operation_type)
        if supplier_id is not None:
            stmt = stmt.where(StockTransaction.supplier_id == supplier_id)
            count_stmt = count_stmt.where(StockTransaction.supplier_id == supplier_id)
        if status:
            stmt = stmt.where(StockTransaction.status == status)
            count_stmt = count_stmt.where(StockTransaction.status == status)
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(StockTransaction.document_no.ilike(pattern))
            count_stmt = count_stmt.where(StockTransaction.document_no.ilike(pattern))
        start_at, end_at = parse_date_range(start, end)
        if start_at is not None:
            stmt = stmt.where(StockTransaction.transaction_date >= start_at)
            count_stmt = count_stmt.where(StockTransaction.transaction_date >= start_at)
        if end_at is not None:
            stmt = stmt.where(StockTransaction.transaction_date <= end_at)
            count_stmt = count_stmt.where(StockTransaction.transaction_date <= end_at)
        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = await self.session.execute(
            stmt.order_by(StockTransaction.transaction_date.desc())
            .offset((page - 1) * limit)
            .limit(limit)
        )
        transactions = list(rows.scalars().all())
        return transactions, int(total)

    def operation_document_out(self, transaction: StockTransaction, supplier_name: str | None) -> dict:
        """Document row with items (camelCase keys the dialogs read)."""
        total = sum((item.line_total for item in transaction.items), Decimal("0")).quantize(TWO)
        return {
            "id": transaction.id,
            "document_no": transaction.document_no,
            "purchaseNo": transaction.document_no,
            "type": transaction.transaction_type,
            "date": transaction.transaction_date,
            "transaction_date": transaction.transaction_date,
            "supplier_id": transaction.supplier_id,
            "supplier": supplier_name,
            "status": transaction.status,
            "reference_no": transaction.reference_no,
            "note": transaction.note,
            "total": total,
            "created_at": transaction.created_at,
            "items": [
                {
                    "id": item.id,
                    "product_id": item.product_id,
                    "productId": item.product_id,
                    "name": item.product_ref.name if item.product_ref else None,
                    "price": item.unit_cost,
                    "unit_cost": item.unit_cost,
                    "quantity": item.quantity,
                    "line_total": item.line_total,
                }
                for item in transaction.items
            ],
        }

    def _operation_out(
        self, transaction, *, items: list[StockTransactionItem], total_amount, paid_amount, debt=None
    ) -> StockOperationOut:
        return StockOperationOut(
            id=transaction.id,
            document_no=transaction.document_no,
            transaction_type=transaction.transaction_type,
            supplier_id=transaction.supplier_id,
            transaction_date=transaction.transaction_date,
            reference_no=transaction.reference_no,
            note=transaction.note,
            status=transaction.status,
            total_amount=total_amount,
            paid_amount=paid_amount,
            tax_amount=transaction.tax_amount,
            currency=transaction.currency,
            exchange_rate=transaction.exchange_rate,
            debt_created=debt is not None,
            debt_id=debt.id if debt is not None else None,
            cancel_reason=transaction.cancel_reason,
            items=[
                OperationItemOut(
                    id=item.id,
                    product_id=item.product_id,
                    product_name=item.product_ref.name if item.product_ref else None,
                    description=item.description,
                    sku=item.product_ref.sku if item.product_ref else None,
                    quantity=item.quantity,
                    unit_cost=item.unit_cost,
                    height=item.height,
                    width=item.width,
                    area_m2=item.area_m2,
                    pieces=(Decimal(item.quantity) / Decimal(item.area_m2)).quantize(FOUR, rounding=ROUND_HALF_UP)
                    if item.area_m2 is not None and item.area_m2 > 0 else None,
                    system_quantity=item.system_quantity,
                    actual_quantity=item.actual_quantity,
                    reason=item.reason,
                    line_total=item.line_total,
                )
                for item in items
            ],
        )

    # ------------------------------------------------------------------ reads

    async def list_movements(self, *, q, product_id, movement_type, start, end, page, limit, sort=None):
        """Read-only movement ledger listing (Stock Movements page).

        Filters: q (document no / note), product, movement type, date range.
        Sort: `field` / `-field` on createdAt | quantity_delta; newest first
        by default. Balance before/after is derived from the immutable ledger
        with a window function — never persisted, never editable.
        """
        from app.shared.pagination.params import parse_date_range

        if movement_type:
            normalized = movement_type.strip().upper()
            if normalized not in MOVEMENT_TYPES:
                raise ValidationError(
                    f"Unknown movement type '{movement_type}'",
                    field_errors={"movement_type": "Unknown movement type"},
                )
            movement_type = normalized

        stmt = select(StockMovement, User.full_name).join(
            User, User.id == StockMovement.created_by, isouter=True
        )
        count_stmt = select(func.count()).select_from(StockMovement)
        conditions = []
        if q:
            pattern = f"%{q.strip()}%"
            conditions.append(StockMovement.document_no.ilike(pattern) | StockMovement.note.ilike(pattern))
        if product_id is not None:
            conditions.append(StockMovement.product_id == product_id)
        if movement_type:
            conditions.append(StockMovement.movement_type == movement_type)
        start_at, end_at = parse_date_range(start, end)
        if start_at is not None:
            conditions.append(StockMovement.created_at >= start_at)
        if end_at is not None:
            conditions.append(StockMovement.created_at <= end_at)
        if conditions:
            stmt = stmt.where(*conditions)
            count_stmt = count_stmt.where(*conditions)

        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = await self.session.execute(
            stmt.order_by(*_movement_order_by(sort))
            .offset((page - 1) * limit)
            .limit(limit)
        )
        movements = [(movement, user_name) for movement, user_name in rows.all()]
        balances = await _movement_balances(self.session, [movement for movement, _ in movements])
        return [movement_to_out(m, user_name=u, balances=balances) for m, u in movements], int(total)


def _movement_order_by(sort: str | None) -> tuple:
    """Movement-list sort. `sort` is `field` or `-field` (descending).
    Unknown fields fall back to the ledger default: newest first, id as tiebreak."""
    columns = {
        "createdAt": StockMovement.created_at,
        "created_at": StockMovement.created_at,
        "date": StockMovement.created_at,
        "quantity": StockMovement.quantity_delta,
        "quantity_delta": StockMovement.quantity_delta,
    }
    if sort:
        column = columns.get(sort.lstrip("+-").strip())
        if column is not None:
            if sort.lstrip().startswith("-"):
                return (column.desc(), StockMovement.id.desc())
            return (column.asc(), StockMovement.id.asc())
    return (StockMovement.created_at.desc(), StockMovement.id.desc())


async def _movement_balances(session: AsyncSession, movements: list[StockMovement]) -> dict:
    """Running balance before/after for each movement, derived from the
    immutable ledger: window sum of quantity_delta per product in ledger order
    (created_at, id ascending), so the cumulative value includes the row
    itself. One query per page; never writes anything."""
    if not movements:
        return {}
    ledger = (
        select(
            StockMovement.id.label("id"),
            func.sum(StockMovement.quantity_delta)
            .over(
                partition_by=StockMovement.product_id,
                order_by=(StockMovement.created_at.asc(), StockMovement.id.asc()),
            )
            .label("cumulative"),
        )
        .where(StockMovement.product_id.in_(list({m.product_id for m in movements})))
        .subquery()
    )
    rows = await session.execute(
        select(ledger.c.id, ledger.c.cumulative).where(ledger.c.id.in_([m.id for m in movements]))
    )
    running = {row.id: row.cumulative for row in rows}
    balances = {}
    for movement in movements:
        after = Decimal(running.get(movement.id) or 0)
        balances[movement.id] = (after - Decimal(movement.quantity_delta), after)
    return balances


def movement_to_out(
    movement: StockMovement,
    *,
    user_name: str | None = None,
    balances: dict | None = None,
) -> MovementOut:
    """Ledger row → MovementOut (Stock Movements page + history consumers)."""
    delta = movement.quantity_delta
    balance_before, balance_after = (balances or {}).get(movement.id, (Decimal("0"), Decimal("0")))
    product = movement.product_ref
    before = Decimal(balance_before).quantize(FOUR)
    after = Decimal(balance_after).quantize(FOUR)
    return MovementOut(
        id=movement.id,
        product_id=movement.product_id,
        product_name=product.name if product else None,
        sku=product.sku if product else None,
        movement_type=movement.movement_type,
        quantity_delta=delta,
        qty_in=delta if delta > 0 else Decimal("0.0000"),
        qty_out=-delta if delta < 0 else Decimal("0.0000"),
        balance_before=before,
        balance_after=after,
        unit_cost=movement.unit_cost,
        reference_type=movement.reference_type,
        reference_id=movement.reference_id,
        document_no=movement.document_no,
        source_reference=movement.document_no,
        note=movement.note,
        user=user_name,
        created_by=movement.created_by,
        created_at=movement.created_at,
    )


async def list_stock_in_transactions_for_supplier(session: AsyncSession, supplier_id, page: int, limit: int):
    """Public interface: supplier purchase/stock-in history."""
    stmt = (
        select(StockTransaction)
        .where(StockTransaction.supplier_id == supplier_id, StockTransaction.transaction_type == "STOCK_IN")
        .order_by(StockTransaction.transaction_date.desc())
    )
    count_stmt = (
        select(func.count())
        .select_from(StockTransaction)
        .where(StockTransaction.supplier_id == supplier_id, StockTransaction.transaction_type == "STOCK_IN")
    )
    total = (await session.execute(count_stmt)).scalar_one()
    rows = await session.execute(stmt.offset((page - 1) * limit).limit(limit))
    return [
        {
            "id": str(t.id),
            "document_no": t.document_no,
            "transaction_date": t.transaction_date.isoformat(),
            "reference_no": t.reference_no,
            "note": t.note,
            "status": t.status,
            "currency": t.currency,
            "total": str((sum((item.line_total for item in t.items), Decimal("0")) + t.tax_amount).quantize(TWO)),
        }
        for t in rows.scalars().all()
    ], int(total)
