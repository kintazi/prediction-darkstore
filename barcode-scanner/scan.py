"""Отдельный режим: получение данных с камеры и вывод найденных QR + их ячеек.

Это ручной инструмент отладки/калибровки — показывает, что видит камера, без опроса
заказов. Основное приложение — `app.py`.

    python scan.py            # камера из CAM_INDEX (.env)
    python scan.py 2          # камера с индексом 2
"""
import os
import sys

if len(sys.argv) > 1:
    os.environ["CAM_INDEX"] = sys.argv[1]
# По умолчанию для ручного просмотра показываем окно.
os.environ.setdefault("HEADLESS", "0")

import scanner  # noqa: E402  (после установки env)

scanner.preview_loop()
