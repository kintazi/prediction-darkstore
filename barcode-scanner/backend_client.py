"""Клиент нашего X5-backend: логин и работа с очередью заказов даркстора.

Backend авторизует по httpOnly-cookie `access_token`. Мы логинимся один раз, достаём
токен и дальше шлём его заголовком `Cookie` вручную — так работает и по http (cookie с
флагом Secure обычный jar по http не отправил бы).
"""
import logging
import re
from typing import Optional

import httpx

from config import settings

logger = logging.getLogger("backend")

_TOKEN_RE = re.compile(r"access_token=([^;]+)")


class BackendClient:
    def __init__(self) -> None:
        self._client = httpx.Client(
            base_url=settings.BACKEND_URL,
            verify=settings.VERIFY_TLS,
            timeout=settings.HTTP_TIMEOUT,
        )
        self._token: Optional[str] = settings.ACCESS_TOKEN or None

    # --- авторизация ---
    def login(self) -> None:
        """Логинится и запоминает JWT из cookie. Если задан ACCESS_TOKEN — логин не нужен."""
        if self._token:
            logger.info("Использую готовый ACCESS_TOKEN, логин пропущен")
            return
        if not settings.USERNAME or not settings.PASSWORD:
            raise RuntimeError("Не заданы USERNAME/PASSWORD (или ACCESS_TOKEN) для входа в backend")

        r = self._client.post(
            "/auth/login",
            json={"username": settings.USERNAME, "password": settings.PASSWORD},
        )
        r.raise_for_status()
        token = r.cookies.get("access_token")
        if not token:
            match = _TOKEN_RE.search(r.headers.get("set-cookie", ""))
            token = match.group(1) if match else None
        if not token:
            raise RuntimeError("Backend не вернул cookie access_token при логине")
        self._token = token
        logger.info("Вход выполнен, токен получен")

    def _headers(self) -> dict:
        return {"Cookie": f"access_token={self._token}"} if self._token else {}

    def _get(self, path: str) -> httpx.Response:
        return self._client.get(path, headers=self._headers())

    def _post(self, path: str) -> httpx.Response:
        return self._client.post(path, headers=self._headers())

    # --- заказы ---
    def next_order(self) -> Optional[dict]:
        """Забирает следующий новый заказ (→ processing). None — новых заказов нет."""
        r = self._get(f"/account/darkstores/{settings.DARKSTORE_ID}/orders/next")
        r.raise_for_status()
        data = r.json()
        return data.get("order") if data.get("has_new") else None

    def complete_order(self, order_id: int) -> None:
        """Отмечает заказ собранным (списывает остатки, пишет продажу на backend'е)."""
        r = self._post(f"/account/darkstores/{settings.DARKSTORE_ID}/orders/{order_id}/complete")
        r.raise_for_status()

    def close(self) -> None:
        self._client.close()
