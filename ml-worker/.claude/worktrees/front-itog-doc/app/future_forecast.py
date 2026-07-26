import datetime
import logging
from pathlib import Path

from config import settings

logger = logging.getLogger(__name__)


_model = None
_feature_columns: list[str] | None = None


_WEEKEND_WDAYS = {1, 2}


def _m5_wday(day: datetime.date) -> int:
    return ((day.weekday() + 2) % 7) + 1


def _load_model():
    global _model, _feature_columns
    if _model is None:
        import json

        from catboost import CatBoostRegressor

        model = CatBoostRegressor()
        model.load_model(str(settings.catboost_path))
        info = json.loads(settings.features_json_path.read_text(encoding="utf-8"))
        _model = model
        _feature_columns = list(info["feature_columns"])
        logger.info("Модель загружена в память (%d признаков)", len(_feature_columns))
    return _model, _feature_columns


def pick_analog(
    target: datetime.date, available: set[tuple[int, int, int]]
) -> datetime.date | None:
    if not available:
        return None

    same_day = [y for (y, m, d) in available if (m, d) == (target.month, target.day)]
    if same_day:
        return datetime.date(max(same_day), target.month, target.day)

    same_month_years = [y for (y, m, _) in available if m == target.month]
    if same_month_years:
        year = max(same_month_years)
        days = [d for (y, m, d) in available if y == year and m == target.month]
        nearest = min(days, key=lambda d: abs(d - target.day))
        return datetime.date(year, target.month, nearest)

    latest = max(available)
    return datetime.date(*latest)


def forecast_day(
    store_id: str,
    target: datetime.date,
    analog: datetime.date,
    data_path: Path,
    price_by_item: dict[str, float] | None = None,
    chunksize: int | None = None,
):
    import numpy as np
    import pandas as pd

    model, feature_columns = _load_model()
    store_col = settings.MODEL_STORE_COL
    item_col = settings.MODEL_ITEM_COL
    usecols = set(feature_columns) | {"year", "month", "day", item_col, store_col}

    parts = []
    for chunk in pd.read_csv(
        data_path,
        usecols=lambda c: c in usecols,
        chunksize=chunksize or settings.MODEL_CHUNKSIZE,
    ):
        for col in ("year", "month", "day"):
            if col in chunk.columns:
                chunk[col] = pd.to_numeric(chunk[col], errors="coerce")
        chunk = chunk.dropna(subset=["year", "month", "day"])

        if store_col in chunk.columns:
            chunk = chunk[chunk[store_col].astype(str) == str(store_id)]
            if chunk.empty:
                continue

        mask = (
            (chunk["year"].astype("Int64") == analog.year)
            & (chunk["month"].astype("Int64") == analog.month)
            & (chunk["day"].astype("Int64") == analog.day)
        )
        chunk = chunk.loc[mask]
        if not chunk.empty:
            parts.append(chunk.copy())

    if not parts:
        raise ValueError(
            f"нет строк дня-аналога {analog.isoformat()} для store_id={store_id} в {data_path.name}"
        )

    df = pd.concat(parts, ignore_index=True)

    missing = [c for c in feature_columns if c not in df.columns]
    if missing:
        raise ValueError(f"в витрине не хватает колонок модели: {missing}")

    df = df.replace([np.inf, -np.inf], np.nan).dropna(subset=feature_columns).reset_index(drop=True)
    if df.empty:
        raise ValueError(f"после очистки NaN не осталось строк дня-аналога {analog.isoformat()}")

    wday = _m5_wday(target)
    if "wday" in df.columns:
        df["wday"] = wday
    if "is_weekend" in df.columns:
        df["is_weekend"] = 1 if wday in _WEEKEND_WDAYS else 0

    patched_prices = 0
    if price_by_item and "sell_price" in df.columns:
        mapped = df[item_col].astype(str).map(price_by_item)
        patched_prices = int(mapped.notna().sum())
        df.loc[mapped.notna(), "sell_price"] = mapped[mapped.notna()].astype(float)

    preds = np.expm1(model.predict(df[feature_columns]))

    result = pd.DataFrame(
        {
            "date": target.isoformat(),
            "store_id": df[store_col].astype(str) if store_col in df.columns else str(store_id),
            "item_id": df[item_col].astype(str) if item_col in df.columns else None,
            "prediction_sales": preds.astype(float),
        }
    )
    result["analog_date"] = analog.isoformat()

    logger.info(
        "    аналог %s -> %s: %d товаров, день недели пропатчен (wday=%d)%s",
        analog.isoformat(),
        target.isoformat(),
        len(result),
        wday,
        f", цен подставлено {patched_prices}" if patched_prices else "",
    )
    return result
