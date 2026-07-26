import asyncio
import datetime
import logging
import time

from ml_model import run_forecast
from schemas import AnalyzeResult, AnalyzeTask, Recommendation

logger = logging.getLogger(__name__)


def _now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


async def run_analysis(task: AnalyzeTask) -> AnalyzeResult:
    try:
        started = time.monotonic()
        raw, model_diagnostics = await asyncio.to_thread(run_forecast, task)
        elapsed = time.monotonic() - started
        recommendations = [Recommendation(**r) for r in raw]

        logger.info(
            "Расчёт готов за %.0f сек (%.1f мин): analysis_id=%s город=%s рекомендаций=%d "
            "источник=%s (модель=%d, эвристика=%d)",
            elapsed,
            elapsed / 60,
            task.analysis_id,
            task.darkstore.town,
            len(recommendations),
            model_diagnostics.get("source"),
            model_diagnostics.get("products_from_model", 0),
            model_diagnostics.get("products_from_heuristic", 0),
        )

        return AnalyzeResult(
            status="completed",
            recommendations=recommendations,
            external_factors={"model": model_diagnostics},
            error=None,
            generated_at=_now_utc(),
        )
    except Exception as exc:
        logger.exception("Ошибка расчёта analysis_id=%s", task.analysis_id)
        return AnalyzeResult(
            status="failed",
            recommendations=[],
            external_factors={},
            error=str(exc),
            generated_at=_now_utc(),
        )
