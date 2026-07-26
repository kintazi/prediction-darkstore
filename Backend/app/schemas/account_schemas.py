from pydantic import BaseModel, EmailStr, Field
from datetime import datetime
from typing import Optional
from schemas.common import Password


class AccountLogin(BaseModel):
    username: str = Field(..., description="Логин сотрудника", examples=["ivanov"])
    password: Password = Field(..., description="Пароль (до 72 байт UTF-8)", examples=["strong-password"])


class AccountRead(BaseModel):
    id: int = Field(..., description="Идентификатор аккаунта")
    username: str = Field(..., description="Логин")
    role: str = Field(..., description="Роль: `user` или `admin`")
    is_banned: bool = Field(..., description="Заблокирован ли аккаунт")
    created_at: datetime = Field(..., description="Дата и время создания")


class ChangePass(BaseModel):
    password: Password = Field(..., description="Текущий пароль (для подтверждения)", examples=["old-password"])
    new_password: Password = Field(..., description="Новый пароль (до 72 байт UTF-8)", examples=["new-password"])


class AccountId(BaseModel):
    id: int = Field(..., description="ID аккаунта сотрудника", examples=[1])
