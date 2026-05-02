from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import time
from typing import Any
import urllib.error
import urllib.request

from backend.config import ensure_key, load_config


COMMON_API_BASE = "https://common-api.wildberries.ru"
CONTENT_API_BASE = "https://content-api.wildberries.ru"
MIME_EXTENSION = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/bmp": "bmp",
    "image/gif": "gif",
}

TOKEN_TYPE_BY_ACC = {
    1: "base",
    2: "test",
    3: "personal",
    4: "service",
}

SCOPE_BITS = {
    1: "content",
    2: "analytics",
    3: "prices_and_discounts",
    4: "marketplace",
    5: "statistics",
    6: "promotion",
    7: "feedbacks_and_questions",
    9: "buyers_chat",
    10: "supplies",
    11: "buyers_returns",
    12: "documents",
    13: "finance",
    16: "users",
}


class WBRequestError(RuntimeError):
    """Raised when the WB API request fails."""


def decode_wb_token(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise WBRequestError("Токен WB не похож на JWT.")

    payload = _decode_base64url_json(parts[1])
    acc = payload.get("acc")
    scope_mask = int(payload.get("s", 0))
    exp = payload.get("exp")

    scopes = []
    for bit_position, scope_name in SCOPE_BITS.items():
        if scope_mask & (1 << bit_position):
            scopes.append(scope_name)

    expires_at = None
    if isinstance(exp, int):
        expires_at = datetime.fromtimestamp(exp, tz=timezone.utc).isoformat()

    return {
        "tokenType": TOKEN_TYPE_BY_ACC.get(acc, "unknown"),
        "accountTypeCode": acc,
        "expiresAt": expires_at,
        "sellerId": payload.get("sid"),
        "tokenId": payload.get("id"),
        "isTest": bool(payload.get("t")),
        "readOnly": bool(scope_mask & (1 << 30)),
        "scopes": scopes,
        "rawPayload": payload,
    }


def fetch_wb_status() -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    decoded = decode_wb_token(token)

    seller_info = wb_get_json(f"{COMMON_API_BASE}/api/v1/seller-info", token)
    content_limits = wb_get_json(f"{CONTENT_API_BASE}/content/v2/cards/limits", token)

    return {
        "decodedToken": decoded,
        "sellerInfo": seller_info,
        "contentCardLimits": content_limits,
    }


def fetch_subject_characteristics(subject_id: int, locale: str = "ru") -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    url = f"{CONTENT_API_BASE}/content/v2/object/charcs/{subject_id}?locale={locale}"
    payload = wb_get_json(url, token)
    if not isinstance(payload, dict):
        raise WBRequestError("WB subject characteristics вернул неожиданный формат.")
    return payload


def generate_barcodes(count: int) -> list[str]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    payload = wb_post_json(
        f"{CONTENT_API_BASE}/content/v2/barcodes",
        token,
        {"count": count},
    )

    data = payload.get("data", [])
    if not isinstance(data, list):
        raise WBRequestError("WB barcode generation вернул неожиданный формат.")
    return [str(item) for item in data if str(item).strip()]


def wb_get_json(url: str, token: str) -> dict[str, Any] | list[Any]:
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": token,
            "Content-Type": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise WBRequestError(_format_wb_error(exc.code, exc.reason, body)) from exc
    except urllib.error.URLError as exc:
        raise WBRequestError(f"Не удалось подключиться к WB API: {exc.reason}") from exc


def wb_post_json(url: str, token: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": token,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise WBRequestError(_format_wb_error(exc.code, exc.reason, body)) from exc
    except urllib.error.URLError as exc:
        raise WBRequestError(f"Не удалось подключиться к WB API: {exc.reason}") from exc


def upload_product_cards(cards_payload: list[dict[str, Any]]) -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    payload = wb_post_json(
        f"{CONTENT_API_BASE}/content/v2/cards/upload",
        token,
        cards_payload,
    )
    return _normalize_wb_envelope(payload)


def update_product_cards(cards_payload: list[dict[str, Any]]) -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    payload = wb_post_json(
        f"{CONTENT_API_BASE}/content/v2/cards/update",
        token,
        cards_payload,
    )
    return _normalize_wb_envelope(payload)


def list_product_cards(
    text_search: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    payload = {
        "settings": {
            "cursor": {"limit": max(1, min(limit, 100))},
            "filter": {"withPhoto": -1},
            "sort": {"ascending": False},
        }
    }
    if text_search.strip():
        payload["settings"]["filter"]["textSearch"] = text_search.strip()
    response = wb_post_json(
        f"{CONTENT_API_BASE}/content/v2/get/cards/list",
        token,
        payload,
    )
    cards = response.get("cards", [])
    if not isinstance(cards, list):
        raise WBRequestError("WB cards list вернул неожиданный формат.")
    return response


def find_product_card_by_vendor_code(
    vendor_code: str,
    attempts: int = 5,
    delay_seconds: float = 2.0,
) -> dict[str, Any] | None:
    normalized_vendor_code = vendor_code.strip()
    if not normalized_vendor_code:
        return None

    for attempt in range(1, max(1, attempts) + 1):
        response = list_product_cards(text_search=normalized_vendor_code, limit=100)
        for card in response.get("cards", []):
            if str(card.get("vendorCode", "")).strip().lower() == normalized_vendor_code.lower():
                return card
        if attempt < attempts:
            time.sleep(delay_seconds)
    return None


def list_product_errors(limit: int = 50) -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    response = wb_post_json(
        f"{CONTENT_API_BASE}/content/v2/cards/error/list",
        token,
        {
            "settings": {
                "cursor": {"limit": max(1, min(limit, 100))},
                "filter": {"withError": True},
            }
        },
    )
    return _normalize_wb_envelope(response)


def find_product_errors_by_vendor_code(vendor_code: str, limit: int = 50) -> list[str]:
    normalized_vendor_code = vendor_code.strip()
    if not normalized_vendor_code:
        return []

    response = list_product_errors(limit=limit)
    items = ((response.get("data") or {}).get("items") or [])
    if not isinstance(items, list):
        return []

    matched: list[str] = []
    for item in items:
        vendor_codes = item.get("vendorCodes") or []
        if normalized_vendor_code not in vendor_codes:
            continue
        errors = item.get("errors") or {}
        matched.extend(str(message) for message in errors.get(normalized_vendor_code, []) if str(message).strip())
    return matched


def save_card_media_links(nm_id: int, media_urls: list[str]) -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    payload = wb_post_json(
        f"{CONTENT_API_BASE}/content/v3/media/save",
        token,
        {
            "nmId": int(nm_id),
            "data": [str(url).strip() for url in media_urls if str(url).strip()],
        },
    )
    return _normalize_wb_envelope(payload)


def upload_card_media_file(
    nm_id: int,
    photo_number: int,
    file_bytes: bytes,
    mime_type: str,
    filename: str = "",
) -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.wb_api_token, "WB_API_TOKEN")
    resolved_mime_type = (mime_type or "image/png").strip().lower()
    extension = MIME_EXTENSION.get(resolved_mime_type, "bin")
    safe_filename = filename.strip() or f"nm{int(nm_id)}-photo-{int(photo_number)}.{extension}"
    boundary = f"----CodexBoundary{int(time.time() * 1000)}"
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="uploadfile"; filename="{safe_filename}"\r\n'
        f"Content-Type: {resolved_mime_type}\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = header + file_bytes + footer

    request = urllib.request.Request(
        f"{CONTENT_API_BASE}/content/v3/media/file",
        data=body,
        headers={
            "Authorization": token,
            "X-Nm-Id": str(int(nm_id)),
            "X-Photo-Number": str(int(photo_number)),
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise WBRequestError(_format_wb_error(exc.code, exc.reason, body)) from exc
    except urllib.error.URLError as exc:
        raise WBRequestError(f"Не удалось подключиться к WB API: {exc.reason}") from exc

    return _normalize_wb_envelope(payload)


def _decode_base64url_json(value: str) -> dict[str, Any]:
    padding = "=" * (-len(value) % 4)
    decoded = base64.urlsafe_b64decode(value + padding)
    return json.loads(decoded.decode("utf-8"))


def _format_wb_error(status_code: int, reason: str, body: str) -> str:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return f"{status_code} {reason}: {body}"

    message = payload.get("detail") or payload.get("title") or payload.get("message")
    if message:
        return f"{status_code} {reason}: {message}"
    return f"{status_code} {reason}: {body}"


def _normalize_wb_envelope(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("error"):
        message = payload.get("errorText") or payload.get("message") or "WB API вернул ошибку."
        raise WBRequestError(str(message))
    return payload
