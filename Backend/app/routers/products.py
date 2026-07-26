"""Справочник товаров: карточки, категории, фото.

Здесь только карточка товара — одна на всю сеть. Остатки, цены и всё, что зависит от
конкретного даркстора, — в `/account/darkstores/{id}/products` (роутер `account`).
"""
import re
from pathlib import Path
from typing import Optional

import anyio
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

import models
from config import settings
from crud import product_crud
from models import AccountRole
from schemas import product_schemas
from schemas.common import StatusResponse
from services.get_current_account import get_current_account_dep
from utils.database import get_db

router = APIRouter(prefix="/products")

TAG_PRODUCTS = "Товары"

RESP_AUTH = {401: {"description": "Не аутентифицирован — нет или недействительна cookie `access_token`."}}
RESP_ADMIN = {**RESP_AUTH, 403: {"description": "Недостаточно прав — требуется роль `admin`."}}

_EXTENSION_BY_TYPE = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

_SAFE_PRODUCT_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def require_admin(account) -> None:
    if account.role != AccountRole.admin:
        raise HTTPException(status_code=403, detail="No rights.")


def image_url(request: Request, product: models.CatalogProduct) -> Optional[str]:
    """Путь из БД -> абсолютный URL.

    URL собирается из адреса запроса, а не хранится в БД: фронт и backend на разных
    портах, а зашитый в базу абсолютный URL пришлось бы переписывать при смене домена.
    """
    if not product.image_path:
        return None
    return str(request.base_url).rstrip("/") + f"{settings.MEDIA_URL_PATH}/{product.image_path}"


def to_card(
    request: Request,
    product: models.CatalogProduct,
    category: models.ProductCategory,
) -> product_schemas.ProductCard:
    return product_schemas.ProductCard(
        product_id=product.product_id,
        catalog_id=product.id,
        name=product.name,
        category=category.name,
        subcategory=product.subcategory,
        unit=product.unit,
        description=product.description,
        image_url=image_url(request, product),
        nutrition=product.nutrition,
        is_active=product.is_active,
    )


