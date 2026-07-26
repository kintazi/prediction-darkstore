"""Настройки приложения даркстора (сканер + робот).

Читаются из окружения и (если есть) из файла `.env` рядом. Внешний backend — это наш
X5-backend, у сканера собственного сервера больше нет.
"""
import os
from pathlib import Path

_ENV_PATH = Path(__file__).resolve().parent / ".env"


def _load_env_file(path: Path) -> None:
    """Минимальный загрузчик .env (KEY=VALUE), без зависимостей."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_env_file(_ENV_PATH)


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _get_int(name: str, default: int) -> int:
    try:
        return int(_get(name, str(default)))
    except ValueError:
        return default


def _get_float(name: str, default: float) -> float:
    try:
        return float(_get(name, str(default)))
    except ValueError:
        return default


def _get_bool(name: str, default: bool = False) -> bool:
    return _get(name, "1" if default else "0").lower() in ("1", "true", "yes", "on")


class Settings:
    # --- наш backend / авторизация ---
    BACKEND_URL: str = _get("BACKEND_URL", "http://localhost:8000").rstrip("/")
    DARKSTORE_ID: int = _get_int("DARKSTORE_ID", 0)
    USERNAME: str = _get("USERNAME", "")
    PASSWORD: str = _get("PASSWORD", "")
    # Можно вместо логина/пароля задать готовый JWT из cookie access_token:
    ACCESS_TOKEN: str = _get("ACCESS_TOKEN", "")
    VERIFY_TLS: bool = _get_bool("VERIFY_TLS", False)
    POLL_INTERVAL: float = _get_float("POLL_INTERVAL", 2.0)
    HTTP_TIMEOUT: float = _get_float("HTTP_TIMEOUT", 15.0)

    # --- камера ---
    CAM_INDEX: int = _get_int("CAM_INDEX", 0)
    FRAME_WIDTH: int = _get_int("FRAME_WIDTH", 1280)
    FRAME_HEIGHT: int = _get_int("FRAME_HEIGHT", 720)
    HEADLESS: bool = _get_bool("HEADLESS", True)  # True — без окна предпросмотра
    SCAN_TIMEOUT: float = _get_float("SCAN_TIMEOUT", 8.0)  # сек на поиск одного QR

    # --- матрица товаров / калибровка ---
    CALIB_PATH: str = _get("CALIB_PATH", "calibration.json")
    GRID_COLS: int = _get_int("GRID_COLS", 0)  # 0 = не ограничивать/не известно
    GRID_ROWS: int = _get_int("GRID_ROWS", 0)

    # --- робот-манипулятор (serial) ---
    SERIAL_PORT: str = _get("SERIAL_PORT", "")  # пусто = сухой прогон (только лог)
    SERIAL_BAUD: int = _get_int("SERIAL_BAUD", 115200)
    SERIAL_TIMEOUT: float = _get_float("SERIAL_TIMEOUT", 2.0)


settings = Settings()
