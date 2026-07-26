"""Схемы каталога товаров и остатков по дарксторам.

Наружу поля отдаются в **camelCase** (`productId`, `imageUrl`, `inStock`), а не в
snake_case, как в остальном API. Это сделано намеренно: фронтенд уже описал форму товара
в `app/types/dashboard.ts` (`ProductStockItem`) и раньше брал её из мока
`app/mock/catalogProducts.ts`. Совпадение имён позволяет заменить мок на вызов API,
не трогая типы и компоненты витрины.

На вход принимаются оба варианта написания (`populate_by_name=True`).
"""
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    """База: сериализация в camelCase, приём — и camelCase, и snake_case."""
    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel, populate_by_name=True)


class ProductNutrition(CamelModel):
    """КБЖУ товара."""
    kcal: float = Field(..., ge=0, description="Калорийность")
    protein: float = Field(..., ge=0, description="Белки, г")
    fat: float = Field(..., ge=0, description="Жиры, г")
    carbs: float = Field(..., ge=0, description="Углеводы, г")
    per: str = Field(..., description="База расчёта, напр. «100 г» или «100 мл»", examples=["100 г"])


class ProductSales(CamelModel):
    """Продажи товара — считаются из истории `ordered_products`, а не хранятся руками."""
    yesterday: int = Field(..., description="Продано вчера")
    today: int = Field(..., description="Продано сегодня")


class ProductCreate(CamelModel):
    """Тело POST /products — завести карточку товара.

    Остатка и цены здесь нет: они зависят от даркстора и задаются через
    `PUT /account/darkstores/{id}/products/{productId}`. Фото загружается отдельно —
    картинка приходит файлом, а не JSON'ом.
    """
    product_id: str = Field(..., min_length=1, max_length=64, description="Штрих-код (строка: ведущие нули значимы)", examples=["4600300098552"])
    name: str = Field(..., min_length=1, description="Название товара", examples=["Шоколад Алёнка молочный"])
    category: str = Field(..., min_length=1, description="Категория; если новой нет — будет создана", examples=["Сладкое"])
    subcategory: str = Field(..., min_length=1, description="Подкатегория", examples=["Шоколад и конфеты"])
    unit: str = Field("шт", description="Единица измерения", examples=["шт"])
    description: Optional[str] = Field(None, description="Описание для карточки")
    nutrition: Optional[ProductNutrition] = Field(None, description="КБЖУ")


class ProductUpdate(CamelModel):
    """Тело PATCH /products/{productId} — меняются только переданные поля."""
    name: Optional[str] = Field(None, min_length=1, description="Название товара")
    category: Optional[str] = Field(None, min_length=1, description="Категория")
    subcategory: Optional[str] = Field(None, min_length=1, description="Подкатегория")
    unit: Optional[str] = Field(None, description="Единица измерения")
    description: Optional[str] = Field(None, description="Описание")
    nutrition: Optional[ProductNutrition] = Field(None, description="КБЖУ")
    is_active: Optional[bool] = Field(None, description="false — снять с продажи (из выдачи витрины исчезнет)")


class ProductCard(CamelModel):
    """Карточка товара из справочника — без остатков (они у каждого даркстора свои)."""
    product_id: str = Field(..., description="Штрих-код товара")
    catalog_id: int = Field(..., description="Числовой id товара — он же `product_id` в задачах ML-воркера")
    name: str
    category: str
    subcategory: str
    unit: str
    description: Optional[str] = None
    image_url: Optional[str] = Field(None, description="Абсолютный URL фото")
    nutrition: Optional[ProductNutrition] = None
    is_active: bool = Field(True, description="Товар в продаже")


class ProductListResponse(CamelModel):
    """Постраничный список карточек каталога."""
    total: int = Field(..., description="Всего товаров под фильтром")
    limit: int
    offset: int
    items: list[ProductCard]


class StockWrite(CamelModel):
    """Тело PUT — выставить позицию ассортимента целиком (создаёт или заменяет)."""
    quantity: int = Field(..., ge=0, description="Остаток на складе")
    price: float = Field(..., ge=0, description="Цена за единицу")
    discount: float = Field(0.0, ge=0, le=100, description="Скидка, %")
    demand_per_hour: float = Field(0.0, ge=0, description="Средний расход единиц в час")


class StockPatch(CamelModel):
    """Тело PATCH — частичное изменение позиции.

    `quantity` — выставить точное значение (инвентаризация).
    `quantityDelta` — сдвинуть: `+10` приёмка, `-3` списание.
    Оба сразу передавать нельзя — непонятно, какое из них главнее.
    """
    quantity: Optional[int] = Field(None, ge=0, description="Точный остаток")
    quantity_delta: Optional[int] = Field(None, description="Изменение остатка: +приход / −расход")
    price: Optional[float] = Field(None, ge=0, description="Цена за единицу")
    discount: Optional[float] = Field(None, ge=0, le=100, description="Скидка, %")
    demand_per_hour: Optional[float] = Field(None, ge=0, description="Средний расход единиц в час")

    @model_validator(mode="after")
    def _one_quantity_source(self):
        if self.quantity is not None and self.quantity_delta is not None:
            raise ValueError("Укажите либо quantity (точное значение), либо quantityDelta (сдвиг), но не оба.")
        return self


class StockItem(CamelModel):
    """Позиция ассортимента: карточка товара + остаток этого даркстора.

    Имена полей совпадают с `ProductStockItem` фронтенда (`inStock`, `demandPerHour`),
    поэтому витрина работает с этим ответом без переделки типов.
    """
    product_id: str = Field(..., description="Штрих-код товара")
    catalog_id: int = Field(..., description="Числовой id товара (он же product_id в ML)")
    name: str
    category: str
    subcategory: str
    unit: str
    in_stock: int = Field(..., description="Остаток на этом дарксторе")
    demand_per_hour: float = Field(..., description="Средний расход единиц в час")
    price: float
    discount: float
    description: Optional[str] = None
    image_url: Optional[str] = None
    nutrition: Optional[ProductNutrition] = None
    sales: Optional[ProductSales] = Field(None, description="Продажи вчера/сегодня из истории заказов")


class StockListResponse(CamelModel):
    """Постраничный ассортимент даркстора."""
    total: int
    limit: int
    offset: int
    items: list[StockItem]


class SubcategoryNode(CamelModel):
    subcategory: str
    products_count: int = Field(..., description="Товаров в подкатегории")


class CategoryNode(CamelModel):
    """Категория с подкатегориями. Порядок — торговый (`sort_order`), не алфавитный."""
    category: str
    products_count: int = Field(..., description="Товаров в категории")
    subcategories: list[SubcategoryNode] = Field(default_factory=list)
