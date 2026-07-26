from pydantic import BaseModel, EmailStr, Field, ConfigDict
from datetime import datetime, date as date_type
from typing import Optional
from models import OrderStatus


class DarkStoreRead(BaseModel):
    id: int = Field(..., description="Идентификатор дарктора")
    region: str = Field(..., description="Регион", examples=["Москва"])
    town: str = Field(..., description="Город", examples=["Москва"])
    street: str = Field(..., description="Улица", examples=["Тверская"])
    house: int = Field(..., description="Номер дома", examples=[12])


class DarkStoreCreate(BaseModel):
    region: str = Field(..., description="Регион", examples=["Москва"])
    town: str = Field(..., description="Город", examples=["Москва"])
    street: str = Field(..., description="Улица", examples=["Тверская"])
    house: int = Field(..., description="Номер дома", examples=[12])

class NewProduct(BaseModel):
    """Позиция заказа.

    Товар опознаётся по `product_id` (штрих-код) — это надёжный ключ. `product_name`
    оставлен запасным вариантом для старых интеграций: названия не уникальны и меняются,
    поэтому при наличии штрих-кода используется он.
    """
    product_id: Optional[str] = Field(None, description="Штрих-код товара — основной способ опознать позицию", examples=["4600300098552"])
    product_name: Optional[str] = Field(None, description="Название товара (запасной вариант, если нет штрих-кода)", examples=["Молоко 3.2%"])
    category_name: Optional[str] = Field(None, description="Не используется: категория берётся из карточки товара")
    count: int = Field(..., ge=0, description="Количество проданных единиц", examples=[10])
    price: Optional[float] = Field(None, ge=0, description="Цена продажи; если не указана — берётся текущая цена позиции", examples=[89.9])
    discount: Optional[float] = Field(None, ge=0, le=100, description="Скидка, %; если не указана — берётся текущая", examples=[0.0])

class NewOrder(BaseModel):
    date: Optional[date_type] = Field(None, description="Дата заказа. Если не указана — берётся текущая дата.", examples=["2026-07-14"])
    products: list[NewProduct] = Field(..., description="Список позиций заказа")


class OrderItem(BaseModel):
    """Позиция заказа к сборке: что и сколько собрать приложению даркстора."""
    product_id: Optional[str] = Field(None, description="Штрих-код товара", examples=["4600300098552"])
    product_name: Optional[str] = Field(None, description="Название товара", examples=["Молоко 3.2%"])
    count: int = Field(..., ge=0, description="Сколько единиц собрать", examples=[3])


class CreateOrder(BaseModel):
    """Тело создания заказа в очередь даркстора."""
    products: list[NewProduct] = Field(..., description="Позиции заказа")
    note: Optional[str] = Field(None, description="Комментарий к заказу (адрес, клиент и т.п.)")


class DarkstoreOrderRead(BaseModel):
    """Заказ из очереди даркстора."""
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="ID заказа")
    darkstore_id: int = Field(..., description="ID даркстора")
    status: OrderStatus = Field(..., description="Статус: new / processing / done / cancelled")
    items: list[OrderItem] = Field(..., description="Товары к сборке (айди и количество)")
    note: Optional[str] = Field(None, description="Комментарий к заказу")
    created_at: datetime = Field(..., description="Когда заказ поступил")
    claimed_at: Optional[datetime] = Field(None, description="Когда приложение забрало заказ в работу")
    completed_at: Optional[datetime] = Field(None, description="Когда заказ завершён")


class OrdersNextResponse(BaseModel):
    """Ответ на опрос очереди приложением даркстора."""
    has_new: bool = Field(..., description="Есть ли заказ, взятый в обработку этим ответом")
    pending: int = Field(..., description="Сколько ещё новых заказов осталось в очереди")
    order: Optional[DarkstoreOrderRead] = Field(None, description="Следующий заказ к сборке (или null)")
