from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func, delete
import models
from utils.bcrypt_util import hash_password
from typing import Optional
from schemas import darkstore_schemas
from datetime import datetime, date, timezone

async def get_darkstore_by_id(db: AsyncSession, darkstore_id: int) -> Optional[models.DarkStore]:
    result = await db.execute(select(models.DarkStore).where(models.DarkStore.id == darkstore_id))
    return result.scalar_one_or_none()

async def get_darkstores_by_region(db: AsyncSession, region: str) -> list[models.DarkStore]:
    result = await db.execute(
        select(models.DarkStore).where(func.lower(models.DarkStore.region) == region.lower())
    )
    return result.scalars().all()

async def get_all_darkstores(db: AsyncSession) -> list[models.DarkStore]:
    result = await db.execute(select(models.DarkStore))
    return result.scalars().all()

async def get_ordered_products(
    db: AsyncSession,
    darkstore_id: int,
    since: Optional[date] = None,
) -> list[models.OrderedProduct]:
    """Историческая витрина продаж даркстора — обучающая выборка для ML-воркера.

    `since` ограничивает выборку датой (включительно): воркеру нужны последние ~90 дней,
    а не вся история целиком.
    """
    stmt = select(models.OrderedProduct).where(models.OrderedProduct.darkstore_id == darkstore_id)
    if since is not None:
        stmt = stmt.where(models.OrderedProduct.date >= since)
    result = await db.execute(stmt.order_by(models.OrderedProduct.date.asc()))
    return result.scalars().all()


async def get_last_order_date(db: AsyncSession, darkstore_id: int) -> Optional[date]:
    """Самая свежая дата в витрине продаж даркстора (конец окна истории)."""
    result = await db.execute(
        select(func.max(models.OrderedProduct.date)).where(
            models.OrderedProduct.darkstore_id == darkstore_id
        )
    )
    return result.scalar_one_or_none()

async def get_products(db: AsyncSession, darkstore_id: int):
    """Ассортимент даркстора с остатками — товары, по которым нужны рекомендации ML.

    Возвращает тройки (позиция склада, карточка товара, категория): модели нужен числовой
    `product_id`/`category_id`, а человекочитаемые имена уходят в ответ для сотрудника.
    """
    result = await db.execute(
        select(models.DarkstoreStock, models.CatalogProduct, models.ProductCategory)
        .join(models.CatalogProduct, models.CatalogProduct.id == models.DarkstoreStock.catalog_product_id)
        .join(models.ProductCategory, models.ProductCategory.id == models.CatalogProduct.category_id)
        .where(models.DarkstoreStock.darkstore_id == darkstore_id)
    )
    return [(row[0], row[1], row[2]) for row in result.all()]

async def get_accounts_of_darkstore(db: AsyncSession, darkstore_id: int) -> list[models.DarkStoreBinding]:
    result = await db.execute(select(models.DarkStoreBinding).where(models.DarkStoreBinding.darkstore_id == darkstore_id))
    return result.scalars().all()

async def create_darkstore(db: AsyncSession, darkstore_data: darkstore_schemas.DarkStoreCreate) -> models.DarkStore:
    darkstore = models.DarkStore(
        region=darkstore_data.region,
        town=darkstore_data.town,
        street=darkstore_data.street,
        house=darkstore_data.house
    )
    db.add(darkstore)
    await db.commit()
    await db.refresh(darkstore)
    return darkstore

async def delete_darkstore(db: AsyncSession, darkstore_id: int) -> bool:
    darkstore = await get_darkstore_by_id(db=db, darkstore_id=darkstore_id)
    if darkstore:
        await db.execute(delete(models.DarkStoreBinding).where(models.DarkStoreBinding.darkstore_id == darkstore_id))
        await db.delete(darkstore)
        await db.commit()
        if not await get_darkstore_by_id(db=db, darkstore_id=darkstore_id):
            return True
    return False

async def get_darkstore_binding(db: AsyncSession, darkstore_id: int, account_id: int) -> Optional[models.DarkStoreBinding]:
    result = await db.execute(select(models.DarkStoreBinding).where(models.DarkStoreBinding.darkstore_id == darkstore_id,
                                                                    models.DarkStoreBinding.account_id == account_id))
    return result.scalar_one_or_none()

async def create_darkstore_binding(db: AsyncSession, darkstore_id: int, account_id: int) -> models.DarkStoreBinding:
    existing = await get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=account_id)
    if existing:
        return existing
    darkstore_binding = models.DarkStoreBinding(
        account_id=account_id,
        darkstore_id=darkstore_id
    )
    db.add(darkstore_binding)
    await db.commit()
    await db.refresh(darkstore_binding)
    return darkstore_binding

async def delete_darkstore_binding(db: AsyncSession, darkstore_id: int, account_id: int) -> bool:
    darkstore_binding = await get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=account_id)
    if darkstore_binding:
        await db.delete(darkstore_binding)
        await db.commit()
        if not await get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=account_id):
            return True
    return False

async def add_order(db: AsyncSession, darkstore_id: int, data: darkstore_schemas.NewOrder) -> bool:
    """Регистрирует продажи: списывает остаток и копит `sell_count` по дате.

    Товар ищется по штрих-коду (`product_id`), а при его отсутствии — по названию.
    Позиции, которых нет в ассортименте этого даркстора, пропускаются: продать то, чего
    на складе нет, нельзя, а молча заводить позицию по факту продажи — значит скрывать
    ошибку в данных.
    """
    cur_date = data.date or date.today()

    for new_product in data.products:
        product = None
        if new_product.product_id:
            result = await db.execute(
                select(models.CatalogProduct).where(
                    models.CatalogProduct.product_id == new_product.product_id
                )
            )
            product = result.scalar_one_or_none()
        if product is None and new_product.product_name:
            result = await db.execute(
                select(models.CatalogProduct).where(
                    models.CatalogProduct.name == new_product.product_name
                )
            )
            product = result.scalar_one_or_none()
        if product is None:
            continue

        stock_res = await db.execute(
            select(models.DarkstoreStock).where(
                models.DarkstoreStock.darkstore_id == darkstore_id,
                models.DarkstoreStock.catalog_product_id == product.id,
            )
        )
        position = stock_res.scalar_one_or_none()
        if position is None:
            continue

        position.quantity = max(0, position.quantity - new_product.count)
        if new_product.price is not None:
            position.price = new_product.price
        if new_product.discount is not None:
            position.discount = new_product.discount

        ordered_res = await db.execute(
            select(models.OrderedProduct).where(
                models.OrderedProduct.darkstore_id == darkstore_id,
                models.OrderedProduct.product_id == product.id,
                models.OrderedProduct.date == cur_date,
            )
        )
        ordered_product = ordered_res.scalar_one_or_none()

        if ordered_product:
            ordered_product.balance = position.quantity
            ordered_product.sell_count = ordered_product.sell_count + new_product.count
            ordered_product.price = position.price
            ordered_product.discount = position.discount
        else:
            db.add(models.OrderedProduct(
                darkstore_id=darkstore_id,
                product_id=product.id,
                category_id=product.category_id,
                date=cur_date,
                balance=position.quantity,
                price=position.price,
                discount=position.discount,
                sell_count=new_product.count,
            ))

    await db.commit()
    return True
