"""Связь с роботом-манипулятором по serial.

Роботу отдаются целочисленные координаты ячейки матрицы (`col`, `row`) — физические
положения ячеек зашиты в самом роботе. Протокол по умолчанию простой и текстовый:
одна строка `col,row\n` на команду; при желании легко заменить на свой.

Если SERIAL_PORT не задан или pyserial не установлен — работаем в «сухом» режиме
(только логируем), чтобы приложение можно было гонять без железа.
"""
import logging

from config import settings

logger = logging.getLogger("robot")

try:
    import serial  # pyserial
except Exception:  # pragma: no cover
    serial = None

_link = None


def _open():
    global _link
    if _link is not None:
        return _link
    if not settings.SERIAL_PORT:
        logger.warning("SERIAL_PORT не задан — сухой режим: команды роботу только в лог")
        return None
    if serial is None:
        logger.warning("pyserial не установлен — сухой режим (pip install pyserial)")
        return None
    _link = serial.Serial(
        settings.SERIAL_PORT,
        baudrate=settings.SERIAL_BAUD,
        timeout=settings.SERIAL_TIMEOUT,
    )
    logger.info("Serial открыт: %s @ %d", settings.SERIAL_PORT, settings.SERIAL_BAUD)
    return _link


def send_cell(col: int, row: int) -> bool:
    """Отправляет роботу координаты ячейки. True — ушло в порт, False — сухой режим."""
    line = f"{int(col)},{int(row)}\n"
    link = _open()
    if link is None:
        logger.info("[сухой режим] роботу: %s", line.strip())
        return False
    link.write(line.encode("ascii"))
    link.flush()
    logger.info("Роботу отправлено: %s", line.strip())
    return True


def close() -> None:
    global _link
    if _link is not None:
        try:
            _link.close()
        finally:
            _link = None
