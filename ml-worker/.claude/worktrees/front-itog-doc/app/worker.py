import asyncio
import logging
import signal
import sys

import httpx
from config import settings
from pipeline import run_analysis
from schemas import AnalyzeTask

logger = logging.getLogger("ml-worker")


_HEADERS = {"Authorization": f"Bearer {settings.WORKER_TOKEN}"}
_NEXT_URL = f"{settings.BACKEND_URL}/internal/ml/tasks/next"


def _result_url(analysis_id: int) -> str:
    return f"{settings.BACKEND_URL}/internal/ml/tasks/{analysis_id}/result"


def _log_model_setup() -> None:
    if not settings.MODEL_ENABLED:
        logger.warning("MODEL_ENABLED=false — модель отключена, работает только эвристика")
        return

    csv_path = settings.data_csv_path
    ok = (
        csv_path.is_file()
        and settings.catboost_path.is_file()
        and settings.features_json_path.is_file()
    )
    size = f"{csv_path.stat().st_size / 1024**3:.1f} ГБ" if csv_path.is_file() else "НЕТ ФАЙЛА"

    logger.info("Модель: витрина=%s (%s)", csv_path, size)
    logger.info(
        "Модель: anchor=%s, горизонт считается максимум за %d дн., страховой запас ×%g",
        settings.anchor_date.isoformat(),
        settings.MODEL_MAX_HORIZON_DAYS,
        settings.MODEL_SAFETY_FACTOR,
    )
    if settings.per_store_dir.is_dir() and (settings.per_store_dir / ".manifest.json").is_file():
        n = len(list(settings.per_store_dir.glob("*.csv")))
        logger.info("Модель: нарезка by_store найдена (%d файлов) — расчёт будет быстрым", n)
    elif settings.per_store_dir.is_dir() and any(settings.per_store_dir.glob("*.csv")):
        logger.warning(
            "Модель: в by_store есть файлы, но нет .manifest.json — нарезка считается "
            "НЕЗАВЕРШЁННОЙ и игнорируется. Удалите каталог и пересоздайте (см. README)",
        )
    elif csv_path.is_file() and csv_path.stat().st_size > 2 * 1024**3:
        logger.warning(
            "Модель: нарезки by_store нет, а витрина большая — КАЖДЫЙ день горизонта "
            "читает её целиком. Ожидайте единицы-десятки минут на день расчёта",
        )
    if not ok:
        logger.error(
            "Модель: артефакты неполные (витрина/модель/features.json) — задачи уйдут "
            "в эвристику-фолбэк. Проверьте MODEL_DIR=%s",
            settings.model_root,
        )


async def poll_once(client: httpx.AsyncClient) -> bool:
    r = await client.get(_NEXT_URL, headers=_HEADERS)

    if r.status_code == 204:
        return False
    if r.status_code == 401:
        logger.error("Backend отклонил токен (401) на /tasks/next — проверь WORKER_TOKEN")
        return False
    r.raise_for_status()

    task = AnalyzeTask.model_validate(r.json())
    logger.info(
        "Взял задачу analysis_id=%s город=%s даркстор=%s позиций=%s горизонт=%dд — "
        "начинаю расчёт (может занять минуты, прогресс ниже)",
        task.analysis_id,
        task.darkstore.town,
        task.darkstore.id,
        len(task.products) if task.products else "пусто -> весь каталог",
        task.forecast_horizon_days,
    )

    result = await run_analysis(task)

    resp = await client.post(
        _result_url(task.analysis_id),
        headers=_HEADERS,
        json=result.model_dump(mode="json"),
    )

    if resp.status_code == 200:
        logger.info(
            "Результат принят analysis_id=%s статус=%s рекомендаций=%d",
            task.analysis_id,
            result.status,
            len(result.recommendations),
        )
    elif resp.status_code == 404:
        logger.warning(
            "Результат отклонён (404): задача analysis_id=%s не найдена (могла протухнуть)",
            task.analysis_id,
        )
    elif resp.status_code == 401:
        logger.error("Backend отклонил токен (401) при отправке результата")
    else:
        logger.error(
            "Результат не принят analysis_id=%s: %s %s",
            task.analysis_id,
            resp.status_code,
            resp.text[:300],
        )
    return True


async def run_forever() -> None:
    stop = asyncio.Event()

    def _request_stop() -> None:
        logger.info("Получен сигнал остановки, завершаю цикл…")
        stop.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
        except NotImplementedError:
            pass

    logger.info(
        "Старт поллера: backend=%s интервал=%.1fс токен=%s",
        settings.BACKEND_URL,
        settings.POLL_INTERVAL,
        settings.token_hint,
    )
    _log_model_setup()

    async with httpx.AsyncClient(
        verify=settings.BACKEND_VERIFY_TLS,
        timeout=settings.HTTP_TIMEOUT,
    ) as client:
        while not stop.is_set():
            try:
                had_task = await poll_once(client)
            except Exception as exc:
                logger.warning("Ошибка опроса backend'а: %s", exc)
                had_task = False

            if had_task:
                continue

            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.POLL_INTERVAL)
            except TimeoutError:
                pass

    logger.info("Поллер остановлен.")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass

    logging.basicConfig(
        level=settings.LOG_LEVEL,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(run_forever())
    except KeyboardInterrupt:
        logger.info("Прерывание с клавиатуры, выход.")


if __name__ == "__main__":
    main()
