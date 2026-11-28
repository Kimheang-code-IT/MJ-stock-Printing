"""Setup master-data schemas — brands, categories, customers, suppliers, UOMs.

Essential fields only, and deliberately NO Active/Inactive ``status`` field:
a setup record exists or it does not.
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, computed_field, field_validator

# Kept in sync with app.modules.setups.models.UOM_CATEGORIES.
UOM_CATEGORY_PATTERN = "^(QUANTITY|WEIGHT|LENGTH|AREA|VOLUME)$"


# ------------------------------------------------------------------ brands


class BrandCreate(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    logo_object_key: str | None = Field(default=None, max_length=500)

    class Config:
        str_strip_whitespace = True


class BrandUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=50)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    logo_object_key: str | None = Field(default=None, max_length=500)

    class Config:
        str_strip_whitespace = True


class BrandOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    description: str | None
    logo_object_key: str | None
    created_at: datetime


# -------------------------------------------------------------- categories


class CategoryCreate(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None


class CategoryUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=50)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    description: str | None
    created_at: datetime


# ---------------------------------------------------------------- customers


class CustomerCreate(BaseModel):
    code: str | None = Field(default=None, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    phone: str | None = Field(default=None, max_length=50)
    location: str | None = None
    address: str | None = None
    note: str | None = None


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    phone: str | None = Field(default=None, max_length=50)
    location: str | None = None
    address: str | None = None
    note: str | None = None


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    phone: str | None
    address: str | None
    note: str | None
    is_walk_in: bool
    created_at: datetime

    @computed_field
    @property
    def location(self) -> str | None:
        return self.address


# ---------------------------------------------------------------- suppliers


class SupplierCreate(BaseModel):
    code: str | None = Field(default=None, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    company_name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=50)
    location: str | None = None
    address: str | None = None
    contact_person: str | None = Field(default=None, max_length=200)
    note: str | None = None


class SupplierUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    company_name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=50)
    location: str | None = None
    address: str | None = None
    contact_person: str | None = Field(default=None, max_length=200)
    note: str | None = None


class SupplierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    company_name: str | None
    phone: str | None
    address: str | None
    contact_person: str | None
    note: str | None
    created_at: datetime

    @computed_field
    @property
    def location(self) -> str | None:
        return self.address


# Debt/payment IO schemas (DebtPaymentRequest, PaymentOut, CustomerDebtOut,
# SupplierDebtOut, SupplierDebtPaymentRequest) stay in ``app.modules.pos.schemas``
# — the debt domain is a POS/purchase concern and must not be duplicated here.


# ------------------------------------------------------- supplier debt IO
# (Customer debt IO lives in app.modules.pos.schemas; supplier-debt IO moved
# here together with the SupplierDebt model.)


class SupplierDebtOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    supplier_id: UUID
    stock_transaction_id: UUID
    document_no: str
    original_amount: Decimal
    paid_amount: Decimal
    remaining_amount: Decimal
    due_date: date | None
    status: str
    currency: str = "USD"
    exchange_rate: Decimal = Decimal("1")
    created_at: datetime


class SupplierDebtPaymentRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    amount: Decimal = Field(gt=0)
    payment_method: str = Field(pattern="^(CASH|BANK_QR)$")
    reference_no: str | None = Field(default=None, max_length=100)
    note: str | None = None
    payment_currency: str | None = Field(
        default=None,
        pattern="^(USD|KHR)$",
        validation_alias=AliasChoices("payment_currency", "paymentCurrency"),
    )
    exchange_rate: Decimal | None = Field(
        default=None,
        gt=0,
        validation_alias=AliasChoices("exchange_rate", "exchangeRate"),
    )
    tendered_amount: Decimal | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("tendered_amount", "tenderedAmount"),
    )


# --------------------------------------------------------------------- uoms


class UomCreate(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    symbol: str | None = Field(default=None, max_length=20)
    category: str = Field(pattern=UOM_CATEGORY_PATTERN)
    # NULL = this record is the base unit of its category.
    base_uom_id: UUID | None = Field(default=None, alias="baseUomId")
    conversion_factor: Decimal = Field(default=Decimal("1"), gt=0, alias="conversionFactor")
    decimal_precision: int = Field(default=2, ge=0, le=8, alias="decimalPrecision")
    description: str | None = None

    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    @field_validator("code", "name")
    @classmethod
    def strip_text(cls, value):
        return value.strip() if isinstance(value, str) else value


class UomUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=50)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    symbol: str | None = Field(default=None, max_length=20)
    category: str | None = Field(default=None, pattern=UOM_CATEGORY_PATTERN)
    base_uom_id: UUID | None = Field(default=None, alias="baseUomId")
    conversion_factor: Decimal | None = Field(default=None, gt=0, alias="conversionFactor")
    decimal_precision: int | None = Field(default=None, ge=0, le=8, alias="decimalPrecision")
    description: str | None = None

    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    @field_validator("code", "name")
    @classmethod
    def strip_text(cls, value):
        return value.strip() if isinstance(value, str) else value


class UomOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    code: str
    name: str
    symbol: str | None
    category: str
    base_uom_id: UUID | None = Field(default=None, alias="baseUomId")
    base_uom_code: str | None = Field(default=None, alias="baseUomCode")
    base_uom_name: str | None = Field(default=None, alias="baseUomName")
    conversion_factor: Decimal = Field(alias="conversionFactor")
    decimal_precision: int = Field(alias="decimalPrecision")
    description: str | None
    is_base: bool = Field(default=False, alias="isBase")
    product_usage_count: int = Field(default=0, alias="productUsageCount")
    created_at: datetime = Field(alias="createdAt")


class ConversionRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_uom_id: UUID = Field(alias="fromUomId")
    to_uom_id: UUID = Field(alias="toUomId")
    quantity: Decimal = Field(default=Decimal("1"))


class ConversionOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    quantity: Decimal
    converted: Decimal
    from_uom_id: UUID = Field(alias="fromUomId")
    to_uom_id: UUID = Field(alias="toUomId")
    category: str
