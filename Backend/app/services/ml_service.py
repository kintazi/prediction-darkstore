"""Сервисный слой очереди ML-задач.

Backend не обращается к воркерам сам (pull-модель): воркеры забирают задачи запросом
`GET /internal/ml/tasks/next` и присылают результат на `POST .../result`. Здесь —
только сборка полезной нагрузки задачи из БД и сохранение результата.
"""
import logging
from datetime import date as date_type, timedelta
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

import models
from config import settings
from crud import darkstore_crud, feature_mart_crud
from schemas import ml_schemas

logger = logging.getLogger(__name__)


_WEEKEND_WDAYS = {1, 2}


def _m5_wday(day: date_type) -> int:
    """День недели в кодировке витрины M5: суббота=1 … пятница=7."""
    return ((day.weekday() + 2) % 7) + 1


def _pick_analog(target: date_type, available: list[date_type]) -> Optional[date_type]:
    """Сезонный аналог будущей даты среди дат витрины (та же логика, что была у воркера).

    Приоритет: тот же день-месяц (последний доступный год) → тот же месяц (ближайший день
    в последнем доступном году) → самая свежая дата витрины.
    """
    if not available:
        return None

    same_day = [d.year for d in available if (d.month, d.day) == (target.month, target.day)]
    if same_day:
        return date_type(max(same_day), target.month, target.day)

    same_month_years = [d.year for d in available if d.month == target.month]
    if same_month_years:
        year = max(same_month_years)
        days = [d.day for d in available if d.year == year and d.month == target.month]
        nearest = min(days, key=lambda d: abs(d - target.day))
        return date_type(year, target.month, nearest)

    return max(available)


async def _build_feature_payload(
    db: AsyncSession,
    store_id: str,
    forecast_dates: list[date_type],
) -> tuple[list[ml_schemas.FeatureRow], list[ml_schemas.ForecastPlanItem]]:
    """Достаёт из витрины строки признаков на даты прогноза (с подбором аналогов).

    Возвращает (строки витрины, план расчёта). Пустой результат означает, что витрины
    для этого магазина в БД нет — воркер сам решит, откатываться на CSV или на эвристику.
    """
    available = await feature_mart_crud.get_store_dates(db=db, store_id=store_id)
    if not available:
        known = await feature_mart_crud.list_store_ids(db=db)
        if known:
            logger.warning(
                "Витрина: для store_id=%s строк в БД НЕТ, а в витрине есть магазины %s. "
                "Скорее всего не совпал маппинг: задайте ML_FEATURE_STORE_ID=<один из этих> "
                "или ML_STORE_ID_MAP={'<darkstore_id>':'<store_id витрины>'}. Пока задача "
                "уйдёт без feature_rows.",
                store_id, known,
            )
        else:
            logger.warning(
                "Витрина признаков в БД пуста (таблица ml_feature_mart без строк) — "
                "загрузите её скриптом tools/load_feature_mart.py. store_id=%s.",
                store_id,
            )
        return [], []

    available_set = set(available)
    plan: list[ml_schemas.ForecastPlanItem] = []
    needed_dates: set[date_type] = set()

    for forecast_date in forecast_dates:
        if forecast_date in available_set:
            source_date, is_analog = forecast_date, False
        elif settings.ML_FEATURE_FUTURE_MODE:
            source_date, is_analog = _pick_analog(forecast_date, available), True
        else:
            continue
        if source_date is None:
            continue

        wday = _m5_wday(forecast_date)
        plan.append(
            ml_schemas.ForecastPlanItem(
                forecast_date=forecast_date,
                source_date=source_date,
                is_analog=is_analog,
                wday=wday,
                is_weekend=1 if wday in _WEEKEND_WDAYS else 0,
            )
        )
        needed_dates.add(source_date)

    if not needed_dates:
        return [], []

    rows = await feature_mart_crud.get_rows_for_dates(
        db=db, store_id=store_id, dates=sorted(needed_dates)
    )
    feature_rows = [
        ml_schemas.FeatureRow(
            source_date=row.date,
            store_id=row.store_id,
            item_id=row.item_id,
            sales=row.sales,
            data=row.data,
        )
        for row in rows
    ]
    logger.info(
        "Витрина признаков: store_id=%s, дат прогноза=%d, дат-источников=%d, строк=%d.",
        store_id, len(forecast_dates), len(needed_dates), len(feature_rows),
    )
    return feature_rows, plan


