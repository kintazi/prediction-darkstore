"""Очередь заказов на сборку в дарксторе (`darkstore_orders`).

Pull-модель, как у очереди ML-задач: заказ создаётся со статусом `new`, приложение
даркстора забирает следующий (`claim_next_order` → `processing`), собирает и закрывает
(`complete_order` → `done`).
"""
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import models


async def create_order(
    db: AsyncSession,
    darkstore_id: int,
    items: list[dict],
    note: Optional[str] = None,
    created_by: Optional[int] = None,
) -> models.DarkstoreOrder:
    """Кладёт новый заказ в очередь даркстора (`status = new`)."""
    order = models.DarkstoreOrder(
        darkstore_id=darkstore_id,
        items=items,
        note=note,
        created_by=created_by,
        status=models.OrderStatus.new,
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)
    return order


async def get_order(db: AsyncSession, order_id: int) -> Optional[models.DarkstoreOrder]:
    result = await db.execute(
        select(models.DarkstoreOrder).where(models.DarkstoreOrder.id == order_id)
    )
    return result.scalar_one_or_none()


async def list_orders(
    db: AsyncSession,
    darkstore_id: int,
    status: Optional[models.OrderStatus] = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[models.DarkstoreOrder], int]:
    """Список заказов даркстора (последовательность), при желании — по статусу."""
    base = select(models.DarkstoreOrder).where(
        models.DarkstoreOrder.darkstore_id == darkstore_id
    )
    if status is not None:
        base = base.where(models.DarkstoreOrder.status == status)

    total = await db.scalar(select(func.count()).select_from(base.subquery()))
    result = await db.execute(
        base.order_by(models.DarkstoreOrder.created_at.asc(), models.DarkstoreOrder.id.asc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), int(total or 0)


async def count_pending(db: AsyncSession, darkstore_id: int) -> int:
    """Сколько новых (ещё не взятых) заказов ждёт в очереди даркстора."""
    result = await db.execute(
        select(func.count())
        .select_from(models.DarkstoreOrder)
        .where(
            models.DarkstoreOrder.darkstore_id == darkstore_id,
            models.DarkstoreOrder.status == models.OrderStatus.new,
        )
    )
    return int(result.scalar_one() or 0)


async def claim_next_order(
    db: AsyncSession, darkstore_id: int
) -> Optional[models.DarkstoreOrder]:
    """Атомарно забирает самый старый новый заказ и помечает его `processing`.

    На PostgreSQL — `FOR UPDATE SKIP LOCKED`, чтобы несколько экземпляров приложения
    даркстора могли опрашивать очередь одновременно и не забрать один заказ дважды.
    """
    stmt = (
        select(models.DarkstoreOrder)
        .where(
            models.DarkstoreOrder.darkstore_id == darkstore_id,
            models.DarkstoreOrder.status == models.OrderStatus.new,
        )
        .order_by(models.DarkstoreOrder.created_at.asc(), models.DarkstoreOrder.id.asc())
        .limit(1)
    )
    if db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    result = await db.execute(stmt)
    order = result.scalar_one_or_none()
    if not order:
        return None
    order.status = models.OrderStatus.processing
    order.claimed_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(order)
    return order


async def set_status(
    db: AsyncSession,
    order: models.DarkstoreOrder,
    status: models.OrderStatus,
    completed: bool = False,
) -> models.DarkstoreOrder:
    order.status = status
    if completed:
        order.completed_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(order)
    return order