async def _get_product_or_404(db: AsyncSession, product_id: str) -> models.CatalogProduct:
    product = await product_crud.get_product(db=db, product_id=product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found.")
    return product


@router.get("", summary="Список товаров каталога", tags=[TAG_PRODUCTS], responses=RESP_AUTH)
async def list_products(
    request: Request,
    category: Optional[str] = Query(None, description="Фильтр по категории", examples=["Сладкое"]),
    subcategory: Optional[str] = Query(None, description="Фильтр по подкатегории"),
    search: Optional[str] = Query(None, description="Поиск по названию, без учёта регистра"),
    include_inactive: bool = Query(False, alias="includeInactive", description="Показывать и снятые с продажи товары"),
    limit: int = Query(50, ge=1, le=200, description="Размер страницы"),
    offset: int = Query(0, ge=0, description="Смещение"),
    _account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.ProductListResponse:
    """
    Справочник товаров: карточки без остатков.

    **Остатков здесь нет** — карточка одна на сеть, а остаток у каждого даркстора свой.
    Товары с остатками: `GET /account/darkstores/{id}/products`.

    По умолчанию снятые с продажи (`isActive: false`) не показываются.
    """
    rows, total = await product_crud.list_products(
        db=db, category=category, subcategory=subcategory, search=search,
        include_inactive=include_inactive, limit=limit, offset=offset,
    )
    return product_schemas.ProductListResponse(
        total=total, limit=limit, offset=offset,
        items=[to_card(request, product, cat) for product, cat in rows],
    )


@router.get("/categories", summary="Дерево категорий", tags=[TAG_PRODUCTS], responses=RESP_AUTH)
async def list_categories(
    _account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> list[product_schemas.CategoryNode]:
    """
    Категории и подкатегории с количеством товаров — для меню и фильтров витрины.

    Порядок **торговый** (поле `sort_order`), а не алфавитный: «Овощи и фрукты» идут
    первыми, как на витрине. Сортировать на клиенте не нужно.

    Объявлена до `/{product_id}`, иначе путь разобрался бы как товар с артикулом «categories».
    """
    rows = await product_crud.list_categories(db=db)

    tree: dict[str, product_schemas.CategoryNode] = {}
    for category, subcategory, count in rows:
        node = tree.get(category.name)
        if node is None:
            node = product_schemas.CategoryNode(category=category.name, products_count=0, subcategories=[])
            tree[category.name] = node
        node.products_count += count
        node.subcategories.append(
            product_schemas.SubcategoryNode(subcategory=subcategory, products_count=count)
        )
    return list(tree.values())


@router.get(
    "/{product_id}",
    summary="Карточка товара",
    tags=[TAG_PRODUCTS],
    responses={**RESP_AUTH, 404: {"description": "Товар не найден."}},
)
async def get_product(
    product_id: str,
    request: Request,
    _account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.ProductCard:
    """Карточка товара из справочника: описание, КБЖУ, фото. Без остатков."""
    product = await _get_product_or_404(db, product_id)
    category = await product_crud.get_category(db=db, category_id=product.category_id)
    return to_card(request, product, category)


@router.post(
    "",
    summary="Завести товар",
    tags=[TAG_PRODUCTS],
    responses={**RESP_ADMIN, 400: {"description": "Товар с таким штрих-кодом уже есть."}},
)
async def create_product(
    data: product_schemas.ProductCreate,
    request: Request,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.ProductCard:
    """
    Заводит карточку товара. Требуется роль `admin`.

    Категория создаётся автоматически, если такой ещё нет. Остаток задаётся отдельно
    (`PUT /account/darkstores/{id}/products/{productId}`), фото — тоже
    (`POST /products/{productId}/image`).

    - **400:** штрих-код занят.
    """
    require_admin(current_account)
    if await product_crud.get_product(db=db, product_id=data.product_id):
        raise HTTPException(status_code=400, detail="Product already exists.")
    product, category = await product_crud.create_product(db=db, data=data)
    return to_card(request, product, category)


@router.patch(
    "/{product_id}",
    summary="Изменить товар",
    tags=[TAG_PRODUCTS],
    responses={**RESP_ADMIN, 404: {"description": "Товар не найден."}},
)
async def update_product(
    product_id: str,
    data: product_schemas.ProductUpdate,
    request: Request,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.ProductCard:
    """
    Меняет карточку товара — только переданные поля. Требуется роль `admin`.

    `isActive: false` снимает товар с продажи: он пропадает из выдачи витрины, но
    остатки и история продаж по нему сохраняются. Это штатный способ «убрать товар» —
    в отличие от `DELETE`, он обратим.
    """
    require_admin(current_account)
    product = await _get_product_or_404(db, product_id)
    product, category = await product_crud.update_product(db=db, product=product, data=data)
    return to_card(request, product, category)


@router.delete(
    "/{product_id}",
    summary="Удалить товар",
    tags=[TAG_PRODUCTS],
    responses={
        **RESP_ADMIN,
        404: {"description": "Товар не найден."},
        409: {"description": "Товар используется: есть остатки или история продаж."},
    },
)
async def delete_product(
    product_id: str,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> StatusResponse:
    """
    Удаляет карточку товара навсегда. Требуется роль `admin`.

    **409**, если товар лежит на складах или встречается в истории продаж: удаление
    оставило бы записи, ссылающиеся в пустоту, а историю продаж потерять нельзя — на ней
    учится модель. Чтобы убрать такой товар с витрины, используйте `PATCH` с
    `isActive: false`, а из ассортимента конкретного даркстора —
    `DELETE /account/darkstores/{id}/products/{productId}`.

    Файл фото остаётся в хранилище: чистка файлов — отдельная операция.
    """
    require_admin(current_account)
    product = await _get_product_or_404(db, product_id)

    stock_count, history_count = await product_crud.count_usages(db=db, catalog_product_id=product.id)
    if stock_count or history_count:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Product is in use: {stock_count} stock position(s), {history_count} sales record(s). "
                f"Use PATCH with isActive=false to hide it instead."
            ),
        )

    await product_crud.delete_product(db=db, product=product)
    return {"status": "success"}


@router.post(
    "/{product_id}/image",
    summary="Загрузить фото товара",
    tags=[TAG_PRODUCTS],
    responses={
        **RESP_ADMIN,
        404: {"description": "Товар не найден."},
        413: {"description": "Файл больше допустимого размера."},
        415: {"description": "Неподдерживаемый формат файла."},
    },
)
async def upload_product_image(
    product_id: str,
    request: Request,
    file: UploadFile = File(..., description="Фото товара: JPEG, PNG или WebP"),
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.ProductCard:
    """
    Кладёт файл в хранилище и записывает путь к нему в карточку товара.

    Имя файла на диске строится из штрих-кода и MIME-типа; **имя из запроса не
    используется** — иначе загрузка файла с именем `../../main.py` записала бы его за
    пределы хранилища.

    - **413:** файл больше `MEDIA_MAX_IMAGE_BYTES`. - **415:** формат не JPEG/PNG/WebP.
    """
    require_admin(current_account)
    product = await _get_product_or_404(db, product_id)

    if not _SAFE_PRODUCT_ID.match(product_id):
        raise HTTPException(status_code=400, detail="Unsupported product_id for file storage.")
    if file.content_type not in settings.MEDIA_ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type: {file.content_type}. Allowed: JPEG, PNG, WebP.",
        )

    content = await file.read()
    if len(content) > settings.MEDIA_MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail=f"File too large: max {settings.MEDIA_MAX_IMAGE_BYTES} bytes.")

    relative_path = f"products/{product_id}{_EXTENSION_BY_TYPE[file.content_type]}"
    target = Path(settings.MEDIA_ROOT) / relative_path
    await anyio.to_thread.run_sync(lambda: target.parent.mkdir(parents=True, exist_ok=True))
    await anyio.to_thread.run_sync(target.write_bytes, content)

    product = await product_crud.set_image_path(db=db, product=product, image_path=relative_path)
    category = await product_crud.get_category(db=db, category_id=product.category_id)
    return to_card(request, product, category)


@router.delete(
    "/{product_id}/image",
    summary="Убрать фото товара",
    tags=[TAG_PRODUCTS],
    responses={**RESP_ADMIN, 404: {"description": "Товар не найден."}},
)
async def delete_product_image(
    product_id: str,
    request: Request,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.ProductCard:
    """Отвязывает фото от карточки (`imageUrl` станет `null`). Сам файл остаётся в хранилище."""
    require_admin(current_account)
    product = await _get_product_or_404(db, product_id)
    product = await product_crud.set_image_path(db=db, product=product, image_path=None)
    category = await product_crud.get_category(db=db, category_id=product.category_id)
    return to_card(request, product, category)
