from datetime import datetime, timedelta, timezone
from typing import Optional
from jose import JWTError, jwt
from config import settings
import uuid

async def create_token(account_id: int, type: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.TOKENS_EXPIRE_MINUTES[type])
    jti = str(uuid.uuid4())

    payload = {
        "account_id": account_id,
        "type": type,
        "jti": jti,
        "exp": expire
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)

async def decode_token(token: str, type: str) -> Optional[dict]:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
        jti = payload.get("jti")
        if not jti:
            return None
        if payload.get("type") != type:
            return None

        exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)

        if exp <= datetime.now(timezone.utc):
            return None

        if not payload.get("account_id"):
            return None

        return payload

    except JWTError:
        return None
