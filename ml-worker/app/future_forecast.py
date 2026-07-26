"""Загрузка и применение LightGBM-модели спроса (две модели: базовые продажи + промо).

Итоговая прод-модель — 100% LightGBM (бленд выбрал LGBM=1.0 для обоих таргетов). На вход
идёт DataFrame с колонками из `features.json` (`feature_cols` + `cat_features`), таргеты в
`log1p` → на инференсе `expm1` + clip ≥ 0. Итоговый спрос = продажи + промо-продажи.
"""
import datetime
import logging

from config import settings

logger = logging.getLogger(__name__)


_models = None            # (sales_booster, promo_booster)
_feature_cols: list[str] | None = None
_cat_features: list[str] | None = None


_WEEKEND_WDAYS = {1, 2}


def _m5_wday(day: datetime.date) -> int:
    return ((day.weekday() + 2) % 7) + 1


def _load_model():
    """Ленивая загрузка двух LightGBM-моделей и списка фич. Кэшируется в памяти."""
    global _models, _feature_cols, _cat_features
    if _models is None:
        import json

        from lightgbm import Booster

        info = json.loads(settings.features_json_path.read_text(encoding="utf-8"))
        _feature_cols = list(info.get("feature_cols") or info.get("feature_columns") or [])
        _cat_features = list(info.get("cat_features") or [])

        sales = Booster(model_file=str(settings.lgbm_sales_path))
        promo = Booster(model_file=str(settings.lgbm_promo_path))
        _models = (sales, promo)
        logger.info(
            "LightGBM загружен: %d фич (%d категориальных), sales=%s promo=%s",
            len(_feature_cols),
            len(_cat_features),
            settings.lgbm_sales_path.name,
            settings.lgbm_promo_path.name,
        )
    return _models, _feature_cols, _cat_features


def predict_units(df):
    """DataFrame признаков → массив прогноза спроса (продажи + промо) по строкам.

    Недостающие фичи достраиваются (числовые → 0, категориальные → "unknown"), как в
    эталонном predict.py, чтобы инференс не падал, если во витрине нет части колонок.
    """
    import numpy as np
    import pandas as pd

    (sales_model, promo_model), feature_cols, cat_features = _load_model()
    cats = set(cat_features)

    df = df.copy()
    for c in feature_cols:
        if c not in df.columns:
            df[c] = "unknown" if c in cats else 0.0

    X = df[feature_cols].copy()
    for c in feature_cols:
        if c in cats:
            X[c] = X[c].astype("category")
        else:
            X[c] = pd.to_numeric(X[c], errors="coerce")
    num_cols = [c for c in feature_cols if c not in cats]
    X[num_cols] = X[num_cols].replace([np.inf, -np.inf], np.nan).fillna(0)

    pred_sales = np.clip(np.expm1(sales_model.predict(X)), 0, None)
    pred_promo = np.clip(np.expm1(promo_model.predict(X)), 0, None)
    return pred_sales + pred_promo


def pick_analog(
    target: datetime.date, available: set[tuple[int, int, int]]
) -> datetime.date | None:
    """Сезонный аналог будущей даты среди дат витрины (для legacy CSV-пути)."""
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
    return datetime.date(*max(available))


def forecast_day(*args, **kwargs):
    """Legacy CSV-путь по дню-аналогу не поддержан для LightGBM.

    Витрина теперь приходит из БД backend'а (feature_rows), расчёт идёт в
    `ml_model._predict_demand_from_task`. Если включён CSV-фолбэк — он не применим.
    """
    raise NotImplementedError(
        "CSV-путь по дню-аналогу не поддержан для LightGBM — используйте витрину из БД "
        "(feature_rows в задаче), MODEL_ALLOW_CSV_FALLBACK должен быть false"
    )
