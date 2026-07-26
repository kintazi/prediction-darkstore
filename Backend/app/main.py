from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from utils.database import engine, AsyncSessionLocal
from utils.limiter import limiter
from models import Base, AccountRole
from routers import auth, admin, account, internal, products
from crud import account_crud
from config import settings
from contextlib import asynccontextmanager
import uvicorn

api_description = """
## Сервис управления дарксторами X5

Бэкенд для управления аккаунтами сотрудников, дарксторами и привязками сотрудников к ним.

### 🔑 Аутентификация
Все ручки, кроме `POST /auth/login`, требуют валидного JWT в **httpOnly-cookie** `access_token`.

1. Вызовите `POST /auth/login` с логином и паролем.
2. Сервер установит cookie `access_token` — браузер и Swagger UI будут отправлять её автоматически.
3. Для завершения сессии вызовите `POST /auth/logout`.

### 👥 Роли
- **`user`** — сотрудник: видит только свой профиль (`/account/...`) и привязанные к нему дарксторы.
- **`admin`** — администратор: полный доступ к управлению аккаунтами и дарксторами (`/admin/...`).

### 🤖 Прогноз спроса (очередь задач для ML-воркеров)
Сколько товара закупить, считает не backend, а внешние **ML-воркеры** — их может быть
сотни. Backend ничего о воркерах не хранит: он лишь ведёт **очередь задач**, а воркеры
сами её разбирают (pull-модель). Все воркеры используют **один общий токен** `ML_WORKER_TOKEN`.

**Поток анализа:**
1. Сотрудник запускает `POST /account/darkstores/{id}/analysis` — создаётся задача
   со статусом `pending`.
2. Свободный воркер забирает задачу: `GET /internal/ml/tasks/next`
   (`Authorization: Bearer <ML_WORKER_TOKEN>`). Задача атомарно помечается `processing`.
3. Воркер считает прогноз и присылает результат:
   `POST /internal/ml/tasks/{analysis_id}/result`.
4. Готовый результат (сколько чего закупить) сотрудник забирает через
   `GET /account/darkstores/{id}/analysis` (статус `completed`).

### ⚠️ Формат ошибок
Ошибки возвращаются в стандартном виде FastAPI — `{ "detail": "<описание>" }`.

| Код | Значение |
|-----|----------|
| `401` | Не аутентифицирован: нет cookie, токен просрочен или неверный пароль (для воркеров — неверный `ML_WORKER_TOKEN`) |
| `403` | Недостаточно прав (нужна роль `admin`) или аккаунт заблокирован |
| `404` | Ресурс не найден |
| `422` | Ошибка валидации тела запроса |
"""

tags_metadata = [
    {
        "name": "Аутентификация",
        "description": (
            "Вход и выход. После входа сервер ставит httpOnly-cookie `access_token` (JWT), "
            "которая автоматически отправляется во всех последующих запросах."
        ),
    },
    {
        "name": "Профиль",
        "description": "Данные текущего аккаунта и смена собственного пароля. Требуется вход.",
    },
    {
        "name": "Мои дарксторы",
        "description": (
            "Дарксторы, привязанные к текущему сотруднику: список, детали, заказы и "
            "запуск/получение ML-анализа спроса. Сводная аналитика — в разработке."
        ),
    },
    {
        "name": "Товары",
        "description": (
            "Справочник товаров для витрины: список с фильтрами, дерево категорий и карточка "
            "товара с описанием, КБЖУ и фото. Чтение — любому вошедшему сотруднику, изменение "
            "и загрузка фото — только роли `admin`. Поля отдаются в camelCase, как их ждёт фронтенд."
        ),
    },
    {
        "name": "Админ · Аккаунты",
        "description": "Управление учётными записями сотрудников. Доступно только роли `admin`.",
    },
    {
        "name": "Админ · Дарксторы",
        "description": (
            "Управление дарксторами и привязками сотрудников к ним. Доступно только роли `admin`."
        ),
    },
    {
        "name": "Внутреннее · ML-задачи",
        "description": (
            "Служебные ручки для ML-воркеров (pull-модель), а не для браузера. Аутентификация — "
            "по единому общему токену `ML_WORKER_TOKEN` (`Authorization: Bearer …`), не по cookie. "
            "Воркер забирает задачу из очереди и присылает результат."
        ),
    },
]

@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    # async with AsyncSessionLocal() as db:
    #     await account_crud.create_account(db=db, username="admin", password="x5topdarkDada4007", role=AccountRole.admin)
    yield
    await engine.dispose()


app = FastAPI(
    title="X5 DarkStore API",
    version="1.0.0",
    description=api_description,
    openapi_tags=tags_metadata,
    swagger_ui_parameters={"tryItOutEnabled": True},
    lifespan=lifespan,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

origins = [settings.FRONTEND_URL, "http://10.29.91.84:3000", "http://26.80.215.205:3000", "http://10.29.97.84:3000", "http://194.226.49.249:3000", "https://www.x5-darkstore.ru", "https://x5-darkstore.ru"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(account.router)
app.include_router(internal.router)
app.include_router(products.router)

_media_root = Path(settings.MEDIA_ROOT)
_media_root.mkdir(parents=True, exist_ok=True)
app.mount(settings.MEDIA_URL_PATH, StaticFiles(directory=_media_root), name="media")


if __name__ == "__main__":
    uvicorn.run("main:app", reload=True, host="0.0.0.0", port=8000)
