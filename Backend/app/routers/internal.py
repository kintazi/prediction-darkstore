import secrets

from fastapi import APIRouter, HTTPException, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from crud import ml_crud
from services import ml_service
from utils.database import get_db
from schemas import ml_schemas
from schemas.common import StatusResponse

router = APIRouter(prefix="/internal")

TAG_INTERNAL = "Внутреннее · ML-задачи"

RESP_TOKEN = {401: {"description": "Отсутствует или неверный токен воркера (`Authorization: Bearer <ML_WORKER_TOKEN>`)."}}


def _extract_token(request: Request) -> str:
    """Достаёт токен из `Authorization: Bearer <token>` или `X-Worker-Token`."""
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("X-Worker-Token", "").strip()


async def require_worker_token(request: Request) -> None:
    """Проверяет единый общий секрет всех воркеров (constant-time сравнение)."""
    token = _extract_token(request)
    expected = settings.ML_WORKER_TOKEN
    if not token or not expected or not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid worker token.")


@router.get(
    "/ml/tasks/next",
    summary="Забрать следующую задачу из очереди",
    tags=[TAG_INTERNAL],
    responses={
        200: {"description": "Есть задача — тело `AnalyzeTask`.", "model": ml_schemas.AnalyzeTask},
        204: {"description": "Очередь пуста — задач нет (пустое тело)."},
        **RESP_TOKEN,
    },
)
async def claim_next_task(
    _: None = Depends(require_worker_token),
    db: AsyncSession = Depends(get_db),
):
    """
    **Pull-ручка для воркеров.** Аутентификация — единый токен `ML_WORKER_TOKEN`
    (`Authorization: Bearer …`), не cookie сотрудника.

    Атомарно берёт самую старую задачу из очереди, помечает её `processing` и возвращает
    её данные (город даркстора + историческая витрина продаж + текущие остатки). На
    PostgreSQL используется `FOR UPDATE SKIP LOCKED`, поэтому сотни воркеров могут
    опрашивать очередь одновременно и не заберут одну задачу дважды.

    - `200` + `AnalyzeTask` — задача выдана.
    - `204` — задач нет (воркеру следует подождать ~1 сек и повторить).

    «Зависшие» задачи (воркер забрал, но не вернул результат дольше `ML_TASK_STALE_SECONDS`)
    автоматически снова становятся доступными.
    """
    task = await ml_crud.claim_next_task(db=db, stale_seconds=settings.ML_TASK_STALE_SECONDS)
    if not task:
        return Response(status_code=204)
    return await ml_service.build_task_payload(db=db, analysis=task)


@router.post(
    "/ml/tasks/{analysis_id}/result",
    summary="Вернуть результат задачи",
    tags=[TAG_INTERNAL],
    responses={
        200: {"description": "Результат принят и сохранён."},
        404: {"description": "Задача не найдена."},
        **RESP_TOKEN,
    },
)
async def submit_task_result(
    analysis_id: int,
    payload: ml_schemas.AnalyzeResult,
    _: None = Depends(require_worker_token),
    db: AsyncSession = Depends(get_db),
) -> StatusResponse:
    """
    Воркер присылает сюда результат по завершении расчёта. Аутентификация — единый
    токен `ML_WORKER_TOKEN`.

    Тело — `AnalyzeResult`: статус (`completed`/`failed`), рекомендации по закупке и
    разобранные внешние факторы. Задача переводится в `completed` (или `failed`), результат
    сохраняется в историю анализов.
    """
    analysis = await ml_crud.get_analysis(db=db, analysis_id=analysis_id)
    if not analysis:
        raise HTTPException(status_code=404, detail="Task not found.")
    await ml_service.store_result(db=db, analysis=analysis, result=payload)
    return {"status": "success"}
