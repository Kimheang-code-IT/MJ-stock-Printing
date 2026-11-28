"""Cross-currency tender resolution (docs/05 payment rules).

Convention: ``exchange_rate`` is KHR per 1 USD (1 for USD documents).
A payment settles a document in the DOCUMENT currency but the customer or
supplier may hand over the other currency. Every immutable payment row keeps
both views:

    amount             - amount applied to the document (document currency)
    document_currency  - currency of the settled document (frozen)
    tendered_currency  - currency of the money that actually moved
    tendered_amount    - amount in ``tendered_currency``
    exchange_rate      - KHR per 1 USD frozen at payment time

Decimal arithmetic only; money is quantized to 2 decimals (ROUND_HALF_UP).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.core.exceptions import ValidationError

TWO = Decimal("0.01")
SUPPORTED_CURRENCIES = ("USD", "KHR")


def _dec(value) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Invalid monetary amount") from None


def _q2(value: Decimal) -> Decimal:
    return value.quantize(TWO, rounding="ROUND_HALF_UP")


@dataclass(frozen=True)
class Tender:
    """The resolved money movement for one payment row."""

    document_currency: str
    document_amount: Decimal
    tendered_currency: str
    tendered_amount: Decimal
    exchange_rate: Decimal


def resolve_tender(
    *,
    document_currency: str,
    amount: Decimal,
    exchange_rate: Decimal | None = None,
    payment_currency: str | None = None,
    tendered_amount: Decimal | None = None,
) -> Tender:
    """Resolve a tender for ``amount`` (already in the document currency).

    ``payment_currency`` defaults to the document currency. When it differs,
    ``exchange_rate`` (KHR per USD) converts:

        document USD, tender KHR: tendered = amount * rate
        document KHR, tender USD: tendered = amount / rate

    ``tendered_amount`` may be supplied instead (the operator typed the cash
    received); the document amount is then derived and the CALLER must use the
    returned ``document_amount``.
    """

    doc_currency = (document_currency or "USD").upper()
    if doc_currency not in SUPPORTED_CURRENCIES:
        raise ValidationError(f"Unsupported document currency: {doc_currency}")

    tender_currency = (payment_currency or doc_currency).upper()
    if tender_currency not in SUPPORTED_CURRENCIES:
        raise ValidationError(f"Unsupported payment currency: {tender_currency}")

    rate = _dec(exchange_rate if exchange_rate is not None else 1)
    if doc_currency == "KHR" or tender_currency == "KHR":
        if rate <= 0:
            raise ValidationError(
                "A positive exchange rate is required for KHR payments",
                field_errors={"exchange_rate": "Exchange rate required"},
            )
    if rate <= 0:
        rate = Decimal("1")

    document_amount = _q2(_dec(amount))
    if document_amount < 0:
        raise ValidationError("Payment amount cannot be negative")

    if tender_currency == doc_currency:
        resolved_tendered = (
            _q2(_dec(tendered_amount)) if tendered_amount is not None else document_amount
        )
        # Same-currency tenders must agree: a mismatch would silently create
        # or destroy money. When the caller passes amount=0 and only the
        # tendered cash, the tendered value IS the document amount (split
        # checkout rows, docs/05).
        if tendered_amount is not None and resolved_tendered != document_amount:
            if document_amount > 0:
                raise ValidationError(
                    f"Payment amount ({document_amount}) and tendered amount "
                    f"({resolved_tendered}) disagree in {doc_currency}",
                    field_errors={"tendered_amount": "Amounts must match"},
                )
            document_amount = resolved_tendered
        return Tender(
            document_currency=doc_currency,
            document_amount=document_amount,
            tendered_currency=tender_currency,
            tendered_amount=resolved_tendered,
            exchange_rate=rate,
        )

    if tendered_amount is not None:
        given = _q2(_dec(tendered_amount))
        if given <= 0:
            raise ValidationError(
                "Tendered amount must be greater than zero",
                field_errors={"tendered_amount": "Invalid amount"},
            )
        if doc_currency == "USD":
            derived_document = _q2(given / rate)
        else:  # document KHR, tender USD
            derived_document = _q2(given * rate)
        return Tender(
            document_currency=doc_currency,
            document_amount=derived_document,
            tendered_currency=tender_currency,
            tendered_amount=given,
            exchange_rate=rate,
        )

    if document_amount <= 0:
        return Tender(
            document_currency=doc_currency,
            document_amount=document_amount,
            tendered_currency=tender_currency,
            tendered_amount=Decimal("0.00"),
            exchange_rate=rate,
        )

    if doc_currency == "USD":
        tendered = _q2(document_amount * rate)
    else:  # document KHR, tender USD
        tendered = _q2(document_amount / rate)
    return Tender(
        document_currency=doc_currency,
        document_amount=document_amount,
        tendered_currency=tender_currency,
        tendered_amount=tendered,
        exchange_rate=rate,
    )
