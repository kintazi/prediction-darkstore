from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime, date as date_type
from typing import Optional, Any
from models import AnalysisStatus


class MLAnalysisRead(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "id": 42,
                "darkstore_id": 10,
                "requested_by": 3,
                "status": "completed",
                "result": {
                    "recommendations": [
                        {
                            "product_id": 555,
                            "recommended_purchase": 30,
                            "predicted_demand": 70.0,
                            "current_balance": 40,
                            "reason": "Прогноз спроса 70 шт при остатке 40; +праздник +акция",
                        }
                    ],
                    "external_factors": {
                        "holidays": ["2026-06-12"],
                        "weather": {"avg_temp": 24, "precipitation_mm": 0},
                    },
                    "generated_at": "2026-07-17T10:15:00+00:00",
                },
                "error": None,
                "created_at": "2026-07-17T10:14:30+00:00",
                "claimed_at": "2026-07-17T10:14:31+00:00",
                "completed_at": "2026-07-17T10:15:01+00:00",
            }
        },
    )

    id: int = Field(..., description="Идентификатор задачи/анализа")
    darkstore_id: int = Field(..., description="ID даркстора")
    requested_by: Optional[int] = Field(None, description="ID аккаунта, запустившего анализ")
    target_date: Optional[date_type] = Field(
        None,
        description="Если задан — расход считался ровно за этот день, а не за горизонт в несколько дней",
    )
    status: AnalysisStatus = Field(..., description="Статус: pending / processing / completed / failed")
    result: Optional[Any] = Field(None, description="Результат воркера: рекомендации по закупке и внешние факторы")
    error: Optional[str] = Field(None, description="Текст ошибки, если статус failed")
    created_at: datetime = Field(..., description="Когда задача поставлена в очередь")
    claimed_at: Optional[datetime] = Field(None, description="Когда задачу забрал воркер")
    completed_at: Optional[datetime] = Field(None, description="Когда задача завершена")


class DatasetRow(BaseModel):
    darkstore_id: int
    product_id: int
    category_id: int
    date: date_type
    balance: int = Field(..., description="Остаток на складе на дату")
    price: float
    discount: float
    sell_count: int = Field(
        ...,
        description=(
            "Таргет: сколько штук продано ровно за календарные сутки `date` "
            "(не агрегат за неделю/месяц). Дни без продаж приходят строкой с 0, а не "
            "отсутствуют — иначе у модели едут лаги и скользящие окна."
        ),
    )


class ProductInfo(BaseModel):
    product_id: int
    product_name: str
    category_id: int
    category_name: str
    balance: int = Field(..., description="Текущий остаток на складе")
    price: float
    discount: float
    ml_item_id: Optional[str] = Field(
        None,
        description=(
            "ID этого товара в обучающей витрине модели. Присылается, только если маппинг "
            "задан на backend'е (ML_ITEM_ID_MAP). Если поля нет — воркер берёт маппинг из своего .env."
        ),
    )


class DarkStoreInfo(BaseModel):
    id: int
    region: str
    town: str = Field(..., description="Город — используется воркером для парсинга погоды/праздников/конкурентов")
    street: str
    house: int
    ml_store_id: Optional[str] = Field(
        None,
        description=(
            "ID этого даркстора в обучающей витрине модели. Присылается, только если маппинг "
            "задан на backend'е (ML_STORE_ID_MAP). Если поля нет — воркер берёт маппинг из своего .env."
        ),
    )


class FeatureRow(BaseModel):
    """Одна строка витрины признаков (`ml_feature_mart`) для воркера.

    `data` — исходная строка витрины целиком (все признаковые колонки модели, как их
    ждёт `features.json`). `source_date` — дата, за которую взяты признаки: для исторической
    даты совпадает с датой прогноза, для будущей — это дата-аналог (см. `ForecastPlanItem`).
    """
    source_date: date_type
    store_id: str = Field(..., description="ID магазина в витрине модели")
    item_id: str = Field(..., description="ID товара в витрине модели")
    sales: Optional[float] = Field(None, description="Фактические продажи в строке-источнике (таргет)")
    data: dict[str, Any] = Field(..., description="Полная строка витрины: все признаки модели")


class ForecastPlanItem(BaseModel):
    """Как воркеру посчитать одну дату прогноза по строкам витрины.

    Аналог для будущих дат backend подбирает сам (у него теперь и лежит витрина), поэтому
    воркеру остаётся только применить модель: взять строки `source_date`, при `is_analog`
    пропатчить день недели (`wday`/`is_weekend`) под целевую дату и предсказать.
    """
    forecast_date: date_type = Field(..., description="Дата, которую прогнозируем")
    source_date: date_type = Field(..., description="Дата витрины, откуда берутся признаки")
    is_analog: bool = Field(..., description="true — source_date это сезонный аналог будущей даты")
    wday: int = Field(..., description="День недели целевой даты в кодировке витрины (M5 wday 1..7)")
    is_weekend: int = Field(..., description="1 если целевая дата — выходной, иначе 0")


class PricePlanRow(BaseModel):
    """Плановая цена товара на дату горизонта прогноза.

    Ценовые признаки дают ~40% важности модели (sell_price, sell_price_rel_7,
    sell_price_rolling_*), поэтому воркеру нужна цена не только в прошлом, но и на
    те дни, которые он прогнозирует.
    """
    product_id: int
    date: date_type
    price: float
    discount: float


