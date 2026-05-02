from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import json
import time
from typing import Any
from urllib.parse import urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from backend.kaspi_attach_rules import pick_active_pickup_point


class KaspiSellerApiError(RuntimeError):
    """Raised when Kaspi seller API returns an unexpected response."""


class KaspiSellerApiAuthRequiredError(KaspiSellerApiError):
    """Raised when Kaspi seller session requires re-authentication."""


REQUEST_ATTEMPTS = 3
REQUEST_RETRY_DELAY_SECONDS = 2.0
AUTH_RESPONSE_STATUSES = {401, 403}


@dataclass(frozen=True)
class KaspiSellerContext:
    merchant_uid: str
    city_id: str
    store_id: str
    user_agent: str
    cookies: tuple[dict[str, Any], ...]


class KaspiSellerApi:
    def __init__(self, context: KaspiSellerContext):
        self.context = context

    def fetch_points(self) -> list[dict[str, Any]]:
        url = (
            "https://mc.shop.kaspi.kz/bff/offer-view/points"
            f"?merchantUid={self.context.merchant_uid}"
        )
        payload = self._request_json("GET", url)
        if not isinstance(payload, list):
            raise KaspiSellerApiError("Kaspi вернул неожиданный ответ по точкам продаж.")
        return payload

    def resolve_default_store(self) -> tuple[str, str]:
        points = self.fetch_points()
        selected = pick_active_pickup_point(points, self.context.city_id)
        if not selected:
            raise KaspiSellerApiError("Не удалось найти активную точку продаж Kaspi.")
        return selected

    def validate_link_candidate(self, master_sku: str) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "https://mc.shop.kaspi.kz/offer-validation-api/merchant/offer/validate/v2",
            {
                "action": "LINK__TO_MASTER_CHOOSE",
                "merchantUid": self.context.merchant_uid,
                "offers": [{"masterSku": master_sku}],
            },
        )

    def create_new_code(self) -> str:
        url = (
            "https://mc.shop.kaspi.kz/content/pending/mc/product/"
            f"{self.context.merchant_uid}/new-code"
        )
        response = self._request_text("GET", url)
        value = response.strip()
        if not value:
            raise KaspiSellerApiError("Kaspi не вернул новый код товара.")
        return value

    def link_to_master(self, master_sku: str, merchant_product_code: str) -> None:
        self._request_text(
            "POST",
            "https://mc.shop.kaspi.kz/content/pending/mc/product/link-to-master",
            {
                "merchantCode": self.context.merchant_uid,
                "merchantProductCode": merchant_product_code,
                "masterProductCode": master_sku,
            },
        )

    def upload_price_and_stock(
        self,
        sku: str,
        model: str,
        price: int,
        stock_count: int,
        merchant_uid: str = "",
        city_id: str = "",
        store_id: str = "",
    ) -> dict[str, Any]:
        target_merchant_uid = str(merchant_uid or self.context.merchant_uid).strip()
        target_city_id = str(city_id or self.context.city_id).strip()
        target_store_id = str(store_id or self.context.store_id).strip()
        return self._request_json(
            "POST",
            "https://mc.shop.kaspi.kz/pricefeed/upload/merchant/process",
            {
                "cityPrices": [{"cityId": target_city_id, "value": price}],
                "availabilities": [
                    {
                        "available": "yes",
                        "storeId": target_store_id,
                        "stockCount": stock_count,
                    }
                ],
                "merchantUid": target_merchant_uid,
                "sku": sku,
                "model": model,
                "brand": "",
            },
        )

    def fetch_protocol_status(
        self,
        skus: list[str],
        merchant_uid: str = "",
    ) -> list[dict[str, Any]]:
        target_merchant_uid = str(merchant_uid or self.context.merchant_uid).strip()
        payload = self._request_json(
            "POST",
            "https://mc.shop.kaspi.kz/pricefeed/protocol/merchant/offer/list/s",
            {"merchantUid": target_merchant_uid, "skuList": skus},
        )
        if not isinstance(payload, list):
            raise KaspiSellerApiError("Kaspi вернул неожиданный ответ статуса загрузки.")
        return payload

    def _request_json(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any] | list[Any]:
        response = self._request_text(method, url, payload)
        if not response.strip():
            return {}
        try:
            return json.loads(response)
        except json.JSONDecodeError as exc:
            raise KaspiSellerApiError(
                f"Kaspi вернул не-JSON ответ для {url}."
            ) from exc

    def _request_text(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> str:
        data = None
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://kaspi.kz",
            "Referer": "https://kaspi.kz/",
            "User-Agent": self.context.user_agent,
        }
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        cookie_header = self._build_cookie_header(url)
        if cookie_header:
            headers["Cookie"] = cookie_header

        request = Request(url, data=data, headers=headers, method=method.upper())
        last_error: Exception | None = None
        for attempt in range(1, REQUEST_ATTEMPTS + 1):
            try:
                with urlopen(request, timeout=30) as response:
                    payload_text = response.read().decode("utf-8", errors="replace")
                    if _looks_like_auth_response(payload_text):
                        raise KaspiSellerApiAuthRequiredError(
                            "Требуется повторная авторизация Kaspi seller."
                        )
                    return payload_text
            except HTTPError as exc:
                body_text = _read_http_error_body(exc)
                if exc.code in AUTH_RESPONSE_STATUSES or _looks_like_auth_response(body_text):
                    raise KaspiSellerApiAuthRequiredError(
                        "Требуется повторная авторизация Kaspi seller."
                    ) from exc
                last_error = exc
                if attempt >= REQUEST_ATTEMPTS:
                    break
                time.sleep(REQUEST_RETRY_DELAY_SECONDS)
            except (URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt >= REQUEST_ATTEMPTS:
                    break
                time.sleep(REQUEST_RETRY_DELAY_SECONDS)
        raise KaspiSellerApiError(
            f"Kaspi seller API did not respond for {method.upper()} {url} after {REQUEST_ATTEMPTS} attempts."
        ) from last_error

    def _build_cookie_header(self, url: str) -> str:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        path = parsed.path or "/"
        parts: list[str] = []
        for cookie in self.context.cookies:
            if not isinstance(cookie, dict):
                continue
            if not self._cookie_matches(host, path, cookie):
                continue
            name = str(cookie.get("name") or "").strip()
            value = str(cookie.get("value") or "")
            if name:
                parts.append(f"{name}={value}")
        return "; ".join(parts)

    @staticmethod
    def _cookie_matches(host: str, path: str, cookie: dict[str, Any]) -> bool:
        cookie_domain = str(cookie.get("domain") or "").lstrip(".").lower()
        cookie_path = str(cookie.get("path") or "/")
        if not cookie_domain:
            return False
        if host != cookie_domain and not host.endswith(f".{cookie_domain}"):
            return False
        return path.startswith(cookie_path)


def _looks_like_auth_response(value: str) -> bool:
    haystack = (value or "").lower()
    return (
        "idmc.shop.kaspi.kz/login" in haystack
        or "/login" in haystack and "kaspi" in haystack
        or "вход" in haystack and "kaspi" in haystack
    )


def _read_http_error_body(error: HTTPError) -> str:
    try:
        raw = error.read()
    except Exception:
        return ""
    if hasattr(error, "fp"):
        try:
            error.fp = BytesIO(raw)
        except Exception:
            pass
    return raw.decode("utf-8", errors="replace")
