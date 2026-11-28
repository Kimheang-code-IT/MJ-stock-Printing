"""Setup repositories — one generic repository plus UOM-specific queries.

Every setup entity shares the same list / read / reference-count behaviour;
only UOMs add base-unit lookups, dependent counts and product-usage counts.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.setups.models import ProductUomPrice, UnitOfMeasure


class SetupRepository:
    """Generic list / get / get-by-code / reference counting for a setup model.

    ``spec`` is the entity's SetupSpec (defined in service.py) providing model,
    search fields, ordering, eager loading and delete-reference rules.
    """

    def __init__(self, session: AsyncSession, spec) -> None:
        self.session = session
        self.spec = spec

    # ------------------------------------------------------------- query

    def _query(self, *, q: str | None):
        model = self.spec.model
        stmt = select(model)
        count_stmt = select(func.count()).select_from(model)
        if self.spec.eager is not None:
            stmt = self.spec.eager(stmt)
        if q:
            needle = q.strip()
            if needle:
                pattern = f"%{needle}%"
                condition = or_(
                    *(getattr(model, attr).ilike(pattern) for attr in self.spec.search_fields)
                )
                stmt = stmt.where(condition)
                count_stmt = count_stmt.where(condition)
        return stmt, count_stmt

    async def list(
        self, *, q: str | None, page: int, limit: int, extra: tuple[Any, ...] = ()
    ) -> tuple[list[Any], int]:
        stmt, count_stmt = self._query(q=q)
        for attr in self.spec.order_by:
            stmt = stmt.order_by(getattr(self.spec.model, attr).asc())
        if extra:
            stmt = stmt.where(*extra)
            count_stmt = count_stmt.where(*extra)

        total = (await self.session.execute(count_stmt)).scalar_one()
        rows = await self.session.execute(stmt.offset((page - 1) * limit).limit(limit))
        return list(rows.scalars().all()), int(total)

    async def get(self, item_id: uuid.UUID) -> Any | None:
        stmt = select(self.spec.model).where(self.spec.model.id == item_id)
        if self.spec.eager is not None:
            stmt = self.spec.eager(stmt)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_code(self, code: str) -> Any | None:
        code_attr = getattr(self.spec.model, "code", None)
        if code_attr is None:
            return None
        result = await self.session.execute(select(self.spec.model).where(code_attr == code))
        return result.scalar_one_or_none()

    def add(self, item: Any) -> None:
        self.session.add(item)

    # -------------------------------------------------- delete guards

    async def find_reference(self, item: Any):
        """First satisfied ref check, or None when the row is safe to delete.

        Each check is (model, attrs, message): rows of ``model`` whose columns
        in ``attrs`` point at ``item.id`` (OR-ed when several) block deletion.
        """
        for check in self.spec.ref_checks:
            condition = (
                or_(*(getattr(check.model, attr) == item.id for attr in check.attrs))
                if len(check.attrs) > 1
                else getattr(check.model, check.attrs[0]) == item.id
            )
            result = await self.session.execute(
                select(func.count()).select_from(check.model).where(condition)
            )
            if int(result.scalar_one()) > 0:
                return check
        return None


class UomRepository:
    """UOM-specific queries used by the setup service hooks."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_with_base(self, uom_id: uuid.UUID) -> UnitOfMeasure | None:
        """Load a UOM with its base-unit relationship eagerly (safe for async IO)."""
        result = await self.session.execute(
            select(UnitOfMeasure)
            .options(selectinload(UnitOfMeasure.base_uom_ref))
            .where(UnitOfMeasure.id == uom_id)
        )
        return result.scalar_one_or_none()

    async def get_by_code(self, code: str) -> UnitOfMeasure | None:
        result = await self.session.execute(
            select(UnitOfMeasure).where(func.lower(UnitOfMeasure.code) == code.strip().lower())
        )
        return result.scalar_one_or_none()

    async def base_for_category(
        self, category: str, *, exclude_id: uuid.UUID | None = None
    ) -> UnitOfMeasure | None:
        stmt = select(UnitOfMeasure).where(
            UnitOfMeasure.category == category, UnitOfMeasure.base_uom_id.is_(None)
        )
        if exclude_id is not None:
            stmt = stmt.where(UnitOfMeasure.id != exclude_id)
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def count_dependents(self, uom_id: uuid.UUID) -> int:
        """UOMs that use this record as their base unit."""
        result = await self.session.execute(
            select(func.count()).select_from(UnitOfMeasure).where(UnitOfMeasure.base_uom_id == uom_id)
        )
        return int(result.scalar_one())

    async def count_product_usage(self, uom_id: uuid.UUID) -> int:
        """Products that reference this UOM (base / purchase / sale or a price row)."""
        from app.modules.stock.models import Product  # local import avoids mapper cycles

        products = await self.session.execute(
            select(func.count())
            .select_from(Product)
            .where(
                or_(
                    Product.base_uom_id == uom_id,
                    Product.purchase_uom_id == uom_id,
                    Product.sale_uom_id == uom_id,
                )
            )
        )
        prices = await self.session.execute(
            select(func.count()).select_from(ProductUomPrice).where(ProductUomPrice.uom_id == uom_id)
        )
        return int(products.scalar_one()) + int(prices.scalar_one())


def uom_to_out(uom: UnitOfMeasure, *, product_usage_count: int = 0) -> dict:
    base = uom.base_uom_ref
    return {
        "id": uom.id,
        "code": uom.code,
        "name": uom.name,
        "symbol": uom.symbol,
        "category": uom.category,
        "base_uom_id": uom.base_uom_id,
        "base_uom_code": base.code if base else None,
        "base_uom_name": base.name if base else None,
        "conversion_factor": uom.conversion_factor,
        "decimal_precision": uom.decimal_precision,
        "description": uom.description,
        "is_base": uom.base_uom_id is None,
        "product_usage_count": product_usage_count,
        "created_at": uom.created_at,
    }
