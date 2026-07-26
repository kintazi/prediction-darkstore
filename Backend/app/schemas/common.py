from typing import Annotated, Literal
from pydantic import AfterValidator, BaseModel, Field

BCRYPT_MAX_PASSWORD_BYTES = 72


def _validate_password(value: str) -> str:
    if not value:
        raise ValueError("Пароль не может быть пустым.")
    if len(value.encode("utf-8")) > BCRYPT_MAX_PASSWORD_BYTES:
        raise ValueError(
            f"Пароль слишком длинный: максимум {BCRYPT_MAX_PASSWORD_BYTES} байт (UTF-8)."
        )
    return value


Password = Annotated[str, AfterValidator(_validate_password)]


class StatusResponse(BaseModel):
    """Типовой ответ операций, не возвращающих данные.

    `success` — операция выполнена. `error` — операция не применилась (например,
    привязка уже существовала или её не было), при этом HTTP-код остаётся `200`.
    """
    status: Literal["success", "error"] = Field(
        ..., description="Итог операции", examples=["success"]
    )


class LoginResponse(BaseModel):
    """Ответ на вход. Дополнительно сервер ставит httpOnly-cookie `access_token`."""
    status: Literal["success"] = Field(..., description="Всегда `success` при коде 200", examples=["success"])
