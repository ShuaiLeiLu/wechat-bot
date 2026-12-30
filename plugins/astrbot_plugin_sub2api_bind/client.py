"""Async HTTP client for Sub2API WeChat bot account binding endpoints."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import aiohttp


class Sub2APIError(RuntimeError):
    """Structured error returned by Sub2API HTTP endpoints."""

    def __init__(self, status: int, message: str, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class Sub2APIBindClient:
    """Thin aiohttp client for `/api/v1/admin/wechat-bot/*` endpoints."""

    def __init__(self, base_url: str, admin_api_key: str, timeout_seconds: int = 15):
        self.base_url = base_url.rstrip("/")
        self.admin_api_key = admin_api_key.strip()
        self.timeout_seconds = max(3, int(timeout_seconds or 15))

    def is_configured(self) -> bool:
        return bool(self.base_url and self.admin_api_key)

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.is_configured():
            raise Sub2APIError(
                0,
                "管理员尚未完成 Sub2API 插件配置（缺少接口地址或 Admin API Key）。",
                code="NOT_CONFIGURED",
            )

        url = f"{self.base_url}/api/v1/admin/wechat-bot{path}"
        headers = {
            "x-api-key": self.admin_api_key,
            "Accept": "application/json",
            "Accept-Language": "zh-CN",
        }
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.request(
                    method, url, json=payload, headers=headers
                ) as resp:
                    body = await resp.json(content_type=None)
                    if resp.status >= 400:
                        msg = (
                            body.get("message")
                            if isinstance(body, dict)
                            else f"HTTP {resp.status}"
                        )
                        err_code = (
                            str(body.get("reason") or body.get("code") or "")
                            if isinstance(body, dict)
                            else ""
                        )
                        raise Sub2APIError(resp.status, msg or "请求失败", err_code)
                    if isinstance(body, dict) and body.get("code") not in (None, 0):
                        raise Sub2APIError(
                            resp.status,
                            str(body.get("message") or "请求失败"),
                            str(body.get("reason") or body.get("code") or ""),
                        )
                    if isinstance(body, dict) and "data" in body:
                        data = body["data"]
                        return data if isinstance(data, dict) else {"value": data}
                    return body if isinstance(body, dict) else {}
        except Sub2APIError:
            raise
        except TimeoutError as exc:
            raise Sub2APIError(
                504, "连接 Sub2API 超时，请稍后再试。", "TIMEOUT"
            ) from exc
        except aiohttp.ClientError as exc:
            raise Sub2APIError(
                502, "暂时无法连接到 Sub2API 服务，请稍后再试。", "NETWORK_ERROR"
            ) from exc

    async def create_bind_code(
        self, wxid: str, wechat_name: str = ""
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/bind-code",
            {"wxid": wxid, "wechat_name": wechat_name},
        )

    async def get_summary(self, wxid: str) -> dict[str, Any]:
        return await self._request("GET", f"/bindings/{quote(wxid, safe='')}/summary")

    async def list_keys(self, wxid: str) -> list[dict[str, Any]]:
        data = await self._request("GET", f"/bindings/{quote(wxid, safe='')}/keys")
        keys = data.get("keys")
        return keys if isinstance(keys, list) else []

    async def redeem(self, wxid: str, code: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/bindings/{quote(wxid, safe='')}/redeem",
            {"code": code},
        )

    async def recharge(
        self,
        wxid: str,
        *,
        idempotency_key: str,
        source_type: str,
        amount_fen: int,
        rate_usd_per_cny: float,
        external_ref: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/bindings/{quote(wxid, safe='')}/recharge",
            {
                "idempotency_key": idempotency_key,
                "source_type": source_type,
                "amount_fen": int(amount_fen),
                "rate_usd_per_cny": float(rate_usd_per_cny),
                "external_ref": external_ref,
                "notes": notes,
            },
        )

    async def list_bound_balances(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/balances")
        items = data.get("items")
        return items if isinstance(items, list) else []

    async def unbind(self, wxid: str) -> bool:
        data = await self._request("DELETE", f"/bindings/{quote(wxid, safe='')}")
        return bool(data.get("unbound"))
