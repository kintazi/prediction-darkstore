"""Матрица товаров: перевод пикселей центра QR в целочисленные координаты ячейки.

Товары лежат ровной матрицей (столбцы × ряды). Камера видит их под каким-то углом,
поэтому связь «пиксель → номер ячейки» задаётся гомографией по 4+ опорным точкам
(калибровка). На выходе — обычные целые `col`/`row`, которые понимает робот-манипулятор
(в нём зашиты физические положения ячеек).

Калибровка: список пар `pixel ↔ cell`, минимум 4 точки (например, четыре угловых ячейки):
    {"points": [
        {"pixel": {"x": 120, "y": 90},  "cell": {"col": 0, "row": 0}},
        {"pixel": {"x": 1140,"y": 95},  "cell": {"col": 5, "row": 0}},
        {"pixel": {"x": 1150,"y": 650}, "cell": {"col": 5, "row": 3}},
        {"pixel": {"x": 110, "y": 640}, "cell": {"col": 0, "row": 3}}
    ]}
"""
import json
import os
from typing import Optional

import cv2
import numpy as np

from config import settings

CALIB_PATH = settings.CALIB_PATH

_homography: Optional[np.ndarray] = None
_meta: dict = {"ok": False, "points": []}


def load_calibration(path: str = CALIB_PATH) -> dict:
    """Загружает калибровку матрицы из файла (если он есть)."""
    global _homography, _meta
    if not os.path.isfile(path):
        _homography = None
        _meta = {"ok": False, "points": [], "path": path}
        return _meta
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return set_calibration_points(data.get("points", []), path=path, persist=False)


def set_calibration_points(points: list, path: str = CALIB_PATH, persist: bool = True) -> dict:
    """Считает гомографию пиксель→ячейка по опорным точкам и (опц.) сохраняет их."""
    global _homography, _meta
    if len(points) < 4:
        raise ValueError("нужно минимум 4 пары точек pixel↔cell")

    src = np.float32([[p["pixel"]["x"], p["pixel"]["y"]] for p in points])
    dst = np.float32([[p["cell"]["col"], p["cell"]["row"]] for p in points])
    H, mask = cv2.findHomography(src, dst, method=0)
    if H is None:
        raise ValueError("не удалось вычислить гомографию")

    _homography = H
    _meta = {
        "ok": True,
        "points": points,
        "path": path,
        "inliers": int(mask.sum()) if mask is not None else len(points),
    }
    if persist:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"points": points}, f, indent=2, ensure_ascii=False)
    return _meta


def calibration_status() -> dict:
    return dict(_meta)


def _clamp(value: int, hi: int) -> int:
    if hi <= 0:
        return max(0, value)
    return max(0, min(value, hi - 1))


def pixel_to_cell(x: float, y: float) -> Optional[dict]:
    """Пиксельные координаты центра QR → {'col': int, 'row': int} (целые номера ячейки).

    Возвращает None, если калибровка не загружена.
    """
    if _homography is None:
        return None
    pt = np.array([[[x, y]]], dtype=np.float32)
    out = cv2.perspectiveTransform(pt, _homography)[0, 0]
    col = _clamp(int(round(float(out[0]))), settings.GRID_COLS)
    row = _clamp(int(round(float(out[1]))), settings.GRID_ROWS)
    return {"col": col, "row": row}


def attach_cell(info: dict) -> dict:
    """Добавляет к детекции поле `cell` (номер ячейки матрицы) по центру QR."""
    c = info["center"]
    info["cell"] = pixel_to_cell(c["x"], c["y"])
    info["calibration_ok"] = info["cell"] is not None
    return info
