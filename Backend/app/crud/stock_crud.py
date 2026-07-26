"""Остатки товаров по дарксторам (`darkstore_stock`).

Карточка товара одна на сеть, а остаток/цена — у каждого даркстора свои, поэтому всё,
что касается количества, живёт здесь, а не в справочнике.
"""
from datetime import date as date_type, timedelta
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import models

StockRow = tuple[models.DarkstoreStock, models.CatalogProduct, models.ProductCategory]


async def get_position(
    db: AsyncSession,
    darkstore_id: int,
    catalog_product_id: int,
) -> Optional[models.DarkstoreStock]:
    result = await db.execute(
        select(models.DarkstoreStock).where(
            models.DarkstoreStock.darkstore_id == darkstore_id,
            models.DarkstoreStock.catalog_product_id == catalog_product_id,
        )
    )
    return result.scalar_one_or_none()


def _assortment_query(darkstore_id: int, category: Optional[str], search: Optional[str]):
    stmt = (
        select(models.DarkstoreStock, models.CatalogProduct, models.ProductCategory)
        .join(models.CatalogProduct, models.CatalogProduct.id == models.DarkstoreStock.catalog_product_id)
        .join(models.ProductCategory, models.ProductCategory.id == models.CatalogProduct.category_id)
        .where(models.DarkstoreStock.darkstore_id == darkstore_id)
    )
    if category:
        stmt = stmt.where(models.ProductCategory.name == category)
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(models.CatalogProduct.name.ilike(pattern, escape="\\"))
    return stmt


async def list_assortment(
    db: AsyncSession,
    darkstore_id: int,
    category: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[StockRow], int]:
    """Ассортимент даркстора: остаток + карточка товара + категория."""
    base = _assortment_query(darkstore_id=darkstore_id, category=category, search=search)

    total = await db.scalar(select(func.count()).select_from(base.subquery()))

    result = await db.execute(
        base.order_by(
            models.ProductCategory.sort_order.asc(),
            models.CatalogProduct.subcategory.asc(),
            models.CatalogProduct.name.asc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return [(row[0], row[1], row[2]) for row in result.all()], int(total or 0)


async def get_assortment_row(
    db: AsyncSession,
    darkstore_id: int,
    catalog_product_id: int,
) -> Optional[StockRow]:
    result = await db.execute(
        _assortment_query(darkstore_id=darkstore_id, category=None, search=None).where(
            models.DarkstoreStock.catalog_product_id == catalog_product_id
        )
    )
    row = result.first()
    return (row[0], row[1], row[2]) if row else None


async def upsert_position(
    db: AsyncSession,
    darkstore_id: int,
    catalog_product_id: int,
    quantity: int,
    price: float,
    discount: float,
    demand_per_hour: float,
) -> models.DarkstoreStock:
    """Ставит позицию в ассортимент даркстора с заданными значениями (создаёт или заменяет).

    Идемпотентно: повторный вызов с теми же значениями даёт тот же результат — поэтому
    ручка выставления остатка это PUT, а не POST.
    """
    position = await get_position(db=db, darkstore_id=darkstore_id, catalog_product_id=catalog_product_id)
    if position is None:
        position = models.DarkstoreStock(
            darkstore_id=darkstore_id,
            catalog_product_id=catalog_product_id,
        )
        db.add(position)

    position.quantity = quantity
    position.price = price
    position.discount = discount
    position.demand_per_hour = demand_per_hour

    await db.commit()
    await db.refresh(position)
    return position


async def patch_position(
    db: AsyncSession,
    position: models.DarkstoreStock,
    quantity: Optional[int] = None,
    quantity_delta: Optional[int] = None,
    price: Optional[float] = None,
    discount: Optional[float] = None,
    demand_per_hour: Optional[float] = None,
) -> models.DarkstoreStock:
    """Частичное изменение позиции.

    `quantity` — выставить точное значение (инвентаризация), `quantity_delta` — сдвинуть
    на величину (приёмка `+10`, списание `-3`). Остаток не опускается ниже нуля: минус
    на складе означал бы ошибку учёта, и молча хранить его хуже, чем обрезать до нуля.
    """
    if quantity is not None:
        position.quantity = max(0, quantity)
    if quantity_delta is not None:
        position.quantity = max(0, position.quantity + quantity_delta)
    if price is not None:
        position.price = price
    if discount is not None:
        position.discount = discount
    if demand_per_hour is not None:
        position.demand_per_hour = demand_per_hour

    await db.commit()
    await db.refresh(position)
    return position


async def delete_position(db: AsyncSession, position: models.DarkstoreStock) -> None:
    """Убирает товар из ассортимента даркстора. Карточка товара и история продаж остаются."""
    await db.delete(position)
    await db.commit()


async def sales_by_product(
    db: AsyncSession,
    darkstore_id: int,
    today: date_type,
) -> dict[int, dict[str, int]]:
    """{catalog_product_id: {'yesterday': N, 'today': M}} из реальной истории продаж.

    Раньше эти числа были захардкожены в карточке товара. Теперь считаются из
    `ordered_products`; если продаж не было, товара в словаре просто нет — вызывающий
    подставит нули.
    """
    yesterday = today - timedelta(days=1)
    result = await db.execute(
        select(
            models.OrderedProduct.product_id,
            models.OrderedProduct.date,
            func.sum(models.OrderedProduct.sell_count),
        )
        .where(
            models.OrderedProduct.darkstore_id == darkstore_id,
            models.OrderedProduct.date.in_([yesterday, today]),
        )
        .group_by(models.OrderedProduct.product_id, models.OrderedProduct.date)
    )

    sales: dict[int, dict[str, int]] = {}
    for product_id, sold_date, total in result.all():
        entry = sales.setdefault(product_id, {"yesterday": 0, "today": 0})
        entry["today" if sold_date == today else "yesterday"] = int(total or 0)
    return sales
