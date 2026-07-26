from pydantic_settings import BaseSettings

def isProduction():
    if settings.ENVIRONMENT == "production":
        return True
    else:
        return False

class Settings(BaseSettings):
    API_PORT: int = 8000
    ENVIRONMENT: str = "development"
    JWT_SECRET: str
    JWT_ALGORITHM: str = "HS256"
    TOKENS_EXPIRE_MINUTES: dict = {
        "access_token": 60 * 24 * 1,
    }

    FRONTEND_URL: str = "https://x5-darkstore.ru"

    ML_WORKER_TOKEN: str = "change-me-single-shared-worker-token"
    ML_FORECAST_HORIZON_DAYS: int = 7
    ML_TASK_STALE_SECONDS: int = 600
    ML_DATASET_HISTORY_DAYS: int = 90
    ML_STORE_ID_MAP: dict[str, str] = {}
    ML_ITEM_ID_MAP: dict[str, str] = {}
    # Жёстко заданный store_id витрины для ВСЕХ дарксторов. Удобно, когда в БД загружен
    # один магазин витрины (например "0"): поставьте ML_FEATURE_STORE_ID=0 — и любой анализ
    # будет считаться по нему, без пер-дарксторного ML_STORE_ID_MAP. Пусто — берётся
    # ML_STORE_ID_MAP[darkstore_id], иначе сам id даркстора как строка.
    ML_FEATURE_STORE_ID: str = ""
    # Даты прогноза почти всегда лежат в будущем, а витрина признаков — историческая.
    # При True backend подбирает для каждой будущей даты сезонный аналог из витрины и
    # кладёт в задачу его строки. При False будущие даты, которых нет в витрине, просто
    # пропускаются (прогноз только по историческим датам горизонта).
    ML_FEATURE_FUTURE_MODE: bool = True

    MEDIA_ROOT: str = "/app/media"
    MEDIA_URL_PATH: str = "/media"
    MEDIA_MAX_IMAGE_BYTES: int = 5 * 1024 * 1024
    MEDIA_ALLOWED_IMAGE_TYPES: set[str] = {"image/jpeg", "image/png", "image/webp"}

    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_DB: str
    POSTGRES_HOST: str = "db"
    POSTGRES_PORT: int = 5432
    DATABASE_URL: str

    REDIS_URL: str = ""

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"

settings = Settings()
