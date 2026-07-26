from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func, delete
import models
from utils.bcrypt_util import hash_password
from typing import Optional
from datetime import datetime, date, timezone

async def get_account_by_username(db: AsyncSession, username: str) -> Optional[models.Account]:
    res = await db.execute(
        select(models.Account).where(func.lower(models.Account.username) == username.lower())
    )
    return res.scalar_one_or_none()

async def get_account_by_id(db: AsyncSession, account_id: int) -> Optional[models.Account]:
    res = await db.execute(select(models.Account).where(models.Account.id == account_id))
    return res.scalar_one_or_none()

async def get_all_accounts(db: AsyncSession) -> list[models.Account]:
    result = await db.execute(select(models.Account))
    return result.scalars().all()

async def get_darkstores_of_account(db: AsyncSession, account_id: int) -> list[models.DarkStore]:
    result = await db.execute(
        select(models.DarkStore)
        .join(models.DarkStoreBinding, models.DarkStoreBinding.darkstore_id == models.DarkStore.id)
        .where(models.DarkStoreBinding.account_id == account_id)
    )
    return result.scalars().all()

async def create_account(db: AsyncSession, username: str, password: str, role: models.AccountRole = models.AccountRole.user) -> models.Account:
    account = models.Account(
        username=username,
        hashed_password=hash_password(password),
        role=role
    )
    db.add(account)
    await db.commit()
    await db.refresh(account)
    return account

async def change_password(db: AsyncSession, account_id: int, new_password: str) -> bool:
    account = await get_account_by_id(db=db, account_id=account_id)
    if account:
        account.hashed_password = hash_password(new_password)
        await db.commit()
        await db.refresh(account)
        return True
    return False

async def block_account(db: AsyncSession, account_id) -> bool:
    account = await get_account_by_id(db=db, account_id=account_id)
    if account:
        account.is_banned = True
        await db.commit()
        await db.refresh(account)
        return account.is_banned
    return False

async def unblock_account(db: AsyncSession, account_id) -> bool:
    account = await get_account_by_id(db=db, account_id=account_id)
    if account:
        account.is_banned = False
        await db.commit()
        await db.refresh(account)
        if not account.is_banned:
            return True
    return False

async def delete_account(db: AsyncSession, account_id) -> bool:
    account = await get_account_by_id(db=db, account_id=account_id)
    if account:
        await db.execute(delete(models.DarkStoreBinding).where(models.DarkStoreBinding.account_id == account_id))
        await db.delete(account)
        await db.commit()
        if not await get_account_by_id(db=db, account_id=account_id):
            return True
    return False
