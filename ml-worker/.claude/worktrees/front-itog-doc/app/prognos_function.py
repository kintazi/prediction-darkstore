import json
import gc
import pandas as pd
import numpy as np
from catboost import CatBoostRegressor


def run_prediction_fast(
    store_value,
    year,
    month,
    day,
    item_value=None,
    data_path="merge_table_features.csv",
    model_path="artifacts_catboost/catboost_model_gpu.cbm",
    features_path="artifacts_catboost/features.json",
    target_col="sales",
    item_col="item_id",
    store_col="store_id",
    chunksize=500000,
    output_csv="prediction_by_date.csv",
):
    with open(features_path, "r", encoding="utf-8") as f:
        features_info = json.load(f)

    feature_columns = features_info["feature_columns"]
    usecols = list(set(feature_columns + [target_col, "year", "month", "day", item_col, store_col]))

    year = int(year)
    month = int(month)
    day = int(day)
    store_value = str(store_value)
    if item_value is not None:
        item_value = str(item_value)

    parts = []
    for chunk in pd.read_csv(
        data_path,
        usecols=lambda c: c in usecols,
        chunksize=chunksize,
    ):
        for c in ["year", "month", "day", target_col]:
            if c in chunk.columns:
                chunk[c] = pd.to_numeric(chunk[c], errors="coerce")

        chunk = chunk.dropna(subset=["year", "month", "day"])

        if store_col in chunk.columns:
            chunk = chunk[chunk[store_col].astype(str) == store_value]
            if chunk.empty:
                continue

        mask = (
            (chunk["year"].astype("Int64") == year)
            & (chunk["month"].astype("Int64") == month)
            & (chunk["day"].astype("Int64") == day)
        )
        chunk = chunk.loc[mask]
        if chunk.empty:
            continue

        if item_value is not None and item_col in chunk.columns:
            chunk = chunk[chunk[item_col].astype(str) == item_value]
            if chunk.empty:
                continue

        parts.append(chunk.copy())

    if not parts:
        raise ValueError(
            f"Нет строк для store_id={store_value}, date={year}-{month:02d}-{day:02d}, item_id={item_value}"
        )

    day_df = pd.concat(parts, ignore_index=True)
    day_df["date"] = pd.to_datetime(day_df[["year", "month", "day"]], errors="coerce")

    missing_cols = [col for col in feature_columns if col not in day_df.columns]
    if missing_cols:
        raise ValueError(f"Не хватает колонок для модели: {missing_cols}")

    day_df = day_df.replace([np.inf, -np.inf], np.nan)
    day_df = day_df.dropna(subset=feature_columns).reset_index(drop=True)

    if day_df.empty:
        raise ValueError("После очистки NaN не осталось строк для прогноза")

    model = CatBoostRegressor()
    model.load_model(model_path)

    X = day_df[feature_columns]
    preds_log = model.predict(X)
    preds_real = np.expm1(preds_log)

    result = pd.DataFrame(
        {
            "date": day_df["date"].dt.date.astype(str),
            "store_id": day_df[store_col].astype(str),
            "item_id": day_df[item_col].astype(str) if item_col in day_df.columns else None,
            "actual_sales": day_df[target_col].astype(float),
            "prediction_sales": preds_real.astype(float),
        }
    )

    result["abs_error"] = (result["actual_sales"] - result["prediction_sales"]).abs()
    result["sq_error"] = (result["actual_sales"] - result["prediction_sales"]) ** 2
    result["error_pct"] = np.where(
        result["actual_sales"] != 0,
        result["abs_error"] / result["actual_sales"] * 100,
        np.nan,
    )
    result["mae_row"] = result["abs_error"]

    ordered_cols = [
        "date",
        "store_id",
        "item_id",
        "actual_sales",
        "prediction_sales",
        "abs_error",
        "sq_error",
        "error_pct",
        "mae_row",
    ]
    ordered_cols = [c for c in ordered_cols if c in result.columns]
    result = result[ordered_cols]
    result.to_csv(output_csv, index=False, encoding="utf-8")

    mae = float(result["abs_error"].mean())
    rmse = float(np.sqrt(result["sq_error"].mean()))
    error_pct_mean = (
        float(result["error_pct"].dropna().mean()) if result["error_pct"].notna().any() else None
    )

    summary = {
        "date": f"{year}-{month:02d}-{day:02d}",
        "store_id": store_value,
        "item_id": item_value,
        "rows_predicted": int(len(result)),
        "actual_sum": float(result["actual_sales"].sum()),
        "pred_sum": float(result["prediction_sales"].sum()),
        "MAE": mae,
        "RMSE": rmse,
        "error_pct_mean": error_pct_mean,
        "output_csv": output_csv,
    }

    print("Summary:", summary)

    del day_df, X, parts
    gc.collect()
    return result, summary


if __name__ == "__main__":
    run_prediction_fast(
        store_value="1",
        year=2013,
        month=3,
        day=12,
        item_value=101,
        data_path="merge_table_features.csv",
        model_path="artifacts_catboost/catboost_model_gpu.cbm",
        features_path="artifacts_catboost/features.json",
        target_col="sales",
        item_col="item_id",
        store_col="store_id",
        chunksize=500000,
        output_csv="prediction_by_date.csv",
    )
