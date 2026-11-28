"""Setups module: one home for master-data CRUD.

Import the five setup models (and their debt tables) from here, never from
the deleted brands/categories/customers/suppliers/uoms modules:

    from app.modules.setups.models import Brand, Category, Customer, Supplier
    from app.modules.setups.models import UnitOfMeasure, ProductUomPrice
"""

from app.modules.setups.models import (  # noqa: F401
    UOM_CATEGORIES,
    Brand,
    Category,
    Customer,
    ProductUomPrice,
    Supplier,
    UnitOfMeasure,
    convert_quantity,
)
from app.modules.setups.service import create_supplier_debt_for_stock_in  # noqa: F401

__all__ = [
    "UOM_CATEGORIES",
    "Brand",
    "Category",
    "Customer",
    "ProductUomPrice",
    "Supplier",
    "UnitOfMeasure",
    "convert_quantity",
    "create_supplier_debt_for_stock_in",
]
