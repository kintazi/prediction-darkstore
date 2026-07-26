import datetime
import json
import tempfile
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_PROJECT_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    BACKEND_URL: str

    WORKER_TOKEN: str

    POLL_INTERVAL: float = 1.0
    HTTP_TIMEOUT: float = 30.0

    BACKEND_VERIFY_TLS: bool = False

    LOG_LEVEL: str = "INFO"

    MODEL_ENABLED: bool = True

    MODEL_DIR: str = ""

    MODEL_DATA_PATH: str = ""
    MODEL_PATH: str = ""
    MODEL_FEATURES_PATH: str = ""

    # LightGBM: две модели (базовые продажи + промо) + features.json (feature_cols/cat_features).
    MODEL_LGBM_SALES_PATH: str = ""
    MODEL_LGBM_PROMO_PATH: str = ""

    MODEL_PER_STORE_DIR: str = ""

    MODEL_TARGET_COL: str = "sales"
    MODEL_ITEM_COL: str = "item_id"
    MODEL_STORE_COL: str = "store_id"

    MODEL_CHUNKSIZE: int = 500_000

    MODEL_OUTPUT_DIR: str = ""

    MODEL_ANCHOR_DATE: str = ""

    MODEL_MAX_HORIZON_DAYS: int = 14

    MODEL_STORE_ID: str = ""
    MODEL_STORE_ID_MAP: str = ""
    MODEL_ITEM_ID_MAP: str = ""

    MODEL_SAFETY_FACTOR: float = 1.0

    MODEL_FALLBACK_TO_HEURISTIC: bool = True

    # Читать локальную витрину-CSV, если backend прислал задачу без feature_rows.
    # По умолчанию выключено: витрина живёт в БД backend'а, локальный CSV не нужен и его
    # можно удалить. Включайте только для работы по старому пути (файл на диске воркера).
    MODEL_ALLOW_CSV_FALLBACK: bool = False

    MODEL_FUTURE_MODE: bool = True

    MODEL_PREFLIGHT_DATES: bool = True

    MODEL_CACHE_DIR: str = ""

    @field_validator("BACKEND_URL")
    @classmethod
    def _strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @field_validator("MODEL_STORE_ID_MAP", "MODEL_ITEM_ID_MAP")
    @classmethod
    def _valid_json_map(cls, v: str) -> str:
        if not v.strip():
            return v
        try:
            parsed = json.loads(v)
        except json.JSONDecodeError as exc:
            raise ValueError(f'ожидался JSON-объект вида {{"10": "1"}}: {exc}') from exc
        if not isinstance(parsed, dict):
            raise ValueError('ожидался JSON-объект вида {"10": "1"}')
        return v

    @field_validator("MODEL_ANCHOR_DATE")
    @classmethod
    def _valid_anchor_date(cls, v: str) -> str:
        if not v.strip():
            return v
        datetime.date.fromisoformat(v.strip())
        return v.strip()

    @property
    def token_hint(self) -> str:
        if not self.WORKER_TOKEN:
            return "<empty>"
        return f"***{self.WORKER_TOKEN[-4:]}" if len(self.WORKER_TOKEN) >= 4 else "***"

    @property
    def model_root(self) -> Path:
        return Path(self.MODEL_DIR) if self.MODEL_DIR else _PROJECT_ROOT / "model_data"

    @property
    def data_csv_path(self) -> Path:
        if self.MODEL_DATA_PATH:
            return Path(self.MODEL_DATA_PATH)
        return self.model_root / "merge_table_features.csv"

    @property
    def catboost_path(self) -> Path:
        if self.MODEL_PATH:
            return Path(self.MODEL_PATH)
        return self.model_root / "artifacts_catboost" / "catboost_model_gpu.cbm"

    @property
    def lgbm_dir(self) -> Path:
        return self.model_root / "artifacts_lgbm"

    @property
    def lgbm_sales_path(self) -> Path:
        if self.MODEL_LGBM_SALES_PATH:
            return Path(self.MODEL_LGBM_SALES_PATH)
        return self.lgbm_dir / "lightgbm_pr_sales_in_units.txt"

    @property
    def lgbm_promo_path(self) -> Path:
        if self.MODEL_LGBM_PROMO_PATH:
            return Path(self.MODEL_LGBM_PROMO_PATH)
        return self.lgbm_dir / "lightgbm_pr_promo_sales_in_units.txt"

    @property
    def features_json_path(self) -> Path:
        if self.MODEL_FEATURES_PATH:
            return Path(self.MODEL_FEATURES_PATH)
        return self.lgbm_dir / "features.json"

    @property
    def cache_dir(self) -> Path:
        if self.MODEL_CACHE_DIR:
            return Path(self.MODEL_CACHE_DIR)
        return Path(tempfile.gettempdir()) / "ml-worker-cache"

    @property
    def per_store_dir(self) -> Path:
        if self.MODEL_PER_STORE_DIR:
            return Path(self.MODEL_PER_STORE_DIR)
        return self.model_root / "by_store"

    @property
    def anchor_date(self) -> datetime.date:
        if self.MODEL_ANCHOR_DATE:
            return datetime.date.fromisoformat(self.MODEL_ANCHOR_DATE)
        return datetime.date.today()

    @property
    def store_id_map(self) -> dict[str, str]:
        if not self.MODEL_STORE_ID_MAP.strip():
            return {}
        return {str(k): str(v) for k, v in json.loads(self.MODEL_STORE_ID_MAP).items()}

    @property
    def item_id_map(self) -> dict[str, str]:
        if not self.MODEL_ITEM_ID_MAP.strip():
            return {}
        return {str(k): str(v) for k, v in json.loads(self.MODEL_ITEM_ID_MAP).items()}

    @property
    def item_id_map_reverse(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for product_id, item_id in self.item_id_map.items():
            try:
                out[item_id] = int(product_id)
            except ValueError:
                continue
        return out


settings = Settings()
