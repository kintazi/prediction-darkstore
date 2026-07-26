from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import or_, and_
from datetime import datetime, date, timezone, timedelta
from typing import Optional
import models


async def create_analysis(
    db: AsyncSession,
    darkstore_id: int,
    requested_by: Optional[int] = None,
    target_date: Optional[date] = None,
) -> models.MLAnalysis:
    """Ставит новую задачу в очередь со статусом `pending`.

    `target_date` — посчитать расход товаров ровно за этот день (горизонт = 1 день).
    None — обычный горизонт в несколько дней начиная с завтра.
    """
    analysis = models.MLAnalysis(
        darkstore_id=darkstore_id,
        requested_by=requested_by,
        target_date=target_date,
        status=models.AnalysisStatus.pending,
    )
    db.add(analysis)
    await db.commit()
    await db.refresh(analysis)
    return analysis

async def get_analysis(db: AsyncSession, analysis_id: int) -> Optional[models.MLAnalysis]:
    result = await db.execute(select(models.MLAnalysis).where(models.MLAnalysis.id == analysis_id))
    return result.scalar_one_or_none()

async def get_latest_analysis_by_darkstore(db: AsyncSession, darkstore_id: int) -> Optional[models.MLAnalysis]:
    result = await db.execute(
        select(models.MLAnalysis)
        .where(models.MLAnalysis.darkstore_id == darkstore_id)
        .order_by(models.MLAnalysis.created_at.desc(), models.MLAnalysis.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()

async def claim_next_task(db: AsyncSession, stale_seconds: int) -> Optional[models.MLAnalysis]:
    """Атомарно забирает следующую задачу из очереди и помечает её `processing`.

    Берётся самая старая задача, которая:
      * `pending` (ещё никем не взята), ИЛИ
      * `processing`, но «зависла» (воркер забрал давно и не вернул результат —
        старше `stale_seconds`), чтобы упавший воркер не блокировал задачу навсегда.

    На PostgreSQL используется `FOR UPDATE SKIP LOCKED`: сотни воркеров могут
    опрашивать очередь одновременно, не мешая друг другу и не забирая одну и ту же
    задачу дважды. Возвращает задачу или None, если очередь пуста.
    """
    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(seconds=stale_seconds)
    stmt = (
        select(models.MLAnalysis)
        .where(
            or_(
                models.MLAnalysis.status == models.AnalysisStatus.pending,
                and_(
                    models.MLAnalysis.status == models.AnalysisStatus.processing,
                    models.MLAnalysis.claimed_at < stale_before,
                ),
            )
        )
        .order_by(models.MLAnalysis.created_at.asc(), models.MLAnalysis.id.asc())
        .limit(1)
    )
    if db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()
    if not task:
        return None
    task.status = models.AnalysisStatus.processing
    task.claimed_at = now
    await db.commit()
    await db.refresh(task)
    return task

async def set_analysis_status(
    db: AsyncSession,
    analysis: models.MLAnalysis,
    status: models.AnalysisStatus,
    error: Optional[str] = None,
    result: Optional[dict] = None,
    completed: bool = False,
) -> models.MLAnalysis:
    analysis.status = status
    if error is not None:
        analysis.error = error
    if result is not None:
        analysis.result = result
    if completed:
        analysis.completed_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(analysis)
    return analysis
