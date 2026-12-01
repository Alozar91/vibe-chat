"""Клиент «Обратный Flash Call» (call-to-auth) API Plusofon (§20 концепции).

Дока: https://help.plusofon.ru/api/v1/flash-call. Для call-to-auth нужен
access_token АККАУНТА Flash Call (не основной токен личного кабинета).
Бэкенд передаёт hook_url на каждый запрос — Plusofon позвонит на него вебхуком,
когда пользователь завершит звонок на показанный номер 8-800.
"""

import logging
from typing import Any

import httpx
from app.core.config import get_settings

logger = logging.getLogger("vibe.plusofon")


class PlusofonError(RuntimeError):
    pass


class PlusofonClient:
    """Минимальный клиент call-to-auth. Без внешних зависимостей сверх httpx."""

    async def call_to_auth(self, phone: str) -> tuple[str, str]:
        """Запросить номер для проверочного звонка.

        :param phone: нормализованный номер пользователя (7XXXXXXXXXX)
        :return: (key, call_number) — ключ верификации и номер, который показать
        """
        settings = get_settings()
        if not settings.plusofon_fc_account_token or not settings.phone_webhook_url:
            raise PlusofonError(
                "phone auth is not configured: PLUSOFON_FC_ACCOUNT_TOKEN / PHONE_WEBHOOK_URL"
            )
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Client": settings.plusofon_client_id,
            "Authorization": f"Bearer {settings.plusofon_fc_account_token}",
        }
        payload = {"phone": phone, "hook_url": settings.phone_webhook_url}

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{settings.plusofon_api_base}/api/v1/flash-call/call-to-auth",
                headers=headers,
                json=payload,
            )

        if resp.status_code != 200:
            raise PlusofonError(f"Plusofon HTTP {resp.status_code}: {resp.text[:300]}")
        try:
            data: dict[str, Any] = resp.json()
        except ValueError as e:
            raise PlusofonError(f"Plusofon returned non-JSON: {resp.text[:300]}") from e
        if not data.get("success"):
            raise PlusofonError(f"Plusofon error: {data}")

        d = data.get("data")
        if not isinstance(d, dict):
            raise PlusofonError(f"Unexpected Plusofon response: {data}")
        key = d.get("key")
        call_number = d.get("phone")
        if not key or not call_number:
            raise PlusofonError(f"Unexpected Plusofon response: {data}")
        return str(key), str(call_number)


def get_plusofon() -> PlusofonClient:
    return PlusofonClient()
