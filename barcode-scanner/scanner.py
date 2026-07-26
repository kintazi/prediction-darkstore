"""Высокоуровневое получение данных с камеры.

- `scan_once()` — один снимок: список найденных QR с их ячейками матрицы.
- `find_product(product_id)` — крутит кадры, пока не найдёт QR с нужным `product_id`,
  и возвращает его ячейку `{'col','row'}` (или None по таймауту).
- `preview_loop()` — отдельный режим «получение данных с камеры и вывод» (для отладки).

Камера открывается один раз и переиспользуется (ленивый синглтон).
"""
import time
from typing import Optional

import cv2

from camera import decode, draw_qr, open_camera, qr_info
from config import settings
from grid import attach_cell, load_calibration

_cap = None


def get_camera():
    """Ленивая инициализация камеры (один раз на процесс)."""
    global _cap
    if _cap is None:
        _cap = open_camera(settings.CAM_INDEX)
        if _cap is None:
            raise RuntimeError(
                f"камера CAM_INDEX={settings.CAM_INDEX} не открылась — проверь номер/подключение"
            )
    return _cap


def release_camera() -> None:
    global _cap
    if _cap is not None:
        _cap.release()
        _cap = None


def scan_once() -> list[dict]:
    """Считывает один кадр и возвращает список детекций QR с привязкой к ячейке матрицы."""
    cap = get_camera()
    ok, frame = cap.read()
    if not ok:
        return []
    detections = []
    for r in decode(frame):
        if not r.text:
            continue
        detections.append(attach_cell(qr_info(r)))
    return detections


def find_product(product_id: str, timeout: Optional[float] = None) -> Optional[dict]:
    """Ищет в кадре QR с текстом == product_id и возвращает его ячейку матрицы.

    Крутит кадры до `timeout` секунд (по умолчанию SCAN_TIMEOUT). None — не нашли/нет
    калибровки для перевода в ячейку.
    """
    want = str(product_id)
    deadline = time.monotonic() + (timeout if timeout is not None else settings.SCAN_TIMEOUT)
    while time.monotonic() < deadline:
        for det in scan_once():
            if str(det["code"]) == want:
                return det.get("cell")
        time.sleep(0.02)
    return None


def preview_loop() -> None:
    """Отдельный режим отладки: показывает кадр и печатает найденные QR + их ячейки."""
    load_calibration()
    cap = get_camera()
    if not settings.HEADLESS:
        cv2.namedWindow("scan", cv2.WINDOW_NORMAL)
        cv2.resizeWindow("scan", 640, 360)

    last = None
    print(f"камера {settings.CAM_INDEX}: показываю QR (q — выход)")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            for r in decode(frame):
                if not r.text:
                    continue
                info = attach_cell(qr_info(r))
                draw_qr(frame, info)
                key = (info["code"], info["center"]["x"], info["center"]["y"])
                if key != last:
                    cell = info.get("cell")
                    print(f"{info['code']}  center={info['center']}  cell={cell}")
                    last = key
            if not settings.HEADLESS:
                cv2.imshow("scan", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
            else:
                time.sleep(0.03)
    finally:
        release_camera()
        if not settings.HEADLESS:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    preview_loop()