class AnalyzeTask(BaseModel):
    """Задача, которую воркер забирает из очереди (pull). Возвращается со статусом 200.

    Если задач нет — backend отвечает 204 No Content (пустое тело).
    """
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "analysis_id": 42,
                "forecast_horizon_days": 3,
                "forecast_dates": ["2026-07-19", "2026-07-20", "2026-07-21"],
                "darkstore": {"id": 10, "ml_store_id": "0", "region": "Москва", "town": "Москва",
                              "street": "Тверская", "house": 12},
                "dataset": [
                    {"darkstore_id": 10, "product_id": 555, "category_id": 3, "date": "2026-06-01",
                     "balance": 40, "price": 89.9, "discount": 0.0, "sell_count": 12},
                    {"darkstore_id": 10, "product_id": 555, "category_id": 3, "date": "2026-06-02",
                     "balance": 40, "price": 89.9, "discount": 0.0, "sell_count": 0}
                ],
                "products": [
                    {"product_id": 555, "ml_item_id": "0", "product_name": "Молоко 3.2%", "category_id": 3,
                     "category_name": "Молочные продукты", "balance": 40, "price": 89.9, "discount": 0.0}
                ],
                "price_plan": [
                    {"product_id": 555, "date": "2026-07-19", "price": 89.9, "discount": 0.0},
                    {"product_id": 555, "date": "2026-07-20", "price": 89.9, "discount": 0.0}
                ],
            }
        }
    )

    analysis_id: int = Field(..., description="ID задачи. Верните его же при отправке результата.")
    forecast_horizon_days: int = Field(..., description="На сколько дней вперёд прогнозировать спрос")
    forecast_dates: list[date_type] = Field(
        default_factory=list,
        description=(
            "Явный список дат прогноза (со следующего дня, `forecast_horizon_days` штук). "
            "Если пришёл — считайте по нему; период не всегда начинается «с завтра»."
        ),
    )
    forecast_dates_strict: bool = Field(
        False,
        description=(
            "true — даты выбрал пользователь (запрос расхода за конкретный день). Подменять их "
            "своим MODEL_ANCHOR_DATE нельзя: если такой даты в витрине нет, верните `failed`. "
            "false — даты сгенерированы автоматически, откат на MODEL_ANCHOR_DATE допустим."
        ),
    )
    darkstore: DarkStoreInfo = Field(..., description="Даркстор (в т.ч. город для парсинга внешних факторов)")
    dataset: list[DatasetRow] = Field(
        ...,
        description=(
            "Историческая витрина продаж (обучающая выборка): непрерывный ряд дат без "
            "пропусков за последние ML_DATASET_HISTORY_DAYS дней, дни без продаж — с sell_count=0."
        ),
    )
    products: list[ProductInfo] = Field(..., description="Текущий каталог/остатки — по этим товарам нужны рекомендации")
    price_plan: list[PricePlanRow] = Field(
        default_factory=list,
        description=(
            "Плановые цены на даты горизонта. Backend не ведёт план цен, поэтому текущая "
            "цена/скидка продлевается на весь горизонт — воркеру это нужно как значение "
            "признака sell_price на прогнозируемые дни."
        ),
    )
    feature_rows: list[FeatureRow] = Field(
        default_factory=list,
        description=(
            "Строки витрины признаков (`ml_feature_mart`) на нужные даты, уже выбранные "
            "backend'ом из БД. Если список непустой — воркер считает прогноз по ним и НЕ "
            "читает никакой CSV. Пусто — витрина в БД для этого магазина не загружена, "
            "воркер откатывается на локальный CSV (legacy) или на эвристику."
        ),
    )
    forecast_plan: list[ForecastPlanItem] = Field(
        default_factory=list,
        description=(
            "План расчёта: на какие даты и по каким строкам витрины (`source_date`, аналоги) "
            "считать. Присутствует только вместе с `feature_rows` и включает режим работы "
            "воркера от БД."
        ),
    )


class Recommendation(BaseModel):
    product_id: int = Field(..., description="ID товара")
    recommended_purchase: int = Field(..., description="Сколько единиц рекомендуется закупить")
    predicted_demand: Optional[float] = Field(None, description="Прогноз спроса на горизонт")
    current_balance: Optional[int] = Field(None, description="Текущий остаток, учтённый воркером")
    reason: Optional[str] = Field(None, description="Короткое объяснение рекомендации")


class AnalyzeResult(BaseModel):
    """Результат, который воркер присылает на POST /internal/ml/tasks/{analysis_id}/result."""
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "completed",
                "recommendations": [
                    {"product_id": 555, "recommended_purchase": 30, "predicted_demand": 70.0,
                     "current_balance": 40, "reason": "Прогноз спроса 70 шт при остатке 40; +праздник +акция"}
                ],
                "external_factors": {
                    "holidays": ["2026-06-12"],
                    "weather": {"avg_temp": 24, "precipitation_mm": 0},
                    "competitor_prices": [{"product_id": 555, "min_price": 85.0}],
                    "promotions": [{"product_id": 555, "type": "discount", "value": 10}],
                },
                "error": None,
                "generated_at": "2026-07-17T10:15:00+00:00",
            }
        }
    )

    status: AnalysisStatus = Field(..., description="Итоговый статус: completed или failed")
    recommendations: list[Recommendation] = Field(default_factory=list, description="Рекомендации по закупке")
    external_factors: Optional[dict] = Field(None, description="Разобранные факторы: праздники, погода, цены конкурентов, распродажи")
    error: Optional[str] = Field(None, description="Текст ошибки, если status = failed")
    generated_at: Optional[datetime] = Field(None, description="Момент формирования результата на стороне воркера")
