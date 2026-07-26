from pydantic import BaseModel, EmailStr, Field
from datetime import datetime
from typing import Optional
from schemas.common import Password


class AccountCreate(BaseModel):
    username: str = Field(..., description="Логин нового сотрудника (должен быть уникальным)", examples=["ivanov"])
    password: Password = Field(..., description="Пароль (до 72 байт UTF-8)", examples=["strong-password"])


class ChangePass(BaseModel):
    password: Password = Field(..., description="Новый пароль сотрудника (до 72 байт UTF-8)", examples=["new-password"])
