from fastapi import WebSocket, Request, HTTPException, status, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession
from services.jwt_service import decode_token
from config import isProduction
from utils.database import get_db
from crud import account_crud
import models

def get_current_account_dep(type: str) -> models.Account:
    async def dependency(
        request: Request,
        db: AsyncSession = Depends(get_db)
    ):
        token = request.cookies.get(type)
        if not token:
            raise HTTPException(status_code=401, detail="Not authenticated.")
        payload = await decode_token(token=token, type=type)
        if payload:
            account_id = payload.get("account_id")
        else:
            raise HTTPException(status_code=401, detail="Not authenticated.")
        if account_id is None:
            raise HTTPException(status_code=404, detail="Account not found.")
        current_user = await account_crud.get_account_by_id(db, account_id)
        if not current_user:
            raise HTTPException(status_code=404, detail="Account not found.")
        if current_user.is_banned == True:
            raise HTTPException(status_code=403, detail="Account is banned.")
        else:
            return current_user
    return dependency
