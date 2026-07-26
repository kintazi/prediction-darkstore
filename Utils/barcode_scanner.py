"""
Сканер штрих-кодов через веб-камеру.

Логика:
  - смотрит в веб-камеру и ищет штрих-код (или QR) в каждом кадре;
  - когда видит код — выводит его один раз;
  - пока код не убрали из кадра, повторно не выводит;
  - если код убрали, а потом снова показали — выведет заново.

Зависимости:
    pip install opencv-python pyzbar

На Windows для pyzbar дополнительно ничего ставить не нужно
(нужные DLL идут вместе с пакетом).
"""

import time

import cv2
from pyzbar import pyzbar

# Сколько кадров подряд без кода нужно, чтобы считать, что код "убрали".
# Защищает от ложных сбросов, когда камера теряет код на 1-2 кадра.
EMPTY_FRAMES_TO_RESET = 5

# Индекс камеры (0 — первая/встроенная веб-камера).
CAMERA_INDEX = 0

# Показывать отладочный оверлей (счётчик кодов, FPS, статус) поверх кадра.
DEBUG_OVERLAY = True


def draw_debug_overlay(frame, codes_in_frame, missing_frames, fps):
    """Рисует полупрозрачную панель с отладочной информацией поверх кадра."""
    w_frame = frame.shape[1]

    # Статус: видим ли сейчас хоть один код.
    if codes_in_frame:
        status_text = f"SEEING {len(codes_in_frame)} code(s)"
        status_color = (0, 255, 0)
    else:
        status_text = "NO CODE"
        status_color = (0, 0, 255)

    # Список отслеживаемых кодов и их счётчики "пропаж".
    lines = [
        f"FPS: {fps:4.1f}",
        f"In frame: {len(codes_in_frame)}   Tracked: {len(missing_frames)}",
    ]
    for data, missed in missing_frames.items():
        short = data if len(data) <= 24 else data[:21] + "..."
        state = "visible" if missed == 0 else f"missing {missed}/{EMPTY_FRAMES_TO_RESET}"
        lines.append(f"  - {short}  [{state}]")

    # Полупрозрачная тёмная подложка под текст.
    panel_h = 30 + 18 * (len(lines) + 1)
    panel_w = min(w_frame, 460)
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (panel_w, panel_h), (0, 0, 0), -1)
    cv2.addWeighted(overlay, 0.55, frame, 0.45, 0, frame)

    # Статус крупно сверху.
    cv2.putText(frame, status_text, (10, 24),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, status_color, 2)

    # Остальные строки помельче.
    y = 46
    for line in lines:
        cv2.putText(frame, line, (10, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        y += 18


def main():
    cap = cv2.VideoCapture(CAMERA_INDEX)
    if not cap.isOpened():
        print("Не удалось открыть веб-камеру. "
              "Проверь, что камера подключена и не занята другой программой.")
        return

    print("Сканер запущен. Поднеси штрих-код к камере.")
    print("Окно с картинкой активно — нажми 'q' в нём, чтобы выйти.\n")

    # Коды, которые сейчас "на экране" и уже выведены.
    # Ключ — значение кода, значение — сколько кадров подряд его НЕ видно.
    # Отдельный счётчик на каждый код, поэтому мигание одного кода
    # не влияет на остальные, и несколько кодов обрабатываются независимо.
    missing_frames = {}

    # Для расчёта FPS (сглаженного).
    prev_time = time.time()
    fps = 0.0

    while True:
        ok, frame = cap.read()
        if not ok:
            print("Не удалось получить кадр с камеры.")
            break

        # Ищем все штрих-коды/QR в кадре (их может быть несколько).
        barcodes = pyzbar.decode(frame)
        codes_in_frame = set()

        for barcode in barcodes:
            data = barcode.data.decode("utf-8", errors="replace")
            btype = barcode.type
            codes_in_frame.add(data)

            # Новый код в кадре или уже выведенный раньше?
            is_new = data not in missing_frames
            if is_new:
                print(f"[{btype}] {data}")
            # Код в кадре — обнуляем его счётчик "пропаж".
            missing_frames[data] = 0

            # Рамка: жёлтая — код только что считан (новый),
            # зелёная — уже был выведен и держится в кадре.
            color = (0, 255, 255) if is_new else (0, 255, 0)
            x, y, w, h = barcode.rect
            cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
            cv2.putText(frame, f"{btype}: {data}", (x, y - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)

        # Коды, которые уже были, но в этом кадре не видны — считаем пропуски.
        # Если код пропал надолго (убрали), забываем его, чтобы при повторном
        # показе он вывелся заново.
        for data in list(missing_frames.keys()):
            if data not in codes_in_frame:
                missing_frames[data] += 1
                if missing_frames[data] >= EMPTY_FRAMES_TO_RESET:
                    del missing_frames[data]

        # --- Отладочный оверлей ---
        if DEBUG_OVERLAY:
            # Сглаженный FPS.
            now = time.time()
            dt = now - prev_time
            prev_time = now
            if dt > 0:
                fps = 0.9 * fps + 0.1 * (1.0 / dt)
            draw_debug_overlay(frame, codes_in_frame, missing_frames, fps)

        cv2.imshow("Barcode scanner (нажми 'q' для выхода)", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
