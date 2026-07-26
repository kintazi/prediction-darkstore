"""Доступ к витрине признаков модели (`ml_feature_mart`).

Backend читает отсюда строки признаков на нужные даты и кладёт их в задачу воркеру.
Запись (первичная загрузка витрины из CSV) — отдельным скриптом `tools/load_feature_mart.py`,
а не через этот модуль: заливка миллионов строк идёт bulk-операциями мимо ORM.
"""
from datetime import date as date_type

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

import models


async def get_store_dates(db: AsyncSession, store_id: str) -> list[date_type]:
    """Все даты, которые есть в витрине для магазина, по возрастанию.

    Дешёвый `DISTINCT date` по индексу — нужен, чтобы backend подобрал сезонные аналоги
    для будущих дат прогноза, не таща в память сами строки признаков.
    """
    result = await db.execute(
        select(models.FeatureMart.date)
        .where(models.FeatureMart.store_id == str(store_id))
        .distinct()
        .order_by(models.FeatureMart.date.asc())
    )
    return list(result.scalars().all())


async def get_rows_for_dates(
    db: AsyncSession,
    store_id: str,
    dates: list[date_type],
) -> list[models.FeatureMart]:
    """Строки признаков магазина за указанные даты (все товары этих дней)."""
    if not dates:
        return []
    result = await db.execute(
        select(models.FeatureMart).where(
            models.FeatureMart.store_id == str(store_id),
            models.FeatureMart.date.in_(dates),
        )
    )
    return list(result.scalars().all())


async def list_store_ids(db: AsyncSession) -> list[str]:
    """Все store_id, которые есть в витрине — для подсказки при несовпадении маппинга."""
    result = await db.execute(select(models.FeatureMart.store_id).distinct())
    return sorted(str(s) for s in result.scalars().all())


async def has_data_for_store(db: AsyncSession, store_id: str) -> bool:
    """Есть ли в витрине хоть одна строка для магазина (без выборки строк)."""
    result = await db.execute(
        select(func.count())
        .select_from(models.FeatureMart)
        .where(models.FeatureMart.store_id == str(store_id))
        .limit(1)
    )
    return (result.scalar_one() or 0) > 0
