"""Приложение даркстора: опрос заказов + сборка через камеру и робота.

Цикл:
  1. спрашиваем у backend следующий заказ (`orders/next`);
  2. новых нет — ждём POLL_INTERVAL и повторяем;
  3. есть заказ — сохраняем его в `current_order` и идём по позициям:
     для каждого товара камера ищет его QR среди матрицы, получает целые координаты
     ячейки и отправляет их роботу по serial;
  4. заказ собран — закрываем его на backend (`orders/{id}/complete`) и берём следующий.

Робот сам знает физические положения ячеек — мы шлём только `col,row`.
"""
import logging
import signal
import sys
import time

from backend_client import BackendClient
from config import settings
from grid import calibration_status, load_calibration
import robot
import scanner

logger = logging.getLogger("app")

_running = True

# Текущий заказ в обработке (то самое «сохранять у себя в переменной»).
current_order: dict | None = None


def _stop(*_a):
    global _running
    logger.info("Останавливаюсь…")
    _running = False


def process_order(order: dict) -> None:
    """Обрабатывает один заказ: по каждой позиции находит QR и шлёт ячейку роботу."""
    items = order.get("items") or []
    logger.info("Заказ #%s: позиций=%d note=%s", order.get("id"), len(items), order.get("note"))

    for item in items:
        product_id = item.get("product_id")
        count = int(item.get("count") or 0)
        name = item.get("product_name") or ""
        if not product_id:
            logger.warning("  позиция без product_id пропущена: %s", item)
            continue

        # По одной единице за раз: находим товар в матрице и отправляем роботу его ячейку.
        for unit in range(1, max(count, 1) + 1):
            logger.info("  ищу %s (%s) шт %d/%d", product_id, name, unit, max(count, 1))
            cell = scanner.find_product(product_id)
            if cell is None:
                logger.error(
                    "  QR товара %s не найден за %.0f c (или нет калибровки матрицы) — пропускаю",
                    product_id, settings.SCAN_TIMEOUT,
                )
                break
            logger.info("  найден %s → ячейка col=%s row=%s", product_id, cell["col"], cell["row"])
            robot.send_cell(cell["col"], cell["row"])


def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for s in (signal.SIGINT, getattr(signal, "SIGTERM", signal.SIGINT)):
        try:
            signal.signal(s, _stop)
        except Exception:
            pass

    if not settings.DARKSTORE_ID:
        logger.error("Не задан DARKSTORE_ID — укажи его в .env")
        sys.exit(1)

    calib = load_calibration()
    if not calib.get("ok"):
        logger.warning(
            "Калибровка матрицы не загружена (%s) — координаты ячеек будут None. "
            "Задай точки в calibration.json (см. grid.py).",
            calib.get("path"),
        )
    else:
        logger.info("Калибровка матрицы загружена: точек=%d", len(calib.get("points", [])))

    backend = BackendClient()
    backend.login()
    logger.info(
        "Старт: backend=%s даркстор=%s интервал=%.1fс камера=%s serial=%s",
        settings.BACKEND_URL, settings.DARKSTORE_ID, settings.POLL_INTERVAL,
        settings.CAM_INDEX, settings.SERIAL_PORT or "сухой режим",
    )

    global current_order
    try:
        while _running:
            try:
                order = backend.next_order()
            except Exception as exc:
                logger.warning("Ошибка опроса заказов: %s", exc)
                time.sleep(settings.POLL_INTERVAL)
                continue

            if not order:
                time.sleep(settings.POLL_INTERVAL)
                continue

            current_order = order
            try:
                process_order(order)
                backend.complete_order(order["id"])
                logger.info("Заказ #%s собран и закрыт", order["id"])
            except Exception as exc:
                logger.exception("Ошибка обработки заказа #%s: %s", order.get("id"), exc)
            finally:
                current_order = None
    finally:
        scanner.release_camera()
        robot.close()
        backend.close()
        logger.info("Приложение остановлено")


if __name__ == "__main__":
    run()
