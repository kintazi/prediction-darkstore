import math
from collections import defaultdict


def predict(dataset, products, horizon_days):
    sums: dict[int, float] = defaultdict(float)
    days: dict[int, set] = defaultdict(set)
    for row in dataset:
        sums[row.product_id] += row.sell_count
        days[row.product_id].add(row.date)

    recs = []
    for p in products:
        n_days = max(len(days.get(p.product_id, ())), 1)
        daily = sums.get(p.product_id, 0.0) / n_days

        predicted = daily * horizon_days
        recommended = max(0, math.ceil(predicted - p.balance))

        recs.append(
            {
                "product_id": p.product_id,
                "recommended_purchase": recommended,
                "predicted_demand": round(predicted, 1),
                "current_balance": p.balance,
                "reason": (
                    f"среднедневные продажи {daily:.1f}×{horizon_days}д; "
                    f"прогноз спроса {predicted:.0f} шт при остатке {p.balance}"
                ),
            }
        )
    return recs
