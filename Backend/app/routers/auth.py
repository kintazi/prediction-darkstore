from fastapi import APIRouter, Response, Request, HTTPException, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from config import isProduction, settings
from crud import account_crud
from services import jwt_service
from utils.database import get_db
from utils.limiter import limiter
from schemas import account_schemas
from schemas.common import StatusResponse, LoginResponse
from utils import bcrypt_util

router = APIRouter(prefix="/auth", tags=["Аутентификация"])


@router.post(
    "/login",
    summary="Вход в систему",
    responses={
        200: {"description": "Успешный вход. Установлена httpOnly-cookie `access_token`."},
        401: {"description": "Неверный логин или пароль."},
        429: {"description": "Слишком много попыток входа — превышен лимит 5 запросов в минуту."},
    },
)
@limiter.limit("5/minute")
async def login(
    request: Request,
    response: Response,
    form: account_schemas.AccountLogin,
    db: AsyncSession = Depends(get_db)
) -> LoginResponse:
    """
    Аутентифицирует пользователя по логину и паролю.

    При успехе сервер устанавливает **httpOnly-cookie** `access_token` (JWT). Эта cookie
    автоматически отправляется во всех последующих запросах — вручную передавать токен
    не нужно. В Swagger UI после входа она сохранится и подставится в защищённые ручки.

    - **Тело:** `username`, `password`.
    - **Ответ:** `{ "status": "success" }` + cookie `access_token`.
    - **Лимит:** не более 5 попыток входа в минуту с одного IP (защита от перебора).
    - **Зачем:** получить сессию для работы с остальным API.
    """
    account = await account_crud.get_account_by_username(db, form.username)

    if not account:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if not bcrypt_util.compare_password(account.hashed_password, form.password):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    access_token = await jwt_service.create_token(account_id=account.id, type="access_token")
    response.set_cookie(
        "access_token",
        access_token,
        httponly=True,
        secure=True,
        samesite="None",
        max_age=60 * settings.TOKENS_EXPIRE_MINUTES["access_token"]
    )

    return {"status": "success"}


@router.post(
    "/logout",
    summary="Выход из системы",
    responses={200: {"description": "Cookie `access_token` удалена."}},
)
async def logout(response: Response) -> StatusResponse:
    """
    Завершает сессию: удаляет cookie `access_token` в браузере.

    Сам JWT на сервере не отзывается (действует до истечения срока), но браузер
    перестаёт его отправлять, и защищённые ручки становятся недоступны.
    """
    response.delete_cookie("access_token")
    return {"status": "success"}
