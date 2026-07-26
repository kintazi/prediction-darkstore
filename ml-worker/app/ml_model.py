import datetime
import hashlib
import json
import logging
import math
import os
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from config import settings
from future_forecast import forecast_day, pick_analog
from ml import predict as heuristic_predict
from schemas import AnalyzeTask, Darkstore, Product

logger = logging.getLogger(__name__)


class ModelUnavailable(RuntimeError):
    pass


_entrypoint: Callable | None = None


_DATE_CACHE: dict[tuple, tuple[set, dict]] = {}


def _load_entrypoint() -> Callable:
    global _entrypoint
    if _entrypoint is None:
        try:
            from prognos_function import run_prediction_fast
        except Exception as exc:
            raise ModelUnavailable(f"не удалось импортировать prognos_function: {exc}") from exc
        _entrypoint = run_prediction_fast
    return _entrypoint


def _clean_float(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _mapped_store_id(darkstore: Darkstore) -> str:
    if settings.MODEL_STORE_ID:
        return settings.MODEL_STORE_ID
    if darkstore.ml_store_id:
        return str(darkstore.ml_store_id)
    return settings.store_id_map.get(str(darkstore.id), str(darkstore.id))


def _mapped_item_id(product: Product) -> str:
    if product.ml_item_id:
        return str(product.ml_item_id)
    return settings.item_id_map.get(str(product.product_id), str(product.product_id))


def _product_id_from_item(item_id: str) -> int | None:
    mapped = settings.item_id_map_reverse.get(str(item_id))
    if mapped is not None:
        return mapped
    try:
        return int(str(item_id))
    except ValueError:
        return None


def _anchor_dates(horizon_days: int) -> list[datetime.date]:
    anchor = settings.anchor_date
    days = max(1, min(horizon_days, settings.MODEL_MAX_HORIZON_DAYS))
    return [anchor + datetime.timedelta(days=i) for i in range(1, days + 1)]


def _horizon_dates(task: AnalyzeTask) -> list[datetime.date]:
    cap = max(1, settings.MODEL_MAX_HORIZON_DAYS)
    if task.forecast_dates:
        return sorted(task.forecast_dates)[:cap]
    return _anchor_dates(task.forecast_horizon_days)


def _per_store_trusted() -> bool:
    manifest = settings.per_store_dir / ".manifest.json"
    if not manifest.is_file():
        if settings.per_store_dir.is_dir() and any(settings.per_store_dir.glob("*.csv")):
            logger.warning(
                "В %s есть CSV, но нет .manifest.json — нарезка считается НЕЗАВЕРШЁННОЙ "
                "и игнорируется (читаю общую витрину). Если нарезка полная, допишите "
                "манифест; если оборвалась — удалите каталог и пересоздайте",
                settings.per_store_dir,
            )
        return False

    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data.get("kind") == "slice":
            logger.info(
                "Нарезка — срез по датам %s … %s (%s из %s дат витрины). Прогноз возможен "
                "только внутри этого диапазона; вне его воркер скажет, какие даты есть",
                data.get("date_min"),
                data.get("date_max"),
                data.get("dates_kept"),
                data.get("dates_total"),
            )
        src = settings.data_csv_path
        if src.is_file():
            stat = src.stat()
            if int(data.get("source_size", -1)) != stat.st_size:
                logger.warning(
                    "Манифест нарезки не совпадает с витриной по размеру (%s против %s) — "
                    "нарезка устарела, читаю общую витрину",
                    data.get("source_size"),
                    stat.st_size,
                )
                return False
    except Exception as exc:
        logger.warning("Манифест нарезки нечитаем (%s) — читаю общую витрину", exc)
        return False
    return True


def _manifest() -> dict | None:
    if not _per_store_trusted():
        return None
    try:
        return json.loads((settings.per_store_dir / ".manifest.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def _data_path_for_day(store_id: str, day: datetime.date) -> Path:
    month_file = settings.per_store_dir / store_id / f"{day.year:04d}-{day.month:02d}.csv"
    if month_file.is_file() and _per_store_trusted():
        return month_file
    return _data_path_for_store(store_id)


def _data_path_for_store(store_id: str) -> Path:
    per_store = settings.per_store_dir / f"{store_id}.csv"
    if per_store.is_file() and _per_store_trusted():
        logger.info("Использую нарезку по магазину: %s", per_store.name)
        return per_store
    return settings.data_csv_path


def _index_cache_file(key: tuple) -> Path:
    digest = hashlib.sha1("|".join(map(str, key)).encode("utf-8")).hexdigest()[:16]
    return settings.cache_dir / f"mart_dates_{digest}.json"


def _load_index_from_disk(key: tuple) -> tuple[set, dict] | None:
    path = _index_cache_file(key)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        dates = {tuple(d) for d in raw["dates"]}
        return dates, raw["info"]
    except Exception as exc:
        logger.warning("Кэш индекса дат повреждён (%s), пересчитываю: %s", path.name, exc)
        return None


def _save_index_to_disk(key: tuple, dates: set, info: dict) -> None:
    path = _index_cache_file(key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"dates": sorted(dates), "info": info}),
            encoding="utf-8",
        )
        logger.info("Индекс дат сохранён в кэш: %s", path)
    except OSError as exc:
        logger.warning("Не удалось сохранить кэш индекса дат: %s", exc)


def _mart_dates(data_path: Path, store_id: str) -> tuple[set[tuple[int, int, int]], dict[str, Any]]:
    manifest = _manifest()
    if manifest and manifest.get("dates"):
        dates = {(int(s[:4]), int(s[5:7]), int(s[8:10])) for s in manifest["dates"]}
        info = {
            "rows_scanned": manifest.get("rows_kept"),
            "dates_available": len(dates),
            "date_min": manifest.get("date_min"),
            "date_max": manifest.get("date_max"),
            "index_seconds": 0.0,
            "from_cache": "manifest",
        }
        return dates, info

    stat = data_path.stat()
    key = (str(data_path), stat.st_size, int(stat.st_mtime), store_id)
    cached = _DATE_CACHE.get(key)
    if cached is not None:
        return cached[0], {**cached[1], "from_cache": "memory"}

    disk = _load_index_from_disk(key)
    if disk is not None:
        _DATE_CACHE[key] = disk
        logger.info(
            "Индекс дат витрины взят из кэша на диске: %d дат для store_id=%s (%s … %s)",
            disk[1]["dates_available"],
            store_id,
            disk[1]["date_min"],
            disk[1]["date_max"],
        )
        return disk[0], {**disk[1], "from_cache": "disk"}

    logger.info(
        "Индексирую даты витрины (только 4 колонки из 68): %s, store_id=%s — "
        "это разовая операция, результат кэшируется",
        data_path.name,
        store_id,
    )
    t0 = time.monotonic()
    import pandas as pd

    dates: set[tuple[int, int, int]] = set()
    rows = 0
    for chunk in pd.read_csv(
        data_path,
        usecols=lambda c: c in {settings.MODEL_STORE_COL, "year", "month", "day"},
        chunksize=max(settings.MODEL_CHUNKSIZE, 1_000_000),
    ):
        rows += len(chunk)
        if settings.MODEL_STORE_COL in chunk.columns:
            chunk = chunk[chunk[settings.MODEL_STORE_COL].astype(str) == store_id]
        if chunk.empty:
            continue
        trio = chunk[["year", "month", "day"]].dropna().drop_duplicates()
        dates.update((int(y), int(m), int(d)) for y, m, d in trio.values)

    elapsed = time.monotonic() - t0
    ordered = sorted(dates)
    info = {
        "rows_scanned": rows,
        "dates_available": len(ordered),
        "date_min": f"{ordered[0][0]:04d}-{ordered[0][1]:02d}-{ordered[0][2]:02d}"
        if ordered
        else None,
        "date_max": f"{ordered[-1][0]:04d}-{ordered[-1][1]:02d}-{ordered[-1][2]:02d}"
        if ordered
        else None,
        "index_seconds": round(elapsed, 1),
        "from_cache": False,
    }
    logger.info(
        "Витрина проиндексирована за %.0f сек: %d строк, %d дат для store_id=%s (%s … %s)",
        elapsed,
        rows,
        len(ordered),
        store_id,
        info["date_min"],
        info["date_max"],
    )
    _DATE_CACHE[key] = (dates, info)
    _save_index_to_disk(key, dates, info)
    return dates, info


def _check_artifacts(data_path: Path) -> None:
    for label, path in (
        ("витрина признаков (MODEL_DATA_PATH)", data_path),
        ("модель CatBoost (MODEL_PATH)", settings.catboost_path),
        ("список фич (MODEL_FEATURES_PATH)", settings.features_json_path),
    ):
        if not Path(path).is_file():
            raise ModelUnavailable(f"нет файла — {label}: {path}")


def _output_csv_path(analysis_id: int, day: datetime.date) -> tuple[str, bool]:
    if settings.MODEL_OUTPUT_DIR:
        out_dir = Path(settings.MODEL_OUTPUT_DIR)
        out_dir.mkdir(parents=True, exist_ok=True)
        return str(out_dir / f"prediction_{analysis_id}_{day.isoformat()}.csv"), False
    fd, name = tempfile.mkstemp(prefix="prediction_", suffix=".csv")
    os.close(fd)
    return name, True


def _predict_demand(task: AnalyzeTask) -> tuple[dict[int, float], dict[str, Any]]:
    run_prediction_fast = _load_entrypoint()

    store_id = _mapped_store_id(task.darkstore)
    data_path = _data_path_for_store(store_id)
    _check_artifacts(data_path)
    dates = _horizon_dates(task)
    dates_source = "forecast_dates из задачи" if task.forecast_dates else "MODEL_ANCHOR_DATE"

    full_catalog = not task.products

    item_to_product: dict[str, int] = {_mapped_item_id(p): p.product_id for p in task.products}

    size_gb = data_path.stat().st_size / 1024**3
    logger.info(
        "Прогноз analysis_id=%s: store_id=%s (%s), режим=%s, дат=%d (%s … %s, источник: %s), "
        "витрина=%s (%.1f ГБ)",
        task.analysis_id,
        store_id,
        "из задачи ml_store_id"
        if task.darkstore.ml_store_id and not settings.MODEL_STORE_ID
        else "из настроек воркера",
        "полный каталог" if full_catalog else "по товарам задачи",
        len(dates),
        dates[0].isoformat(),
        dates[-1].isoformat(),
        dates_source,
        data_path.name,
        size_gb,
    )

    future: list[datetime.date] = []
    if settings.MODEL_PREFLIGHT_DATES:
        available, index_info = _mart_dates(data_path, store_id)
        wanted = [d for d in dates if (d.year, d.month, d.day) in available]
        skipped = [d for d in dates if d not in wanted]

        if skipped and settings.MODEL_FUTURE_MODE and available:
            future = skipped
            skipped = []
            logger.info(
                "Дат вне витрины: %d (%s…%s) — считаю их по сезонному аналогу "
                "(режим MODEL_FUTURE_MODE)",
                len(future),
                future[0].isoformat(),
                future[-1].isoformat(),
            )

        if not wanted and not future and task.forecast_dates and task.forecast_dates_strict:
            raise ModelUnavailable(
                f"запрошен расход за {dates[0].isoformat()}"
                + (f"…{dates[-1].isoformat()}" if len(dates) > 1 else "")
                + f", но в витрине store_id={store_id} этих дат нет. "
                f"Витрина покрывает {index_info['date_min']} … {index_info['date_max']} — "
                f"выберите дату из этого диапазона. Подставлять другой день я не буду"
            )

        if not wanted and not future and task.forecast_dates:
            fallback = _anchor_dates(task.forecast_horizon_days)
            retry = [d for d in fallback if (d.year, d.month, d.day) in available]
            if retry:
                logger.warning(
                    "Ни одной из forecast_dates задачи (%s…%s) нет в витрине — считаю по "
                    "MODEL_ANCHOR_DATE (%s…%s). Прогноз строится на исторических датах: "
                    "для боевого режима витрина должна содержать даты горизонта",
                    dates[0].isoformat(),
                    dates[-1].isoformat(),
                    retry[0].isoformat(),
                    retry[-1].isoformat(),
                )
                dates, wanted, skipped = (
                    fallback,
                    retry,
                    [d for d in fallback if d not in retry],
                )
                dates_source = "MODEL_ANCHOR_DATE (forecast_dates вне витрины)"

        if not wanted and not future:
            raise ModelUnavailable(
                f"в витрине нет ни одной даты горизонта "
                f"{dates[0].isoformat()}…{dates[-1].isoformat()} для store_id={store_id}. "
                f"Витрина покрывает {index_info['date_min']} … {index_info['date_max']}. "
                f"Поставьте MODEL_ANCHOR_DATE={index_info['date_max']} (или раньше), "
                f"иначе прогнозировать не по чему"
            )
    else:
        wanted, skipped, index_info = dates, [], {"preflight": "disabled"}

    if skipped:
        logger.warning(
            "Пропускаю %d дат, которых нет в витрине (%s…): считаю только %d дн. — "
            "это экономит ~%.0f мин",
            len(skipped),
            skipped[0].isoformat(),
            len(wanted),
            len(skipped) * 10.0,
        )

    totals: dict[int, float] = defaultdict(float)
    days_with_data = 0
    day_errors: list[str] = []
    summaries: list[dict[str, Any]] = []
    unmappable_items: set[str] = set()
    started = time.monotonic()

    schedule = [(d, "history") for d in wanted] + [(d, "future") for d in future]
    schedule.sort(key=lambda pair: pair[0])
    analogs_used: dict[str, str] = {}

    price_by_item: dict[str, float] = {}
    if future and task.price_plan:
        by_product = {p.product_id: _mapped_item_id(p) for p in task.products}
        for row in task.price_plan:
            item = by_product.get(row.product_id)
            if item:
                price_by_item[item] = float(row.price)

    for position, (day, kind) in enumerate(schedule, start=1):
        day_path = _data_path_for_day(store_id, day)
        day_started = time.monotonic()
        summary: dict[str, Any] = {}

        if kind == "future":
            analog = pick_analog(day, available)
            if analog is None:
                day_errors.append(f"{day.isoformat()}: не нашлось дня-аналога в витрине")
                continue
            logger.info(
                "  [%d/%d] %s — будущая дата, беру признаки за %s",
                position,
                len(schedule),
                day.isoformat(),
                analog.isoformat(),
            )
            analog_path = _data_path_for_day(store_id, analog)
            try:
                result = forecast_day(
                    store_id=store_id,
                    target=day,
                    analog=analog,
                    data_path=analog_path,
                    price_by_item=price_by_item or None,
                )
            except ValueError as exc:
                logger.warning("  [%d/%d] %s — %s", position, len(schedule), day, exc)
                day_errors.append(f"{day.isoformat()}: {exc}")
                continue
            analogs_used[day.isoformat()] = analog.isoformat()
            summary = {
                "date": day.isoformat(),
                "rows_predicted": len(result),
                "pred_sum": float(result["prediction_sales"].sum()),
            }
        else:
            logger.info(
                "  [%d/%d] считаю %s — читаю %s%s",
                position,
                len(schedule),
                day.isoformat(),
                day_path.name,
                " целиком, это долго…" if day_path.stat().st_size > 2 * 1024**3 else "",
            )
            output_csv, cleanup = _output_csv_path(task.analysis_id, day)
            try:
                result, summary = run_prediction_fast(
                    store_value=store_id,
                    year=day.year,
                    month=day.month,
                    day=day.day,
                    item_value=None,
                    data_path=str(day_path),
                    model_path=str(settings.catboost_path),
                    features_path=str(settings.features_json_path),
                    target_col=settings.MODEL_TARGET_COL,
                    item_col=settings.MODEL_ITEM_COL,
                    store_col=settings.MODEL_STORE_COL,
                    chunksize=settings.MODEL_CHUNKSIZE,
                    output_csv=output_csv,
                )
            except ValueError as exc:
                logger.warning("  [%d/%d] %s — нет данных: %s", position, len(schedule), day, exc)
                day_errors.append(f"{day.isoformat()}: {exc}")
                continue
            finally:
                if cleanup:
                    try:
                        os.unlink(output_csv)
                    except OSError:
                        pass

        matched = result if full_catalog else result[result["item_id"].isin(item_to_product)]
        if matched.empty:
            logger.warning(
                "  [%d/%d] %s — витрина отдала %d строк, но ни один item_id задачи среди них "
                "не найден (проверьте MODEL_ITEM_ID_MAP)",
                position,
                len(schedule),
                day,
                len(result),
            )
            day_errors.append(f"{day.isoformat()}: ни один item_id задачи не найден в витрине")
            continue

        for item_id, pred in matched.groupby("item_id")["prediction_sales"].sum().items():
            value = _clean_float(pred)
            if value is None:
                continue
            if full_catalog:
                product_id = _product_id_from_item(item_id)
                if product_id is None:
                    unmappable_items.add(str(item_id))
                    continue
            else:
                product_id = item_to_product[str(item_id)]
            totals[product_id] += max(0.0, value)

        days_with_data += 1
        day_elapsed = time.monotonic() - day_started
        remaining = (len(schedule) - position) * day_elapsed
        logger.info(
            "  [%d/%d] %s готов за %.1f сек: строк=%d, товаров=%d, сумма прогноза=%.0f шт%s",
            position,
            len(schedule),
            day.isoformat(),
            day_elapsed,
            summary.get("rows_predicted", 0),
            len(matched),
            summary.get("pred_sum") or 0.0,
            f"; осталось ~{remaining:.0f} сек" if position < len(schedule) else "",
        )
        summaries.append(
            {
                "date": summary.get("date"),
                "rows_predicted": summary.get("rows_predicted"),
                "pred_sum": _clean_float(summary.get("pred_sum")),
                "MAE": _clean_float(summary.get("MAE")),
                "seconds": round(day_elapsed, 1),
            }
        )

    total_elapsed = time.monotonic() - started
    logger.info(
        "Прогноз посчитан за %.0f сек (%.1f мин): дней с данными=%d, товаров=%d",
        total_elapsed,
        total_elapsed / 60,
        days_with_data,
        len(totals),
    )

    if days_with_data == 0:
        raise ModelUnavailable(
            f"витрина не дала ни одного дня прогноза для store_id={store_id} "
            f"на {dates[0].isoformat()}…{dates[-1].isoformat()}: "
            + ("; ".join(day_errors[:3]) if day_errors else "нет строк")
        )

    scale = task.forecast_horizon_days / days_with_data
    demand = {pid: total * scale for pid, total in totals.items()}

    diagnostics = {
        "source": "catboost",
        "mode": "full_catalog" if full_catalog else "by_products",
        "unmappable_items": sorted(unmappable_items)[:10],
        "unmappable_items_count": len(unmappable_items),
        "data_path": str(data_path),
        "model_path": str(settings.catboost_path),
        "store_id": store_id,
        "anchor_date": settings.anchor_date.isoformat(),
        "dates_requested": [d.isoformat() for d in dates],
        "days_with_data": days_with_data,
        "horizon_days": task.forecast_horizon_days,
        "scale_to_horizon": round(scale, 4),
        "dates_source": dates_source,
        "seasonal_analogs": analogs_used,
        "days_from_analog": len(analogs_used),
        "dates_strict": task.forecast_dates_strict,
        "dates_skipped_absent": [d.isoformat() for d in skipped][:10],
        "dates_skipped_count": len(skipped),
        "mart_index": index_info,
        "seconds_total": round(total_elapsed, 1),
        "per_day": summaries,
        "day_errors": day_errors[:10],
    }
    return demand, diagnostics


def _predict_demand_from_task(task: AnalyzeTask) -> tuple[dict[int, float], dict[str, Any]]:
    """Прогноз по строкам витрины из задачи (`task.feature_rows`) — без чтения CSV.

    Витрину теперь держит backend в БД и присылает уже выбранные строки на нужные даты
    вместе с планом (`task.forecast_plan`): какие даты считать и по какой дате-источнику
    (для будущих дат это сезонный аналог, подобранный backend'ом). Здесь остаётся только
    применить модель: собрать DataFrame, для дат-аналогов пропатчить день недели и цену,
    предсказать и просуммировать по товарам. Логика агрегации и масштабирования на горизонт
    та же, что в CSV-пути `_predict_demand`.
    """
    import numpy as np
    import pandas as pd

    from future_forecast import predict_units

    store_id = _mapped_store_id(task.darkstore)
    item_col = settings.MODEL_ITEM_COL

    full_catalog = not task.products
    item_to_product: dict[str, int] = {_mapped_item_id(p): p.product_id for p in task.products}

    rows_by_source: dict[datetime.date, list] = defaultdict(list)
    for row in task.feature_rows:
        rows_by_source[row.source_date].append(row)

    price_by_item: dict[str, float] = {}
    if task.price_plan:
        by_product = {p.product_id: _mapped_item_id(p) for p in task.products}
        for row in task.price_plan:
            item = by_product.get(row.product_id)
            if item:
                price_by_item[item] = float(row.price)

    dates = sorted({item.forecast_date for item in task.forecast_plan})
    logger.info(
        "Прогноз analysis_id=%s из БД: store_id=%s, режим=%s, дат=%d (%s … %s), строк витрины=%d",
        task.analysis_id,
        store_id,
        "полный каталог" if full_catalog else "по товарам задачи",
        len(dates),
        dates[0].isoformat() if dates else "—",
        dates[-1].isoformat() if dates else "—",
        len(task.feature_rows),
    )

    totals: dict[int, float] = defaultdict(float)
    days_with_data = 0
    day_errors: list[str] = []
    summaries: list[dict[str, Any]] = []
    unmappable_items: set[str] = set()
    analogs_used: dict[str, str] = {}
    started = time.monotonic()

    schedule = sorted(task.forecast_plan, key=lambda item: item.forecast_date)
    for position, plan in enumerate(schedule, start=1):
        day_started = time.monotonic()
        group = rows_by_source.get(plan.source_date, [])
        if not group:
            day_errors.append(
                f"{plan.forecast_date.isoformat()}: нет строк витрины "
                f"(source={plan.source_date.isoformat()})"
            )
            continue

        df = pd.DataFrame([dict(r.data) for r in group])
        if item_col not in df.columns:
            df[item_col] = [str(r.item_id) for r in group]

        if plan.is_analog:
            # Для дат-аналогов подменяем календарные/ценовые признаки под целевую дату —
            # те из них, что реально присутствуют в строках витрины (LightGBM сам достроит
            # недостающие фичи внутри predict_units).
            for weekend_col in ("is_weekend",):
                if weekend_col in df.columns:
                    df[weekend_col] = plan.is_weekend
            if "wday" in df.columns:
                df["wday"] = plan.wday
            analogs_used[plan.forecast_date.isoformat()] = plan.source_date.isoformat()
            if price_by_item:
                for price_col in ("sell_price", "unit_price_lag_1"):
                    if price_col in df.columns:
                        mapped = df[item_col].astype(str).map(price_by_item)
                        df.loc[mapped.notna(), price_col] = mapped[mapped.notna()].astype(float)

        # LightGBM: две модели (продажи + промо), expm1 + clip, итог = сумма.
        preds = np.asarray(predict_units(df), dtype=float)
        item_ids = df[item_col].astype(str).to_numpy()
        matched = 0
        matched_items = pd.Series(preds).groupby(item_ids).sum()
        for item_id, pred in matched_items.items():
            if not full_catalog and str(item_id) not in item_to_product:
                continue
            value = _clean_float(pred)
            if value is None:
                continue
            if full_catalog:
                product_id = _product_id_from_item(item_id)
                if product_id is None:
                    unmappable_items.add(str(item_id))
                    continue
            else:
                product_id = item_to_product[str(item_id)]
            totals[product_id] += max(0.0, value)
            matched += 1

        if matched == 0:
            day_errors.append(
                f"{plan.forecast_date.isoformat()}: ни один item_id задачи не найден в витрине"
            )
            continue

        days_with_data += 1
        day_elapsed = time.monotonic() - day_started
        logger.info(
            "  [%d/%d] %s готов за %.1f сек%s: строк=%d, товаров=%d, сумма прогноза=%.0f шт",
            position,
            len(schedule),
            plan.forecast_date.isoformat(),
            day_elapsed,
            f" (аналог {plan.source_date.isoformat()})" if plan.is_analog else "",
            len(df),
            matched,
            float(np.clip(preds, 0.0, None).sum()),
        )
        summaries.append(
            {
                "date": plan.forecast_date.isoformat(),
                "source_date": plan.source_date.isoformat(),
                "rows_predicted": int(len(df)),
                "pred_sum": _clean_float(float(np.clip(preds, 0.0, None).sum())),
                "seconds": round(day_elapsed, 1),
            }
        )

    total_elapsed = time.monotonic() - started
    logger.info(
        "Прогноз из БД посчитан за %.1f сек: дней с данными=%d, товаров=%d",
        total_elapsed,
        days_with_data,
        len(totals),
    )

    if days_with_data == 0:
        raise ModelUnavailable(
            f"витрина из БД не дала ни одного дня прогноза для store_id={store_id} "
            f"на {dates[0].isoformat() if dates else '—'}…{dates[-1].isoformat() if dates else '—'}: "
            + ("; ".join(day_errors[:3]) if day_errors else "нет строк")
        )

    scale = task.forecast_horizon_days / days_with_data
    demand = {pid: total * scale for pid, total in totals.items()}

    diagnostics = {
        "source": "lightgbm",
        "data_source": "backend_db",
        "mode": "full_catalog" if full_catalog else "by_products",
        "unmappable_items": sorted(unmappable_items)[:10],
        "unmappable_items_count": len(unmappable_items),
        "store_id": store_id,
        "dates_requested": [d.isoformat() for d in dates],
        "days_with_data": days_with_data,
        "horizon_days": task.forecast_horizon_days,
        "scale_to_horizon": round(scale, 4),
        "dates_source": "backend feature_mart (БД)",
        "seasonal_analogs": analogs_used,
        "days_from_analog": len(analogs_used),
        "dates_strict": task.forecast_dates_strict,
        "feature_rows_received": len(task.feature_rows),
        "seconds_total": round(total_elapsed, 1),
        "per_day": summaries,
        "day_errors": day_errors[:10],
    }
    return demand, diagnostics


def _recommendation_from_demand(
    product_id: int,
    balance: int | None,
    demand: float,
    days_with_data: int,
    horizon_days: int,
    for_date: str | None = None,
    analog: str | None = None,
) -> dict[str, Any]:
    safety = settings.MODEL_SAFETY_FACTOR
    target_stock = demand * safety
    known_balance = balance or 0
    recommended = max(0, math.ceil(target_stock - known_balance))
    per_day = demand / horizon_days if horizon_days else demand
    tail = (
        f"остаток {balance} → закупить {recommended}"
        if balance is not None
        else f"остаток неизвестен (товар не пришёл в products) → закупить {recommended}"
    )
    head = (
        f"CatBoost: расход за {for_date} — {demand:.1f} шт"
        if for_date
        else (
            f"CatBoost: прогноз спроса {demand:.1f} шт на {horizon_days}д "
            f"(~{per_day:.1f} шт/день, посчитано по {days_with_data} дн. витрины)"
        )
    )
    season = f" (сезонный аналог {analog})" if analog else ""
    return {
        "product_id": product_id,
        "recommended_purchase": recommended,
        "predicted_demand": round(demand, 1),
        "current_balance": balance,
        "reason": f"{head}{season}; страховой запас ×{safety:g}; {tail}",
    }


def run_forecast(task: AnalyzeTask) -> tuple[list[dict], dict]:
    diagnostics: dict[str, Any] = {
        "source": "none",
        "enabled": settings.MODEL_ENABLED,
        "error": None,
    }
    demand: dict[int, float] = {}
    days_with_data = 0

    full_catalog = not task.products

    if settings.MODEL_ENABLED:
        try:
            # Основной путь: витрину прислал backend в задаче (feature_rows + forecast_plan).
            # CSV-чтение с диска — только legacy и только если явно включено
            # MODEL_ALLOW_CSV_FALLBACK, иначе локальный файл витрины не нужен и его можно удалить.
            if task.forecast_plan:
                demand, model_diag = _predict_demand_from_task(task)
            elif settings.MODEL_ALLOW_CSV_FALLBACK:
                logger.warning(
                    "Задача analysis_id=%s пришла без feature_rows — читаю локальный CSV "
                    "(MODEL_ALLOW_CSV_FALLBACK=true)",
                    task.analysis_id,
                )
                demand, model_diag = _predict_demand(task)
            else:
                raise ModelUnavailable(
                    "backend не прислал строки витрины (feature_rows/forecast_plan пусты): "
                    "витрина для этого магазина не загружена в БД либо не совпал store_id "
                    "(проверьте ML_FEATURE_STORE_ID / ML_STORE_ID_MAP на backend'е). "
                    "Чтение локального CSV отключено (MODEL_ALLOW_CSV_FALLBACK=false)."
                )
            days_with_data = model_diag["days_with_data"]
            diagnostics.update(model_diag)
        except ModelUnavailable as exc:
            diagnostics["error"] = str(exc)
            logger.error("Модель недоступна (analysis_id=%s): %s", task.analysis_id, exc)
        except Exception as exc:
            diagnostics["error"] = f"{type(exc).__name__}: {exc}"
            logger.exception("Ошибка модели (analysis_id=%s)", task.analysis_id)
    else:
        diagnostics["error"] = "MODEL_ENABLED=false"

    dates_done = diagnostics.get("dates_requested") or []
    single_date = dates_done[0] if task.forecast_dates_strict and len(dates_done) == 1 else None

    single_analog = (
        diagnostics.get("seasonal_analogs", {}).get(single_date) if single_date else None
    )

    if full_catalog:
        if not demand:
            raise ModelUnavailable(
                "products пуст (режим полного каталога), но модель не дала прогноз — "
                "перечислить товары неоткуда: " + str(diagnostics.get("error"))
            )
        recommendations = [
            _recommendation_from_demand(
                product_id,
                None,
                value,
                days_with_data,
                task.forecast_horizon_days,
                for_date=single_date,
                analog=single_analog,
            )
            for product_id, value in sorted(demand.items())
        ]
        diagnostics.update(
            {
                "products_total": len(recommendations),
                "products_from_model": len(demand),
                "products_from_heuristic": 0,
            }
        )
        logger.info(
            "Полный каталог: посчитано %d товаров магазина %s",
            len(recommendations),
            diagnostics.get("store_id"),
        )
        return recommendations, diagnostics

    if task.forecast_dates_strict and not demand:
        raise ModelUnavailable(
            "запрошен расход за конкретный день, но модель не дала прогноз: "
            + str(diagnostics.get("error"))
            + ". Эвристику на такой запрос не применяю — она считает по всему горизонту "
            "и не отвечает за указанную дату"
        )

    missing = [p for p in task.products if p.product_id not in demand]
    fallback: dict[int, dict] = {}
    if missing and settings.MODEL_FALLBACK_TO_HEURISTIC and not task.forecast_dates_strict:
        fallback = {
            r["product_id"]: r
            for r in heuristic_predict(task.dataset, missing, task.forecast_horizon_days)
        }

    recommendations: list[dict] = []
    for product in task.products:
        if product.product_id in demand:
            recommendations.append(
                _recommendation_from_demand(
                    product.product_id,
                    product.balance,
                    demand[product.product_id],
                    days_with_data,
                    task.forecast_horizon_days,
                    for_date=single_date,
                    analog=single_analog,
                )
            )
        elif product.product_id in fallback:
            rec = dict(fallback[product.product_id])
            rec["reason"] = (
                f"[эвристика, модель без данных по товару] {rec.get('reason', '')}".strip()
            )
            recommendations.append(rec)
        else:
            recommendations.append(
                {
                    "product_id": product.product_id,
                    "recommended_purchase": 0,
                    "predicted_demand": None,
                    "current_balance": product.balance,
                    "reason": "нет данных: модель не дала прогноз, эвристика-фолбэк отключена",
                }
            )

    diagnostics["products_total"] = len(task.products)
    diagnostics["products_from_model"] = len(demand)
    diagnostics["products_from_heuristic"] = len(fallback)
    if demand and fallback:
        diagnostics["source"] = "catboost+heuristic"
    elif fallback:
        diagnostics["source"] = "heuristic-fallback"

    return recommendations, diagnostics
