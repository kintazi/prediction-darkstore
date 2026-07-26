from fastapi import APIRouter, Response, Request, HTTPException, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from models import AccountRole
from crud import account_crud, darkstore_crud
from services import jwt_service
from services.get_current_account import get_current_account_dep
from utils.database import get_db
from schemas import admin_schemas, darkstore_schemas, account_schemas
from schemas.common import StatusResponse

router = APIRouter(prefix="/admin")

TAG_ACCOUNTS = "Админ · Аккаунты"
TAG_DARKSTORES = "Админ · Дарксторы"

RESP_AUTH = {401: {"description": "Не аутентифицирован — нет или недействительна cookie `access_token`."}}
RESP_ADMIN = {**RESP_AUTH, 403: {"description": "Недостаточно прав — требуется роль `admin`."}}


@router.post(
    "/accounts",
    summary="Создать аккаунт сотрудника",
    tags=[TAG_ACCOUNTS],
    responses={**RESP_ADMIN, 400: {"description": "Логин уже занят."}},
)
async def create_account(account: admin_schemas.AccountCreate, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Создаёт нового сотрудника с ролью `user`.

    **Зачем:** завести учётную запись, которую затем можно привязать к даркстору(ам).
    **Тело:** `username`, `password`. Логин обрезается от пробелов и должен быть уникальным.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    if await account_crud.get_account_by_username(db, account.username):
        raise HTTPException(status_code=400, detail="Username already registered.")
    normalized_username = account.username.strip()
    new_user = await account_crud.create_account(
        db,
        normalized_username,
        account.password,
    )
    if new_user:
        return {"status": "success"}
    raise HTTPException(status_code=500, detail="Account has not been created.")

@router.get(
    "/accounts",
    summary="Список всех аккаунтов",
    tags=[TAG_ACCOUNTS],
    responses=RESP_ADMIN,
)
async def get_accounts(current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> list[account_schemas.AccountRead]:
    """
    Возвращает все аккаунты системы.

    **Зачем:** обзорный список сотрудников для админ-панели.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    return await account_crud.get_all_accounts(db=db)

@router.get(
    "/accounts/{account_id}",
    summary="Аккаунт по ID",
    tags=[TAG_ACCOUNTS],
    responses={**RESP_ADMIN, 404: {"description": "Аккаунт не найден."}},
)
async def get_account_by_id(account_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> account_schemas.AccountRead:
    """
    Возвращает данные одного аккаунта по его идентификатору.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    account = await account_crud.get_account_by_id(db=db, account_id=account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found.")
    return account

@router.get(
    "/accounts/{account_id}/darkstores",
    summary="Дарксторы сотрудника",
    tags=[TAG_ACCOUNTS],
    responses=RESP_ADMIN,
)
async def get_darkstores_of_account(account_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> list[darkstore_schemas.DarkStoreRead]:
    """
    Возвращает дарксторы, к которым привязан указанный сотрудник.

    **Зачем:** посмотреть зону ответственности конкретного сотрудника.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    return await account_crud.get_darkstores_of_account(db=db, account_id=account_id)

@router.patch(
    "/accounts/{account_id}/change-pass",
    summary="Сменить пароль сотрудника",
    tags=[TAG_ACCOUNTS],
    responses={**RESP_ADMIN, 404: {"description": "Аккаунт не найден."}},
)
async def change_password(account_id: int, data: admin_schemas.ChangePass, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Устанавливает новый пароль сотруднику **без** проверки текущего.

    **Зачем:** сброс пароля администратором. **Тело:** `password` — новый пароль.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    if await account_crud.change_password(db=db, account_id=account_id, new_password=data.password):
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="Account not found.")

@router.patch(
    "/accounts/{account_id}/block",
    summary="Заблокировать аккаунт",
    tags=[TAG_ACCOUNTS],
    responses={**RESP_ADMIN, 404: {"description": "Аккаунт не найден."}},
)
async def block_account(account_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Блокирует аккаунт (`is_banned = true`).

    Заблокированный сотрудник получает `403` на любой защищённый запрос.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    if current_account.id == account_id:
        raise HTTPException(status_code=403, detail="No rights.")
    if await account_crud.block_account(db=db, account_id=account_id):
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="Account not found.")

@router.patch(
    "/accounts/{account_id}/unblock",
    summary="Разблокировать аккаунт",
    tags=[TAG_ACCOUNTS],
    responses={**RESP_ADMIN, 404: {"description": "Аккаунт не найден."}},
)
async def unblock_account(account_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Снимает блокировку с аккаунта (`is_banned = false`) и возвращает сотруднику доступ.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    if current_account.id == account_id:
        raise HTTPException(status_code=403, detail="No rights.")
    if await account_crud.unblock_account(db=db, account_id=account_id):
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="Account not found.")

@router.delete(
    "/accounts/{account_id}/delete",
    summary="Удалить аккаунт",
    tags=[TAG_ACCOUNTS],
    responses={**RESP_ADMIN, 404: {"description": "Аккаунт не найден."}},
)
async def delete_account(account_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Удаляет аккаунт безвозвратно.

    Вместе с аккаунтом удаляются все его привязки к дарксторам.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    if await account_crud.delete_account(db=db, account_id=account_id):
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="Account not found.")


@router.post(
    "/darkstores",
    summary="Создать даркстор",
    tags=[TAG_DARKSTORES],
    responses=RESP_ADMIN,
)
async def create_darkstore(darkstore_data: darkstore_schemas.DarkStoreCreate, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Создаёт новый даркстор.

    **Тело:** `region`, `town`, `street`, `house` — адрес точки.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")

    new_darkstore = await darkstore_crud.create_darkstore(
        db=db,
        darkstore_data=darkstore_data
    )
    if new_darkstore:
        return {"status": "success"}
    raise HTTPException(status_code=500, detail="DarkStore has not been created.")

@router.get(
    "/darkstores",
    summary="Список всех дарксторов",
    tags=[TAG_DARKSTORES],
    responses=RESP_ADMIN,
)
async def get_darkstores(current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> list[darkstore_schemas.DarkStoreRead]:
    """
    Возвращает все дарксторы системы.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    return await darkstore_crud.get_all_darkstores(db=db)

@router.get(
    "/darkstores/analytics",
    summary="🚧 Аналитика по всем дарксторам (в разработке)",
    tags=[TAG_DARKSTORES],
    responses=RESP_ADMIN,
)
async def get_analytics_of_darkstores(current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> None:
    """
    🚧 **Заглушка.** Сводная аналитика по всем дарксторам. Логика пока не реализована — возвращает `null`.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    return None

@router.get(
    "/darkstores/analytics/{region}",
    summary="🚧 Аналитика по региону (в разработке)",
    tags=[TAG_DARKSTORES],
    responses=RESP_ADMIN,
)
async def get_analytics_of_darkstores_by_region(region: str, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> None:
    """
    🚧 **Заглушка.** Аналитика по дарксторам одного региона (`region` — путевой параметр). Возвращает `null`.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    darkstores = await darkstore_crud.get_darkstores_by_region(db=db, region=region)
    return None

@router.get(
    "/darkstores/{darkstore_id}",
    summary="Даркстор по ID",
    tags=[TAG_DARKSTORES],
    responses={**RESP_ADMIN, 404: {"description": "Даркстор не найден."}},
)
async def get_darkstore_by_id(darkstore_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> darkstore_schemas.DarkStoreRead:
    """
    Возвращает данные одного даркстора по его идентификатору.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    darkstore = await darkstore_crud.get_darkstore_by_id(db=db, darkstore_id=darkstore_id)
    if not darkstore:
        raise HTTPException(status_code=404, detail="DarkStore not found.")
    return darkstore

@router.post(
    "/darkstores/{darkstore_id}/add-account",
    summary="Привязать сотрудника к даркстору",
    tags=[TAG_DARKSTORES],
    responses=RESP_ADMIN,
)
async def add_account_to_darkstore(darkstore_id: int, data: account_schemas.AccountId, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Привязывает сотрудника (`data.id`) к даркстору из пути.

    Операция идемпотентна: повторная привязка не создаёт дубликат.
    **Зачем:** дать сотруднику доступ к даркстору в его личном кабинете.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    if await darkstore_crud.create_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=data.id):
        return {"status": "success"}
    return {"status": "error"}

@router.delete(
    "/darkstores/{darkstore_id}/rm-account",
    summary="Отвязать сотрудника от даркстора",
    tags=[TAG_DARKSTORES],
    responses=RESP_ADMIN,
)
async def rm_account_from_darkstore(darkstore_id: int, data: account_schemas.AccountId, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Удаляет привязку сотрудника (`data.id`) к даркстору из пути.

    Возвращает `{ "status": "error" }`, если такой привязки не было.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    if await darkstore_crud.delete_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=data.id):
        return {"status": "success"}
    return {"status": "error"}

@router.get(
    "/darkstores/{darkstore_id}/analytics",
    summary="🚧 Аналитика даркстора (в разработке)",
    tags=[TAG_DARKSTORES],
    responses={**RESP_ADMIN, 404: {"description": "Даркстор не найден."}},
)
async def get_analytics_of_darkstore_by_id(darkstore_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> None:
    """
    🚧 **Заглушка.** Аналитика по одному даркстору. Логика пока не реализована.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    darkstore = await darkstore_crud.get_darkstore_by_id(db=db, darkstore_id=darkstore_id)

@router.delete(
    "/darkstores/{darkstore_id}/delete",
    summary="Удалить даркстор",
    tags=[TAG_DARKSTORES],
    responses={**RESP_ADMIN, 404: {"description": "Даркстор не найден."}},
)
async def delete_darkstore(darkstore_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Удаляет даркстор безвозвратно.

    Вместе с даркстором удаляются все привязки сотрудников к нему.
    """
    if current_account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")
    if await darkstore_crud.delete_darkstore(db=db, darkstore_id=darkstore_id):
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="DarkStore not found.")
