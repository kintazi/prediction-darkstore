"""Справочник товаров и категорий (`catalog_products`, `product_categories`)."""
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import models
from schemas import product_schemas

DEFAULT_CATEGORY_ORDER = [
    "Овощи и фрукты",
    "Молоко, яйца и сыр",
    "Хлеб и выпечка",
    "Мясо и рыба",
    "Морозилка",
    "Вода и напитки",
    "Сладкое",
    "Снеки",
    "Бакалея",
    "ЗОЖ и веганство",
    "Для детей",
]


async def get_category_by_name(db: AsyncSession, name: str) -> Optional[models.ProductCategory]:
    result = await db.execute(
        select(models.ProductCategory).where(models.ProductCategory.name == name)
    )
    return result.scalar_one_or_none()


async def get_category(db: AsyncSession, category_id: int) -> Optional[models.ProductCategory]:
    result = await db.execute(
        select(models.ProductCategory).where(models.ProductCategory.id == category_id)
    )
    return result.scalar_one_or_none()


async def get_or_create_category(db: AsyncSession, name: str) -> models.ProductCategory:
    """Категория по имени, при отсутствии — создаётся.

    Товар нельзя завести без категории, а заставлять клиента заводить её отдельным
    запросом — лишний шаг: категория это просто имя.
    """
    category = await get_category_by_name(db=db, name=name)
    if category:
        return category
    order = DEFAULT_CATEGORY_ORDER.index(name) if name in DEFAULT_CATEGORY_ORDER else 1000
    category = models.ProductCategory(name=name, sort_order=order)
    db.add(category)
    await db.flush()
    return category


async def list_categories(db: AsyncSession) -> list[tuple[models.ProductCategory, str, int]]:
    """(категория, подкатегория, количество активных товаров) в торговом порядке."""
    result = await db.execute(
        select(
            models.ProductCategory,
            models.CatalogProduct.subcategory,
            func.count(models.CatalogProduct.id),
        )
        .join(models.CatalogProduct, models.CatalogProduct.category_id == models.ProductCategory.id)
        .where(models.CatalogProduct.is_active.is_(True))
        .group_by(models.ProductCategory.id, models.CatalogProduct.subcategory)
        .order_by(
            models.ProductCategory.sort_order.asc(),
            models.ProductCategory.name.asc(),
            models.CatalogProduct.subcategory.asc(),
        )
    )
    return [(row[0], row[1], int(row[2])) for row in result.all()]


async def get_product(db: AsyncSession, product_id: str) -> Optional[models.CatalogProduct]:
    """Товар по штрих-коду."""
    result = await db.execute(
        select(models.CatalogProduct).where(models.CatalogProduct.product_id == product_id)
    )
    return result.scalar_one_or_none()


async def get_product_by_pk(db: AsyncSession, catalog_product_id: int) -> Optional[models.CatalogProduct]:
    """Товар по числовому id (тот, что видит ML-воркер)."""
    result = await db.execute(
        select(models.CatalogProduct).where(models.CatalogProduct.id == catalog_product_id)
    )
    return result.scalar_one_or_none()


def _filtered(
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    search: Optional[str] = None,
    include_inactive: bool = False,
):
    """Условия выборки — общие для списка и для подсчёта, чтобы `total` совпадал с выдачей."""
    stmt = select(models.CatalogProduct).join(
        models.ProductCategory, models.CatalogProduct.category_id == models.ProductCategory.id
    )
    if not include_inactive:
        stmt = stmt.where(models.CatalogProduct.is_active.is_(True))
    if category:
        stmt = stmt.where(models.ProductCategory.name == category)
    if subcategory:
        stmt = stmt.where(models.CatalogProduct.subcategory == subcategory)
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(models.CatalogProduct.name.ilike(pattern, escape="\\"))
    return stmt


async def list_products(
    db: AsyncSession,
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    search: Optional[str] = None,
    include_inactive: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[tuple[models.CatalogProduct, models.ProductCategory]], int]:
    """Страница товаров вместе с их категориями + общее количество под тем же фильтром."""
    base = _filtered(
        category=category, subcategory=subcategory, search=search, include_inactive=include_inactive
    )

    total = await db.scalar(select(func.count()).select_from(base.subquery()))

    result = await db.execute(
        base.add_columns(models.ProductCategory)
        .order_by(
            models.ProductCategory.sort_order.asc(),
            models.CatalogProduct.subcategory.asc(),
            models.CatalogProduct.name.asc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return [(row[0], row[1]) for row in result.all()], int(total or 0)


async def create_product(
    db: AsyncSession,
    data: product_schemas.ProductCreate,
) -> tuple[models.CatalogProduct, models.ProductCategory]:
    """Заводит карточку товара. Уникальность штрих-кода проверяет вызывающий."""
    category = await get_or_create_category(db=db, name=data.category)
    product = models.CatalogProduct(
        product_id=data.product_id,
        name=data.name,
        category_id=category.id,
        subcategory=data.subcategory,
        description=data.description,
        unit=data.unit,
        nutrition=data.nutrition.model_dump() if data.nutrition else None,
        is_active=True,
    )
    db.add(product)
    await db.commit()
    await db.refresh(product)
    return product, category


async def update_product(
    db: AsyncSession,
    product: models.CatalogProduct,
    data: product_schemas.ProductUpdate,
) -> tuple[models.CatalogProduct, models.ProductCategory]:
    """Частичное обновление карточки: меняются только переданные поля."""
    fields = data.model_dump(exclude_unset=True)

    if "category" in fields:
        category = await get_or_create_category(db=db, name=fields.pop("category"))
        product.category_id = category.id
    if "nutrition" in fields:
        nutrition = fields.pop("nutrition")
        product.nutrition = nutrition if nutrition is None else nutrition

    for field, value in fields.items():
        setattr(product, field, value)

    await db.commit()
    await db.refresh(product)
    category = await get_category(db=db, category_id=product.category_id)
    return product, category


async def delete_product(db: AsyncSession, product: models.CatalogProduct) -> None:
    await db.delete(product)
    await db.commit()


async def set_image_path(
    db: AsyncSession,
    product: models.CatalogProduct,
    image_path: Optional[str],
) -> models.CatalogProduct:
    """Привязывает к товару файл фото (путь относительно MEDIA_ROOT)."""
    product.image_path = image_path
    await db.commit()
    await db.refresh(product)
    return product


async def count_usages(db: AsyncSession, catalog_product_id: int) -> tuple[int, int]:
    """(позиций на складах, строк в истории продаж) — чтобы не удалить используемый товар."""
    stock = await db.scalar(
        select(func.count())
        .select_from(models.DarkstoreStock)
        .where(models.DarkstoreStock.catalog_product_id == catalog_product_id)
    )
    history = await db.scalar(
        select(func.count())
        .select_from(models.OrderedProduct)
        .where(models.OrderedProduct.product_id == catalog_product_id)
    )
    return int(stock or 0), int(history or 0)
