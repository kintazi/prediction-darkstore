import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class Darkstore(BaseModel):
    id: int
    region: str
    town: str
    street: str | None = None
    house: int | None = None

    ml_store_id: str | None = None


class DatasetRow(BaseModel):
    darkstore_id: int
    product_id: int
    category_id: int
    date: datetime.date
    balance: int
    price: float
    discount: float = 0.0
    sell_count: int


class Product(BaseModel):
    product_id: int
    product_name: str
    category_id: int
    category_name: str
    balance: int
    price: float
    discount: float = 0.0

    ml_item_id: str | None = None


class PricePlanRow(BaseModel):
    product_id: int
    date: datetime.date
    price: float
    discount: float = 0.0


class FeatureRow(BaseModel):
    """Строка витрины признаков из БД backend'а (замена чтения CSV)."""
    source_date: datetime.date
    store_id: str
    item_id: str
    sales: float | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class ForecastPlanItem(BaseModel):
    """Как посчитать одну дату прогноза по строкам витрины (аналог уже подобран backend'ом)."""
    forecast_date: datetime.date
    source_date: datetime.date
    is_analog: bool
    wday: int
    is_weekend: int


class AnalyzeTask(BaseModel):
    analysis_id: int
    forecast_horizon_days: int = Field(gt=0)
    darkstore: Darkstore
    dataset: list[DatasetRow] = Field(default_factory=list)

    products: list[Product] = Field(default_factory=list)

    forecast_dates: list[datetime.date] = Field(default_factory=list)

    forecast_dates_strict: bool = False

    price_plan: list[PricePlanRow] = Field(default_factory=list)

    feature_rows: list[FeatureRow] = Field(default_factory=list)

    forecast_plan: list[ForecastPlanItem] = Field(default_factory=list)


class Recommendation(BaseModel):
    product_id: int
    recommended_purchase: int = Field(ge=0)
    predicted_demand: float | None = None
    current_balance: int | None = None
    reason: str | None = None


class AnalyzeResult(BaseModel):
    status: Literal["completed", "failed"]
    recommendations: list[Recommendation] = Field(default_factory=list)

    external_factors: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    generated_at: datetime.datetime | None = None