def _densify_dataset(
    rows: list[models.OrderedProduct],
    start: date_type,
    end: date_type,
) -> list[ml_schemas.DatasetRow]:
    """Достраивает непрерывный ряд дат по каждому товару, дни без продаж — с `sell_count=0`.

    Модель опирается на скользящие окна (топ-признак — среднее за 60 дней) и лаги до 56 дней.
    Пропущенный день не «пропускается» этими окнами, а сдвигает весь ряд, поэтому дырки в
    датах портят прогноз. В БД строка появляется только когда была продажа, — значит,
    нулевые дни backend обязан достроить сам.

    Остаток/цена/скидка для достроенного дня берутся с последнего известного дня (forward-fill),
    а до первой продажи — со следующего известного (backward-fill): цена товара в этот день
    была той же, продаж просто не было.
    """
    by_product: dict[int, dict[date_type, models.OrderedProduct]] = {}
    for row in rows:
        by_product.setdefault(row.product_id, {})[row.date] = row

    dense: list[ml_schemas.DatasetRow] = []
    for product_id, observed in by_product.items():
        carried = observed[min(observed)]
        day = start
        while day <= end:
            row = observed.get(day)
            if row is not None:
                carried = row
            dense.append(
                ml_schemas.DatasetRow(
                    darkstore_id=carried.darkstore_id,
                    product_id=product_id,
                    category_id=carried.category_id,
                    date=day,
                    balance=carried.balance,
                    price=carried.price,
                    discount=carried.discount,
                    sell_count=row.sell_count if row is not None else 0,
                )
            )
            day += timedelta(days=1)
    return dense


async def build_task_payload(db: AsyncSession, analysis: models.MLAnalysis) -> ml_schemas.AnalyzeTask:
    """Собирает задачу для воркера: город даркстора + витрина продаж + текущие остатки."""
    darkstore = await darkstore_crud.get_darkstore_by_id(db=db, darkstore_id=analysis.darkstore_id)
    products = await darkstore_crud.get_products(db=db, darkstore_id=analysis.darkstore_id)

    dataset: list[ml_schemas.DatasetRow] = []
    if products:
        last_date = await darkstore_crud.get_last_order_date(db=db, darkstore_id=analysis.darkstore_id)
        if last_date is not None:
            window_start = last_date - timedelta(days=settings.ML_DATASET_HISTORY_DAYS - 1)
            ordered = await darkstore_crud.get_ordered_products(
                db=db, darkstore_id=analysis.darkstore_id, since=window_start
            )
            dataset = _densify_dataset(rows=ordered, start=window_start, end=last_date)
    else:
        logger.warning(
            "Анализ %s: у даркстора %s пустой каталог products — воркер уйдёт в режим полного "
            "каталога и вернёт коды товаров своей витрины без остатков.",
            analysis.id, analysis.darkstore_id,
        )

    if analysis.target_date is not None:
        horizon = 1
        forecast_dates = [analysis.target_date]
    else:
        horizon = settings.ML_FORECAST_HORIZON_DAYS
        today = date_type.today()
        forecast_dates = [today + timedelta(days=offset) for offset in range(1, horizon + 1)]

    # ID магазина в витрине модели: пер-дарксторный маппинг → глобальный override → наш id.
    ml_store_id = settings.ML_STORE_ID_MAP.get(str(darkstore.id))
    mart_store_id = ml_store_id or settings.ML_FEATURE_STORE_ID or str(darkstore.id)
    logger.info(
        "Анализ %s: даркстор %s → store_id витрины=%s (источник: %s).",
        analysis.id, darkstore.id, mart_store_id,
        "ML_STORE_ID_MAP" if ml_store_id
        else ("ML_FEATURE_STORE_ID" if settings.ML_FEATURE_STORE_ID else "id даркстора"),
    )
    feature_rows, forecast_plan = await _build_feature_payload(
        db=db, store_id=mart_store_id, forecast_dates=forecast_dates
    )

    return ml_schemas.AnalyzeTask(
        analysis_id=analysis.id,
        forecast_horizon_days=horizon,
        forecast_dates=forecast_dates,
        forecast_dates_strict=analysis.target_date is not None,
        darkstore=ml_schemas.DarkStoreInfo(
            id=darkstore.id,
            ml_store_id=mart_store_id,
            region=darkstore.region,
            town=darkstore.town,
            street=darkstore.street,
            house=darkstore.house,
        ),
        dataset=dataset,
        feature_rows=feature_rows,
        forecast_plan=forecast_plan,
        products=[
            ml_schemas.ProductInfo(
                product_id=product.id,
                ml_item_id=settings.ML_ITEM_ID_MAP.get(str(product.id)),
                product_name=product.name,
                category_id=category.id,
                category_name=category.name,
                balance=position.quantity,
                price=position.price,
                discount=position.discount,
            )
            for position, product, category in products
        ],
        price_plan=[
            ml_schemas.PricePlanRow(
                product_id=product.id,
                date=day,
                price=position.price,
                discount=position.discount,
            )
            for position, product, _category in products
            for day in forecast_dates
        ],
    )


