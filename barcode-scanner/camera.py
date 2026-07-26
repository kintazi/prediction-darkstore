"""Работа с камерой и распознавание QR-кодов (zxing-cpp).

Раньше модуль читал штрих-коды — теперь читает **QR-коды** (в них зашит `product_id`
товара). API функций сохранён, `decode()` фильтрует формат QRCode.
"""
import platform

import cv2
import numpy as np
import zxingcpp

# Читаем только QR-коды. Если версия zxingcpp не поддерживает фильтр форматов —
# откатываемся на распознавание всех форматов (ниже в decode обрабатываем оба случая).
try:
    _QR_FORMAT = zxingcpp.BarcodeFormat.QRCode
except AttributeError:  # pragma: no cover
    _QR_FORMAT = None


def open_camera(index: int = 0):
    """Открывает камеру по индексу, подбирая бэкенд под ОС. Возвращает VideoCapture или None."""
    if platform.system() == "Windows":
        backends = [cv2.CAP_DSHOW, cv2.CAP_ANY]
    else:
        backends = [cv2.CAP_V4L2, cv2.CAP_ANY]

    for backend in backends:
        cap = cv2.VideoCapture(index, backend)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
            cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
            return cap
        cap.release()
    return None


def decode(frame):
    """Ищет QR-коды в кадре, пробуя несколько предобработок для надёжности."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    imgs = [
        frame,
        gray,
        cv2.createCLAHE(2.0, (8, 8)).apply(gray),
        cv2.resize(gray, None, fx=1.8, fy=1.8, interpolation=cv2.INTER_CUBIC),
    ]
    for img in imgs:
        if _QR_FORMAT is not None:
            found = zxingcpp.read_barcodes(img, formats=_QR_FORMAT)
        else:  # pragma: no cover — старый zxingcpp: читаем всё, QR отфильтруем ниже
            found = [
                r for r in zxingcpp.read_barcodes(img)
                if "qr" in str(getattr(r, "format", "")).lower()
            ]
        if found:
            return found
    return []


def qr_info(result) -> dict:
    """Извлекает из результата zxingcpp текст QR и его геометрию (bbox, центр, полигон)."""
    pos = result.position
    pts = [
        [int(pos.top_left.x), int(pos.top_left.y)],
        [int(pos.top_right.x), int(pos.top_right.y)],
        [int(pos.bottom_right.x), int(pos.bottom_right.y)],
        [int(pos.bottom_left.x), int(pos.bottom_left.y)],
    ]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
    return {
        "code": result.text,
        "bbox": {"x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1},
        "center": {"x": (x1 + x2) // 2, "y": (y1 + y2) // 2},
        "polygon": pts,
    }


# Обратная совместимость со старым именем.
barcode_info = qr_info


def draw_qr(frame, info: dict) -> None:
    """Рисует контур QR и подпись `код @ ячейка` поверх кадра (для предпросмотра)."""
    pts = np.array(info["polygon"], np.int32)
    cv2.polylines(frame, [pts], True, (0, 255, 0), 2)
    c = info["center"]
    cv2.circle(frame, (c["x"], c["y"]), 4, (0, 255, 0), -1)
    cell = info.get("cell")
    tail = f" -> [{cell['col']},{cell['row']}]" if cell else ""
    label = f"{info['code']} @ {c['x']},{c['y']}{tail}"
    cv2.putText(frame, label, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)


draw_barcode = draw_qr
