"""Accounting period IO schemas. Read shape stays snake_case-compatible with
the existing administration/reports serializers (frontend adapters accept
both)."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PeriodCreate(BaseModel):
    period_name: str = Field(min_length=1, max_length=100)
    start_date: date
    end_date: date

    @field_validator("period_name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Period name is required")
        return value

    @model_validator(mode="after")
    def _range(self) -> "PeriodCreate":
        if self.start_date >= self.end_date:
            raise ValueError("start_date must be before end_date")
        return self


class PeriodOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    period_name: str
    start_date: date
    end_date: date
    status: str
    closed_by: UUID | None = None
    closed_by_name: str | None = None
    closed_at: datetime | None = None
    created_by: UUID | None = None
    created_at: datetime


class PeriodReopenRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A reason is required to reopen an accounting period")
        return value
