from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

Region = Literal["North", "South", "East", "West"]


class SaleBase(BaseModel):
    sale_date: date
    product: str = Field(min_length=1, max_length=100)
    category: str = Field(min_length=1, max_length=50)
    region: Region
    quantity: int = Field(gt=0)
    unit_price: float = Field(gt=0, allow_inf_nan=False)

    @field_validator("product", "category")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty or whitespace")
        return stripped


class SaleCreate(SaleBase):
    pass


class SaleUpdate(SaleBase):
    pass


class SaleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sale_date: str
    product: str
    category: str
    region: Region
    quantity: int
    unit_price: float

    @computed_field
    @property
    def revenue(self) -> float:
        return round(self.quantity * self.unit_price, 2)


class HistoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    question: str
    generated_sql: str | None
    result_json: str | None
    answer: str | None
    status: str
    error: str | None
    response_time_ms: int
    created_at: str


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)

    @field_validator("question")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty or whitespace")
        return stripped


class AskResponse(BaseModel):
    answer: str
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    response_time_ms: int