FULL_CATALOG_MODE = "full_catalog"


def _worker_mode(external_factors: Optional[dict]) -> Optional[str]:
    """Режим расчёта воркера из `external_factors.model.mode`: full_catalog | by_products."""
    if not isinstance(external_factors, dict):
        return None
    model_info = external_factors.get("model")
    if not isinstance(model_info, dict):
        return None
    return model_info.get("mode")


async def _reconcile_full_catalog(
    db: AsyncSession,
    darkstore_id: int,
    recommendations: list[dict],
) -> tuple[list[dict], bool]:
    """Переводит рекомендации полного каталога в наши id и вычитает наши остатки.

    В режиме полного каталога список товаров перечисляет витрина модели, поэтому:
      * `product_id` — код витрины (в присланной модели это 0…3048), а не наш;
      * `current_balance` = null и `recommended_purchase` = весь прогнозный спрос,
        без вычета остатка — вычитать воркеру было нечего.

    Сшиваем это со своими данными ТОЛЬКО через явную карту `ML_ITEM_ID_MAP`. Сопоставлять
    по равенству id нельзя: коды витрины лежат в том же диапазоне, что и наши product_id,
    и совпадение будет случайным — мы молча подставили бы остаток чужого товара.
    Если карта не задана, результат сохраняется как пришёл.

    Возвращает (рекомендации, признак что сшивка выполнена).
    """
    reverse_map = {item_id: our_id for our_id, item_id in settings.ML_ITEM_ID_MAP.items()}
    if not reverse_map:
        return recommendations, False

    products = await darkstore_crud.get_products(db=db, darkstore_id=darkstore_id)
    balances = {product.id: position.quantity for position, product, _category in products}

    for rec in recommendations:
        our_id = reverse_map.get(str(rec.get("product_id")))
        if our_id is None:
            rec["product_id_source"] = "model_catalog"
            continue
        rec["product_id"] = int(our_id)
        rec["product_id_source"] = "backend"
        balance = balances.get(int(our_id))
        if balance is None or rec.get("current_balance") is not None:
            continue
        demand = rec.get("recommended_purchase") or 0
        rec["recommended_purchase_worker"] = demand
        rec["current_balance"] = balance
        rec["recommended_purchase"] = max(0, demand - balance)
    return recommendations, True


async def store_result(
    db: AsyncSession,
    analysis: models.MLAnalysis,
    result: ml_schemas.AnalyzeResult,
) -> models.MLAnalysis:
    """Сохраняет присланный воркером результат и закрывает задачу."""
    from crud import ml_crud

    if result.status == models.AnalysisStatus.failed:
        return await ml_crud.set_analysis_status(
            db=db, analysis=analysis, status=models.AnalysisStatus.failed,
            error=result.error or "Воркер сообщил об ошибке.", completed=True,
        )

    recommendations = [r.model_dump() for r in result.recommendations]
    mode = _worker_mode(result.external_factors)
    reconciled = False
    if mode == FULL_CATALOG_MODE:
        recommendations, reconciled = await _reconcile_full_catalog(
            db=db, darkstore_id=analysis.darkstore_id, recommendations=recommendations,
        )
        logger.info(
            "Анализ %s: режим полного каталога, %d рекомендаций, сшивка с нашим каталогом: %s.",
            analysis.id, len(recommendations), "да" if reconciled else "нет (ML_ITEM_ID_MAP пуст)",
        )

    payload = {
        "recommendations": recommendations,
        "external_factors": result.external_factors,
        "generated_at": result.generated_at.isoformat() if result.generated_at else None,
        "mode": mode,
        "reconciled_with_catalog": reconciled,
    }
    return await ml_crud.set_analysis_status(
        db=db, analysis=analysis, status=models.AnalysisStatus.completed,
        result=payload, completed=True,
    )
