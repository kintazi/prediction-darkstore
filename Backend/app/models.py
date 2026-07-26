from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Mapped, mapped_column
from datetime import datetime, date
from sqlalchemy import String, Boolean, DateTime, func, Date, Float, JSON, UniqueConstraint, Index
from sqlalchemy import Integer
from sqlalchemy import Enum
from typing import Optional, Any
import enum

Base = declarative_base()

class AccountRole(str, enum.Enum):
    admin = "admin"
    user = "user"

class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String, unique=True, index=True)
    hashed_password: Mapped[str]
    role: Mapped[AccountRole] = mapped_column(Enum(AccountRole), default=AccountRole.user)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class DarkStoreBinding(Base):
    __tablename__ = "darkstore_bindings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    account_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    darkstore_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

class DarkStore(Base):
    __tablename__ = "darkstores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    region: Mapped[str] = mapped_column(String, index=True)
    town: Mapped[str] = mapped_column(String)
    street: Mapped[str] = mapped_column(String)
    house: Mapped[int] = mapped_column(Integer)

class OrderedProduct(Base):
    """История продаж по дням — обучающая выборка для ML.

    `product_id` и `category_id` здесь — числовые `catalog_products.id` и
    `product_categories.id`, а не штрих-код: контракт с ML-воркером требует целых чисел,
    а штрих-код это строка с значащими ведущими нулями.
    """
    __tablename__ = "ordered_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    darkstore_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    category_id: Mapped[int] = mapped_column(Integer, nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    balance: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    discount: Mapped[float] = mapped_column(Float, nullable=False)
    sell_count: Mapped[int] = mapped_column(Integer, nullable=False)


class ProductCategory(Base):
    """Категория товаров.

    Отдельная таблица, а не строка в карточке товара, по двум причинам: ML-контракт требует
    числовой `category_id`, и переименование категории не должно означать обход всех товаров.
    `sort_order` задаёт порядок вывода на витрине (алфавитный порядок для торговых
    категорий бессмысленен: «Овощи и фрукты» должны идти первыми, а не «Бакалея»).
    """
    __tablename__ = "product_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1000)


class CatalogProduct(Base):
    """Карточка товара: название, категория, описание, фото, КБЖУ.

    **Остатков здесь нет** — они зависят от даркстора и живут в `darkstore_stock`.
    Карточка одна на всю сеть, остаток у каждого даркстора свой.

    Два идентификатора, и это намеренно:
      * `id` — числовой суррогатный ключ. Его и только его видит ML-воркер (контракт
        требует `product_id: int`), он же пишется в историю `ordered_products`.
      * `product_id` — штрих-код, строка. Ключ для API и человека. Строка, потому что
        ведущие нули значимы: '054881015677' и '54881015677' — разные товары.

    `image_path` — путь относительно `MEDIA_ROOT` (напр. `products/4600300098552.jpg`),
    а не URL: файл лежит в файловом хранилище, в БД только ссылка. Абсолютный URL
    собирается на отдаче, чтобы переезд домена не требовал миграции данных.
    """
    __tablename__ = "catalog_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    product_id: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    category_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    subcategory: Mapped[str] = mapped_column(String, nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    image_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    unit: Mapped[str] = mapped_column(String, nullable=False, default="шт")
    nutrition: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DarkstoreStock(Base):
    """Позиция ассортимента конкретного даркстора: сколько есть, почём.

    Заменила прежнюю таблицу `products`. Одна строка = один товар на одном дарксторе;
    пары (darkstore_id, catalog_product_id) уникальны — иначе один товар мог бы получить
    два разных остатка и было бы неясно, какой настоящий.

    Цена и скидка тоже здесь, а не в карточке: один и тот же товар в разных городах
    стоит по-разному.
    """
    __tablename__ = "darkstore_stock"
    __table_args__ = (UniqueConstraint("darkstore_id", "catalog_product_id", name="uq_stock_darkstore_product"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    darkstore_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    catalog_product_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    discount: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    demand_per_hour: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class FeatureMart(Base):
    """Витрина признаков модели спроса (перенесённый в БД `merge_table_features.csv`).

    Раньше эта витрина жила у ml-воркера огромным CSV (~46 млн строк, 67 признаковых
    колонок) и читалась с диска на каждую задачу. Теперь она хранится здесь, а backend
    при сборке задачи сам достаёт нужные строки и кладёт их в payload — воркеру больше
    не нужен ни CSV, ни доступ к файловой системе с данными.

    Одна строка = признаки одного товара (`item_id`) в одном магазине (`store_id`) за
    один календарный день (`date`). Идентификаторы здесь — это ID **витрины модели**
    (те, что в `ML_STORE_ID_MAP` / `ML_ITEM_ID_MAP`), строки, а не наши `catalog_products.id`.

    Все 67 колонок исходной строки (включая сам таргет `sales`, календарные и лаговые
    признаки) складываются как есть в `data` (JSON): их состав задаётся `features.json`
    модели и может меняться без миграции схемы. `store_id` / `item_id` / `date` вынесены
    в отдельные проиндексированные колонки — по ним backend выбирает строки на нужные даты.
    """
    __tablename__ = "ml_feature_mart"
    __table_args__ = (
        Index("ix_feature_mart_store_date", "store_id", "date"),
        Index("ix_feature_mart_store_item_date", "store_id", "item_id", "date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    store_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    item_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    sales: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    data: Mapped[Any] = mapped_column(JSON, nullable=False)


class OrderStatus(str, enum.Enum):
    new = "new"              # заказ создан, ждёт, пока приложение даркстора его заберёт
    processing = "processing"  # приложение забрало заказ и собирает его
    done = "done"            # заказ собран (списаны остатки, записана продажа)
    cancelled = "cancelled"  # заказ отменён


class DarkstoreOrder(Base):
    """Заказ на сборку в дарксторе — элемент очереди для приложения даркстора.

    Клиентский заказ кладётся сюда со статусом `new` (создаёт его владелец/сотрудник
    даркстора, наружу клиенту доступ не даётся). Приложение даркстора постоянно опрашивает
    очередь, забирает следующий новый заказ (`GET .../orders/next` → `processing`), собирает
    его по списку товаров и закрывает (`.../complete` → `done`). Модель повторяет pull-подход
    очереди ML-задач (`MLAnalysis`).

    `items` — JSON-список позиций к сборке: `[{"product_id": "<штрих-код>",
    "product_name": "...", "count": N}]`. При закрытии заказа по этому списку регистрируется
    продажа (списываются остатки, копится `sell_count`), т.е. заказ питает и историю для ML.
    """
    __tablename__ = "darkstore_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    darkstore_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus), default=OrderStatus.new, nullable=False, index=True
    )
    items: Mapped[Any] = mapped_column(JSON, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AnalysisStatus(str, enum.Enum):
    pending = "pending"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class MLAnalysis(Base):
    """Задача на прогноз спроса даркстора — элемент очереди для ML-воркеров.

    Воркеры сами забирают задачи pull-запросом `GET /internal/ml/tasks/next` (первая
    свободная помечается `processing`), считают и присылают результат на
    `POST /internal/ml/tasks/{analysis_id}/result`.

    `result` — JSON с рекомендациями воркера (сколько чего закупить) и разобранными
    внешними факторами.
    """
    __tablename__ = "ml_analyses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    darkstore_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    requested_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    target_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[AnalysisStatus] = mapped_column(Enum(AnalysisStatus), default=AnalysisStatus.pending, nullable=False, index=True)
    result: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
