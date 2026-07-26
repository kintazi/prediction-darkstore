from fastapi import APIRouter, Response, Request, HTTPException, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import date
from models import AccountRole, OrderStatus
from crud import account_crud, darkstore_crud, ml_crud, product_crud, stock_crud, order_crud
from services import jwt_service
from services.get_current_account import get_current_account_dep
from utils.database import get_db
from utils import bcrypt_util
from typing import Optional
from schemas import admin_schemas, darkstore_schemas, account_schemas, ml_schemas, product_schemas
from schemas.common import StatusResponse
from routers.products import image_url as product_image_url

router = APIRouter(prefix="/account")

TAG_PROFILE = "Профиль"
TAG_DARKSTORES = "Мои дарксторы"

RESP_AUTH = {401: {"description": "Не аутентифицирован — нет или недействительна cookie `access_token`."}}
RESP_BINDING = {**RESP_AUTH, 403: {"description": "Даркстор не привязан к текущему сотруднику."}}


@router.get(
    "/",
    summary="Мой профиль",
    tags=[TAG_PROFILE],
    responses=RESP_AUTH,
)
async def get_accounts(current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> Optional[account_schemas.AccountRead]:
    """
    Возвращает данные текущего аутентифицированного аккаунта (кто я).

    **Зачем:** фронтенду — узнать логин, роль и статус блокировки после входа.
    """
    return current_account

@router.patch(
    "/change-pass",
    summary="Сменить свой пароль",
    tags=[TAG_PROFILE],
    responses={**RESP_AUTH, 404: {"description": "Аккаунт не найден."}},
)
async def change_password(data: account_schemas.ChangePass, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Меняет пароль текущего пользователя.

    В отличие от админской смены, здесь требуется подтвердить **текущий** пароль.
    **Тело:** `password` — текущий пароль, `new_password` — новый. Неверный текущий → `401`.
    """
    if not bcrypt_util.compare_password(current_account.hashed_password, data.password):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if await account_crud.change_password(db=db, account_id=current_account.id, new_password=data.new_password):
        return {"status": "success"}
    raise HTTPException(status_code=404, detail="User not found.")


@router.get(
    "/darkstores",
    summary="Мои дарксторы",
    tags=[TAG_DARKSTORES],
    responses=RESP_AUTH,
)
async def get_darkstores_of_account(current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> list[darkstore_schemas.DarkStoreRead]:
    """
    Возвращает дарксторы, привязанные к текущему сотруднику.

    **Зачем:** главный экран сотрудника — точки, за которые он отвечает.
    """
    return await account_crud.get_darkstores_of_account(db=db, account_id=current_account.id)

@router.get(
    "/darkstores/analytics",
    summary="🚧 Аналитика по моим дарксторам (в разработке)",
    tags=[TAG_DARKSTORES],
    responses=RESP_AUTH,
)
async def get_analytics_of_darkstores_of_account(current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> None:
    """
    🚧 **Заглушка.** Сводная аналитика по дарксторам текущего сотрудника. Возвращает `null`.
    """
    return None

@router.get(
    "/darkstores/{darkstore_id}",
    summary="Мой даркстор по ID",
    tags=[TAG_DARKSTORES],
    responses={**RESP_AUTH, 404: {"description": "Даркстор не привязан к текущему сотруднику."}},
)
async def get_darkstore_by_id(darkstore_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> Optional[darkstore_schemas.DarkStoreRead]:
    """
    Возвращает данные даркстора, **если он привязан** к текущему сотруднику.

    Если привязки нет — `404` (сотрудник не видит чужие дарксторы).
    """
    darkstore_binding = await darkstore_crud.get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=current_account.id)
    if darkstore_binding:
        return await darkstore_crud.get_darkstore_by_id(db=db, darkstore_id=darkstore_binding.darkstore_id)
    raise HTTPException(status_code=404, detail="DarkStore binding not found")

@router.post(
    "/darkstores/{darkstore_id}/analysis",
    summary="Запустить анализ даркстора",
    tags=[TAG_DARKSTORES],
    responses=RESP_BINDING,
)
async def run_analysis_of_darkstore_by_id(
    darkstore_id: int,
    target_date: Optional[date] = Query(
        None,
        description=(
            "Считать расход товаров ровно за этот день (`ГГГГ-ММ-ДД`), а не за горизонт в "
            "несколько дней. Если не указан — прогноз на ML_FORECAST_HORIZON_DAYS дней начиная с завтра."
        ),
        examples=["2016-05-22"],
    ),
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> ml_schemas.MLAnalysisRead:
    """
    Ставит задачу на анализ даркстора в очередь (`status = pending`).

    Расчёт выполняют внешние ML-воркеры: они сами забирают задачи из очереди, считают
    прогноз спроса и присылают результат. Готовый результат забирайте через
    `GET /account/darkstores/{darkstore_id}/analysis` (статус станет `completed`).

    **Прогноз на один конкретный день.** Передайте `target_date` — воркер посчитает расход
    товаров ровно за эту дату (горизонт = 1 день), а не за период. В рекомендациях
    `predicted_demand` будет спросом за этот день. Дата должна присутствовать в витрине
    модели, иначе задача завершится со статусом `failed` и текстом, какие даты доступны —
    подменять её другим днём воркер не станет.

    - **403:** даркстор не привязан к текущему сотруднику.
    """
    if not await darkstore_crud.get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=current_account.id):
        raise HTTPException(status_code=403, detail="No rights.")
    return await ml_crud.create_analysis(
        db=db, darkstore_id=darkstore_id, requested_by=current_account.id, target_date=target_date,
    )

@router.get(
    "/darkstores/{darkstore_id}/analysis",
    summary="Результат последнего анализа даркстора",
    tags=[TAG_DARKSTORES],
    responses={**RESP_BINDING, 404: {"description": "По даркстору ещё не запускался анализ."}},
)
async def get_analysis_of_darkstore_by_id(darkstore_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> ml_schemas.MLAnalysisRead:
    """
    Возвращает последний анализ по даркстору: статус и (если готов) рекомендации по закупке
    в поле `result` вместе с разобранными внешними факторами.

    - **403:** даркстор не привязан к текущему сотруднику.
    - **404:** по даркстору ещё не запускался анализ.
    """
    if not await darkstore_crud.get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=current_account.id):
        raise HTTPException(status_code=403, detail="No rights.")
    analysis = await ml_crud.get_latest_analysis_by_darkstore(db=db, darkstore_id=darkstore_id)
    if not analysis:
        raise HTTPException(status_code=404, detail="No analysis found for this darkstore.")
    return analysis

@router.get(
    "/darkstores/{darkstore_id}/analytics",
    summary="🚧 Аналитика даркстора (в разработке)",
    tags=[TAG_DARKSTORES],
    responses=RESP_BINDING,
)
async def get_analytics_of_darkstore_by_id(darkstore_id: int, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> None:
    """
    🚧 **Заглушка.** Аналитика по одному даркстору. Логика пока не реализована.
    """
    if not await darkstore_crud.get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=current_account.id):
        raise HTTPException(status_code=403, detail="No rights.")


async def _require_binding(db: AsyncSession, darkstore_id: int, account_id: int) -> None:
    if not await darkstore_crud.get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=account_id):
        raise HTTPException(status_code=403, detail="No rights.")


def _to_stock_item(
    request: Request,
    position,
    product,
    category,
    sales: Optional[dict] = None,
) -> product_schemas.StockItem:
    return product_schemas.StockItem(
        product_id=product.product_id,
        catalog_id=product.id,
        name=product.name,
        category=category.name,
        subcategory=product.subcategory,
        unit=product.unit,
        in_stock=position.quantity,
        demand_per_hour=position.demand_per_hour,
        price=position.price,
        discount=position.discount,
        description=product.description,
        image_url=product_image_url(request, product),
        nutrition=product.nutrition,
        sales=product_schemas.ProductSales(**sales) if sales else None,
    )


async def _load_position(db: AsyncSession, darkstore_id: int, product_id: str):
    """Позиция ассортимента по штрих-коду: (позиция, товар, категория).

    404 разделены намеренно: «нет такого товара в справочнике» и «товар есть, но его нет
    в ассортименте этого даркстора» — разные ситуации, и по сообщению видно, какая.
    """
    product = await product_crud.get_product(db=db, product_id=product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found in catalog.")
    row = await stock_crud.get_assortment_row(db=db, darkstore_id=darkstore_id, catalog_product_id=product.id)
    if not row:
        raise HTTPException(status_code=404, detail="Product is not in this darkstore's assortment.")
    return row


@router.get(
    "/darkstores/{darkstore_id}/products",
    summary="Ассортимент даркстора с остатками",
    tags=[TAG_DARKSTORES],
    responses=RESP_BINDING,
)
async def list_darkstore_products(
    darkstore_id: int,
    request: Request,
    category: Optional[str] = Query(None, description="Фильтр по категории"),
    search: Optional[str] = Query(None, description="Поиск по названию"),
    limit: int = Query(50, ge=1, le=200, description="Размер страницы"),
    offset: int = Query(0, ge=0, description="Смещение"),
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.StockListResponse:
    """
    Товары этого даркстора: карточка + **его** остаток, цена и скидка.

    Это основная ручка витрины: в отличие от `GET /products` (справочник, одна карточка на
    сеть) здесь количества относятся к конкретному дарктору.

    `sales` (вчера/сегодня) считается из реальной истории заказов; если продаж не было —
    приходят нули.

    - **403:** даркстор не привязан к текущему сотруднику.
    """
    await _require_binding(db, darkstore_id, current_account.id)

    rows, total = await stock_crud.list_assortment(
        db=db, darkstore_id=darkstore_id, category=category, search=search, limit=limit, offset=offset,
    )
    sales = await stock_crud.sales_by_product(db=db, darkstore_id=darkstore_id, today=date.today())

    return product_schemas.StockListResponse(
        total=total, limit=limit, offset=offset,
        items=[
            _to_stock_item(
                request, position, product, category,
                sales.get(product.id, {"yesterday": 0, "today": 0}),
            )
            for position, product, category in rows
        ],
    )


@router.put(
    "/darkstores/{darkstore_id}/products/{product_id}",
    summary="Добавить товар в даркстор / выставить остаток",
    tags=[TAG_DARKSTORES],
    responses={**RESP_BINDING, 404: {"description": "Товара нет в справочнике."}},
)
async def put_darkstore_product(
    darkstore_id: int,
    product_id: str,
    data: product_schemas.StockWrite,
    request: Request,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.StockItem:
    """
    Ставит товар в ассортимент даркстора с указанными остатком, ценой и скидкой.
    Если позиция уже была — значения заменяются целиком.

    Метод `PUT`, а не `POST`, потому что операция идемпотентна: повторный вызов с теми же
    значениями даёт тот же результат, а не второй остаток по тому же товару.

    Товар должен существовать в справочнике (`POST /products`).

    - **404:** такого штрих-кода нет в каталоге.
    """
    await _require_binding(db, darkstore_id, current_account.id)

    product = await product_crud.get_product(db=db, product_id=product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found in catalog.")

    position = await stock_crud.upsert_position(
        db=db, darkstore_id=darkstore_id, catalog_product_id=product.id,
        quantity=data.quantity, price=data.price, discount=data.discount,
        demand_per_hour=data.demand_per_hour,
    )
    category = await product_crud.get_category(db=db, category_id=product.category_id)
    return _to_stock_item(request, position, product, category)


@router.patch(
    "/darkstores/{darkstore_id}/products/{product_id}",
    summary="Изменить остаток / цену товара",
    tags=[TAG_DARKSTORES],
    responses={**RESP_BINDING, 404: {"description": "Товара нет в справочнике или в ассортименте."}},
)
async def patch_darkstore_product(
    darkstore_id: int,
    product_id: str,
    data: product_schemas.StockPatch,
    request: Request,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> product_schemas.StockItem:
    """
    Меняет только переданные поля позиции.

    Два способа задать количество:
    - `quantity` — выставить точное значение (инвентаризация);
    - `quantityDelta` — сдвинуть: `+10` приёмка, `-3` списание.

    Передать оба сразу нельзя — ответ `422`. Остаток не уходит в минус: при списании
    больше имеющегося получится `0`.

    - **404:** товара нет в справочнике либо он не заведён в этом дарксторе (см. `PUT`).
    """
    await _require_binding(db, darkstore_id, current_account.id)

    position, product, category = await _load_position(db, darkstore_id, product_id)
    position = await stock_crud.patch_position(
        db=db, position=position,
        quantity=data.quantity, quantity_delta=data.quantity_delta,
        price=data.price, discount=data.discount, demand_per_hour=data.demand_per_hour,
    )
    return _to_stock_item(request, position, product, category)


@router.delete(
    "/darkstores/{darkstore_id}/products/{product_id}",
    summary="Убрать товар из даркстора",
    tags=[TAG_DARKSTORES],
    responses={**RESP_BINDING, 404: {"description": "Товара нет в справочнике или в ассортименте."}},
)
async def delete_darkstore_product(
    darkstore_id: int,
    product_id: str,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> StatusResponse:
    """
    Убирает товар из ассортимента этого даркстора.

    Карточка товара в справочнике и история продаж по нему сохраняются — удаляется только
    связь «этот товар лежит на этом дарксторе».
    """
    await _require_binding(db, darkstore_id, current_account.id)
    position, _product, _category = await _load_position(db, darkstore_id, product_id)
    await stock_crud.delete_position(db=db, position=position)
    return {"status": "success"}


@router.post(
    "/darkstores/{darkstore_id}/new-order",
    summary="Создать заказ на даркстор",
    tags=[TAG_DARKSTORES],
    responses=RESP_BINDING,
)
async def send_order_to_darkstore_by_id(darkstore_id: int, data: darkstore_schemas.NewOrder, current_account=Depends(get_current_account_dep(type="access_token")), db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """
    Регистрирует продажи (заказ) по даркстору, привязанному к текущему сотруднику.

    Для каждой позиции обновляет остаток товара (`balance`), цену и скидку, а также
    накапливает количество продаж (`sell_count`) по дате заказа. Позиции с неизвестным
    названием товара пропускаются.

    - **Тело:** `date` (необязательно, по умолчанию — сегодня) и `products` — список позиций.
    - **Ответ:** `{ "status": "success" }`.
    - **403:** даркстор не привязан к текущему сотруднику.
    """
    if not await darkstore_crud.get_darkstore_binding(db=db, darkstore_id=darkstore_id, account_id=current_account.id):
        raise HTTPException(status_code=403, detail="No rights.")
    if await darkstore_crud.add_order(db=db, darkstore_id=darkstore_id, data=data):
        return {"status": "success"}
    return {"status": "error"}


TAG_ORDERS = "Заказы даркстора"


async def _build_order_items(
    db: AsyncSession, products: list[darkstore_schemas.NewProduct]
) -> list[dict]:
    """Приводит позиции заказа к списку {product_id, product_name, count} для сборки.

    Если пришёл штрих-код — подтягивает название из справочника (чтобы сборщику было видно,
    что нести). Позиция не отбрасывается, даже если товара нет в каталоге: собирать всё равно
    надо по тому, что прислали.
    """
    items: list[dict] = []
    for p in products:
        barcode = p.product_id
        name = p.product_name
        if barcode:
            product = await product_crud.get_product(db=db, product_id=barcode)
            if product:
                barcode = product.product_id
                name = product.name
        items.append({"product_id": barcode, "product_name": name, "count": p.count})
    return items


@router.post(
    "/darkstores/{darkstore_id}/orders",
    summary="Создать заказ в очередь даркстора",
    tags=[TAG_ORDERS],
    responses=RESP_BINDING,
)
async def create_darkstore_order(
    darkstore_id: int,
    data: darkstore_schemas.CreateOrder,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> darkstore_schemas.DarkstoreOrderRead:
    """
    Кладёт клиентский заказ в очередь даркстора (`status = new`).

    Заказ не даётся клиенту напрямую — его создаёт сотрудник/владелец даркстора (авторизация
    по cookie). Дальше заказ забирает **приложение даркстора** через `GET .../orders/next`,
    собирает и закрывает через `.../complete`.

    - **Тело:** `products` — позиции (штрих-код и количество), `note` — комментарий.
    - **403:** даркстор не привязан к текущему сотруднику.
    """
    await _require_binding(db, darkstore_id, current_account.id)
    items = await _build_order_items(db, data.products)
    order = await order_crud.create_order(
        db=db, darkstore_id=darkstore_id, items=items, note=data.note,
        created_by=current_account.id,
    )
    return order


@router.get(
    "/darkstores/{darkstore_id}/orders",
    summary="Список заказов даркстора",
    tags=[TAG_ORDERS],
    responses=RESP_BINDING,
)
async def list_darkstore_orders(
    darkstore_id: int,
    status: Optional[OrderStatus] = Query(None, description="Фильтр по статусу: new / processing / done / cancelled"),
    limit: int = Query(50, ge=1, le=200, description="Размер страницы"),
    offset: int = Query(0, ge=0, description="Смещение"),
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> list[darkstore_schemas.DarkstoreOrderRead]:
    """
    Возвращает заказы даркстора по порядку поступления (очередь). Можно отфильтровать по
    статусу — например `?status=new` для ещё не собранных.

    - **403:** даркстор не привязан к текущему сотруднику.
    """
    await _require_binding(db, darkstore_id, current_account.id)
    orders, _total = await order_crud.list_orders(
        db=db, darkstore_id=darkstore_id, status=status, limit=limit, offset=offset,
    )
    return orders


@router.get(
    "/darkstores/{darkstore_id}/orders/next",
    summary="Забрать следующий заказ на сборку (для приложения даркстора)",
    tags=[TAG_ORDERS],
    responses=RESP_BINDING,
)
async def claim_next_darkstore_order(
    darkstore_id: int,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> darkstore_schemas.OrdersNextResponse:
    """
    **Ручка опроса для приложения даркстора.** Приложение вызывает её в цикле:

    - есть новый заказ → он атомарно берётся в работу (`status = processing`) и возвращается
      в поле `order` вместе с товарами к сборке (`items`: айди и количество); `has_new = true`;
    - новых нет → `has_new = false`, `order = null`.

    `pending` — сколько ещё новых заказов осталось после этого. Собрав заказ, приложение
    закрывает его через `POST .../orders/{order_id}/complete` и запрашивает следующий.

    - **403:** даркстор не привязан к текущему сотруднику.
    """
    await _require_binding(db, darkstore_id, current_account.id)
    order = await order_crud.claim_next_order(db=db, darkstore_id=darkstore_id)
    pending = await order_crud.count_pending(db=db, darkstore_id=darkstore_id)
    return darkstore_schemas.OrdersNextResponse(
        has_new=order is not None, pending=pending, order=order,
    )


@router.post(
    "/darkstores/{darkstore_id}/orders/{order_id}/complete",
    summary="Завершить заказ (собран)",
    tags=[TAG_ORDERS],
    responses={**RESP_BINDING, 404: {"description": "Заказ не найден в этом дарксторе."}},
)
async def complete_darkstore_order(
    darkstore_id: int,
    order_id: int,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> darkstore_schemas.DarkstoreOrderRead:
    """
    Отмечает заказ собранным (`status = done`) и **регистрирует продажу**: по позициям заказа
    списываются остатки и копится `sell_count` (эти же данные питают историю для ML).

    Вызывается приложением даркстора после сборки заказа, взятого через `.../orders/next`.

    - **404:** заказа с таким id в этом дарксторе нет.
    """
    await _require_binding(db, darkstore_id, current_account.id)
    order = await order_crud.get_order(db=db, order_id=order_id)
    if not order or order.darkstore_id != darkstore_id:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.status == OrderStatus.done:
        return order

    sale = darkstore_schemas.NewOrder(
        products=[
            darkstore_schemas.NewProduct(
                product_id=item.get("product_id"),
                product_name=item.get("product_name"),
                count=int(item.get("count", 0)),
            )
            for item in (order.items or [])
        ]
    )
    await darkstore_crud.add_order(db=db, darkstore_id=darkstore_id, data=sale)
    return await order_crud.set_status(db=db, order=order, status=OrderStatus.done, completed=True)


@router.post(
    "/darkstores/{darkstore_id}/orders/{order_id}/cancel",
    summary="Отменить заказ",
    tags=[TAG_ORDERS],
    responses={**RESP_BINDING, 404: {"description": "Заказ не найден в этом дарксторе."}},
)
async def cancel_darkstore_order(
    darkstore_id: int,
    order_id: int,
    current_account=Depends(get_current_account_dep(type="access_token")),
    db: AsyncSession = Depends(get_db),
) -> darkstore_schemas.DarkstoreOrderRead:
    """
    Отменяет заказ (`status = cancelled`). Остатки не списываются, продажа не регистрируется.

    - **404:** заказа с таким id в этом дарксторе нет.
    """
    await _require_binding(db, darkstore_id, current_account.id)
    order = await order_crud.get_order(db=db, order_id=order_id)
    if not order or order.darkstore_id != darkstore_id:
        raise HTTPException(status_code=404, detail="Order not found.")
    return await order_crud.set_status(db=db, order=order, status=OrderStatus.cancelled)
