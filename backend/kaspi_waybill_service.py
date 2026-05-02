from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import dataclass
import json
import os
import socket
import subprocess
import shutil
import threading
import time
from typing import Any
from urllib.parse import urlencode, urlparse
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from backend.config import ensure_key, load_config


def _env_int(
    name: str,
    default: int,
    *,
    minimum: int = 1,
    maximum: int = 10_000,
) -> int:
    raw_value = os.environ.get(name)
    if raw_value is None or str(raw_value).strip() == "":
        return default
    try:
        parsed = int(str(raw_value).strip())
    except (TypeError, ValueError):
        return default
    return min(max(parsed, minimum), maximum)


KASPI_SHOP_API_BASE = "https://kaspi.kz/shop/api/v2"
KASPI_API_PROXY_URL = str(os.environ.get("KASPI_API_PROXY_URL") or "").strip()
KASPI_API_PROXY_TOKEN = str(os.environ.get("KASPI_API_PROXY_TOKEN") or "").strip()
KASPI_ACTIVE_ORDER_STATUSES = (
    "ACCEPTED_BY_MERCHANT",
)
KASPI_ORDER_NOTIFICATION_STATUSES = (
    "APPROVED_BY_BANK",
    "ACCEPTED_BY_MERCHANT",
)
KASPI_ORDER_NOTIFICATION_STATES = (
    "NEW",
    "KASPI_DELIVERY",
    "PICKUP",
    "DELIVERY",
)
KASPI_PAGE_SIZE = _env_int("KASPI_PAGE_SIZE", 100, minimum=1, maximum=100)
KASPI_API_TIMEOUT_SECONDS = _env_int(
    "KASPI_API_TIMEOUT_SECONDS",
    20,
    minimum=5,
    maximum=120,
)
KASPI_ALLOWED_WAYBILL_HOSTS = {"kaspi.kz", "shop.kaspi.kz"}
KASPI_CREATION_DATE_WINDOW_DAYS = 14
KASPI_ORDER_LOOKBACK_DAYS = _env_int(
    "KASPI_ORDER_LOOKBACK_DAYS",
    14,
    minimum=1,
    maximum=31,
)
KASPI_ORDER_NOTIFICATION_LOOKBACK_DAYS = _env_int(
    "KASPI_ORDER_NOTIFICATION_LOOKBACK_DAYS",
    2,
    minimum=1,
    maximum=14,
)
KASPI_ORDER_ENRICHMENT_WORKERS = 8
KASPI_WAYBILL_MERGE_MAX_FILES = 100
KASPI_CANDIDATE_ORDERS_CACHE_TTL_SECONDS = 30
DELIVERY_MODE_LABELS = {
    "DELIVERY_LOCAL": "Доставка по городу",
    "DELIVERY_PICKUP": "Kaspi Postomat" ,
    "DELIVERY_REGIONAL_TODOOR": "Kaspi Доставка",
    "DELIVERY_REGIONAL_PICKUP": "Доставка до склада выдачи",
}

_KASPI_CANDIDATE_ORDERS_CACHE_LOCK = threading.RLock()
_KASPI_CANDIDATE_ORDERS_CACHE: dict[str, Any] = {
    "expiresAt": 0.0,
    "orders": [],
}


class KaspiWaybillError(RuntimeError):
    """Raised when Kaspi waybill operations fail."""


@dataclass(frozen=True)
class KaspiWaybillStageDefinition:
    key: str
    label: str


KASPI_WAYBILL_STAGES = {
    "packaging": KaspiWaybillStageDefinition("packaging", "Упаковка"),
    "transfer": KaspiWaybillStageDefinition("transfer", "Передача"),
    "delivered": KaspiWaybillStageDefinition("delivered", "Переданы на доставку"),
}


def list_kaspi_waybill_orders(
    stage: str,
    city_query: str = "",
    order_query: str = "",
    product_query: str = "",
    include_products: bool = True,
) -> dict[str, Any]:
    normalized_stage = _normalize_stage(stage)
    orders = _fetch_candidate_orders()
    normalized_items: list[dict[str, Any]] = []
    lowered_city_query = str(city_query or "").strip().lower()
    lowered_order_query = str(order_query or "").strip().lower()
    lowered_query = str(product_query or "").strip().lower()
    candidate_items: list[tuple[dict[str, Any], dict[str, Any]]] = []

    for order in orders:
        preview = _build_order_preview(order)
        if not preview["visible"]:
            continue
        if preview["stage"] != normalized_stage:
            continue
        if lowered_city_query and lowered_city_query not in preview["city"].lower():
            continue
        if lowered_order_query and lowered_order_query not in preview["orderSearchValue"]:
            continue
        candidate_items.append((order, preview))

    should_enrich_products = include_products or bool(lowered_query)
    if candidate_items and should_enrich_products:
        max_workers = min(KASPI_ORDER_ENRICHMENT_WORKERS, len(candidate_items))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            enriched_items = executor.map(_build_listing_waybill_order, candidate_items)
            for normalized_item in enriched_items:
                if lowered_query and lowered_query not in normalized_item["searchHaystack"]:
                    continue
                normalized_items.append(normalized_item)
    elif candidate_items:
        normalized_items = [
            _build_lightweight_waybill_order(order, preview)
            for order, preview in candidate_items
        ]

    counts = _build_stage_counts(orders)
    return {
        "stage": normalized_stage,
        "stageLabel": KASPI_WAYBILL_STAGES[normalized_stage].label,
        "cityQuery": str(city_query or "").strip(),
        "orderQuery": str(order_query or "").strip(),
        "productQuery": str(product_query or "").strip(),
        "counts": counts,
        "items": normalized_items,
    }


def form_kaspi_waybills(order_updates: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(order_updates, list) or not order_updates:
        raise KaspiWaybillError("Нужен список заказов для формирования накладных.")

    results: list[dict[str, Any]] = []
    success_count = 0
    for item in order_updates:
        if not isinstance(item, dict):
            continue
        order_id = str(item.get("orderId") or "").strip()
        if not order_id:
            continue
        number_of_space = _normalize_number_of_space(item.get("numberOfSpace"))
        try:
            response = _kaspi_post_json(
                f"{KASPI_SHOP_API_BASE}/orders",
                {
                    "data": {
                        "type": "orders",
                        "id": order_id,
                        "attributes": {
                            "status": "ASSEMBLE",
                            "numberOfSpace": number_of_space,
                        },
                    }
                },
            )
            success_count += 1
            results.append(
                {
                    "orderId": order_id,
                    "numberOfSpace": number_of_space,
                    "status": "assembled",
                    "response": response.get("data") if isinstance(response, dict) else response,
                }
            )
        except KaspiWaybillError as exc:
            results.append(
                {
                    "orderId": order_id,
                    "numberOfSpace": number_of_space,
                    "status": "error",
                    "message": str(exc),
                }
            )

    if success_count:
        _clear_candidate_orders_cache()

    return {
        "requestedCount": len([item for item in order_updates if isinstance(item, dict) and str(item.get("orderId") or "").strip()]),
        "assembledCount": success_count,
        "results": results,
    }


def fetch_kaspi_order_notification_bundles() -> list[dict[str, Any]]:
    return _fetch_orders_by_status_and_state(
        statuses=KASPI_ORDER_NOTIFICATION_STATUSES,
        states=KASPI_ORDER_NOTIFICATION_STATES,
        lookback_days=KASPI_ORDER_NOTIFICATION_LOOKBACK_DAYS,
    )


def build_kaspi_order_notification_item(
    order_bundle: dict[str, Any],
) -> dict[str, Any] | None:
    preview = _build_order_preview(order_bundle)
    if not preview["visible"]:
        return None
    try:
        return _build_normalized_waybill_order(order_bundle, preview)
    except KaspiWaybillError as exc:
        fallback_haystack = " ".join(
            part
            for part in (
                preview.get("orderCode"),
                preview.get("city"),
                preview.get("deliveryMethod"),
            )
            if part
        ).lower()
        return {
            **preview,
            "productLines": [],
            "productSummary": f"Не удалось загрузить товары: {exc}",
            "searchHaystack": fallback_haystack,
            "loadError": str(exc),
        }


def download_kaspi_waybill_pdf(waybill_url: str) -> tuple[bytes, str]:
    normalized_url = _validate_waybill_url(waybill_url)
    config = load_config()
    token = ensure_key(config.kaspi_api_token, "KASPI_API_TOKEN")
    request = urllib.request.Request(
        normalized_url,
        headers={
            "X-Auth-Token": token,
            "Accept": "application/pdf,application/octet-stream",
        },
        method="GET",
    )
    if shutil.which("pwsh") or shutil.which("powershell"):
        return _download_waybill_pdf_via_powershell(request)
    try:
        with urllib.request.urlopen(request, timeout=KASPI_API_TIMEOUT_SECONDS) as response:
            payload = response.read()
            content_type = response.headers.get("Content-Type", "application/pdf")
            if "pdf" not in content_type.lower():
                raise KaspiWaybillError("Kaspi вернул не PDF-файл накладной.")
            return payload, _resolve_waybill_filename(response.headers.get("Content-Disposition"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise KaspiWaybillError(_format_kaspi_error(exc.code, exc.reason, body)) from exc
    except urllib.error.URLError as exc:
        raise KaspiWaybillError(f"Не удалось подключиться к API Kaspi: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise KaspiWaybillError("Kaspi API не ответил вовремя. Попробуйте обновить позже.") from exc


def _download_waybill_pdf_via_powershell(request: urllib.request.Request) -> tuple[bytes, str]:
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if not powershell:
        raise KaspiWaybillError("Kaspi API не ответил вовремя. Попробуйте обновить позже.")

    payload = {
        "url": request.full_url,
        "headers": dict(request.header_items()),
        "timeoutSec": KASPI_API_TIMEOUT_SECONDS,
    }
    script = f"""$payload = ConvertFrom-Json @'
{json.dumps(payload, ensure_ascii=False)}
'@
$client = [System.Net.Http.HttpClient]::new()
$client.Timeout = [TimeSpan]::FromSeconds([int]$payload.timeoutSec)
$payload.headers.PSObject.Properties | ForEach-Object {{
  [void]$client.DefaultRequestHeaders.TryAddWithoutValidation($_.Name, [string]$_.Value)
}}
$response = $client.GetAsync($payload.url).GetAwaiter().GetResult()
$bytes = $response.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
$contentType = ""
if ($response.Content.Headers.ContentType) {{
  $contentType = [string]$response.Content.Headers.ContentType
}}
$contentDisposition = ""
if ($response.Content.Headers.ContentDisposition) {{
  $contentDisposition = [string]$response.Content.Headers.ContentDisposition
}}
$result = @{{
  status = [int]$response.StatusCode
  reason = [string]$response.ReasonPhrase
  contentType = $contentType
  contentDisposition = $contentDisposition
  body = [Convert]::ToBase64String($bytes)
}}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$result | ConvertTo-Json -Compress"""
    try:
        completed = subprocess.run(
            [powershell, "-NoProfile", "-Command", script],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=KASPI_API_TIMEOUT_SECONDS + 10,
        )
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        raise KaspiWaybillError("Kaspi API не ответил вовремя. Попробуйте обновить позже.") from exc

    try:
        result = json.loads((completed.stdout or "").strip())
    except json.JSONDecodeError as exc:
        raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.") from exc

    status = int(result.get("status") or 0)
    body = str(result.get("body") or "")
    if status >= 400:
        decoded_body = ""
        try:
            decoded_body = base64.b64decode(body).decode("utf-8", errors="replace")
        except (ValueError, TypeError):
            decoded_body = body
        raise KaspiWaybillError(
            _format_kaspi_error(status, str(result.get("reason") or "HTTP Error"), decoded_body)
        )
    try:
        pdf_payload = base64.b64decode(body)
    except (ValueError, TypeError) as exc:
        raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.") from exc
    content_type = str(result.get("contentType") or "application/pdf")
    if "pdf" not in content_type.lower():
        raise KaspiWaybillError("Kaspi вернул не PDF-файл накладной.")
    return pdf_payload, _resolve_waybill_filename(str(result.get("contentDisposition") or ""))


def merge_kaspi_waybill_pdfs(waybill_urls: list[Any]) -> tuple[bytes, str]:
    normalized_urls = [
        str(waybill_url or "").strip()
        for waybill_url in waybill_urls
        if str(waybill_url or "").strip()
    ]
    if not normalized_urls:
        raise KaspiWaybillError("Нужен список ссылок на накладные для печати.")
    if len(normalized_urls) > KASPI_WAYBILL_MERGE_MAX_FILES:
        raise KaspiWaybillError(
            f"За один раз можно объединить не больше {KASPI_WAYBILL_MERGE_MAX_FILES} накладных."
        )
    try:
        import fitz
    except ImportError as exc:
        raise KaspiWaybillError("В окружении нет PDF-модуля для объединения накладных.") from exc

    merged = fitz.open()
    try:
        for index, waybill_url in enumerate(normalized_urls, start=1):
            payload, _filename = download_kaspi_waybill_pdf(waybill_url)
            try:
                source = fitz.open(stream=payload, filetype="pdf")
            except Exception as exc:
                raise KaspiWaybillError(f"Накладная {index}: Kaspi вернул поврежденный PDF.") from exc
            try:
                merged.insert_pdf(source)
            finally:
                source.close()
        if merged.page_count <= 0:
            raise KaspiWaybillError("Не удалось собрать PDF: в накладных нет страниц.")
        return merged.tobytes(garbage=4, deflate=True), "kaspi-waybills.pdf"
    finally:
        merged.close()


def _normalize_stage(stage: str) -> str:
    normalized = str(stage or "").strip().lower()
    if normalized in KASPI_WAYBILL_STAGES:
        return normalized
    raise KaspiWaybillError("Неизвестная стадия Kaspi waybill.")


def _normalize_number_of_space(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise KaspiWaybillError("Количество мест должно быть целым числом.") from exc
    if parsed <= 0:
        raise KaspiWaybillError("Количество мест должно быть больше нуля.")
    return parsed


def _fetch_candidate_orders() -> list[dict[str, Any]]:
    now = time.monotonic()
    with _KASPI_CANDIDATE_ORDERS_CACHE_LOCK:
        if now < float(_KASPI_CANDIDATE_ORDERS_CACHE.get("expiresAt") or 0):
            return copy.deepcopy(_KASPI_CANDIDATE_ORDERS_CACHE.get("orders") or [])

    orders = _fetch_orders_by_status_and_state(
        statuses=KASPI_ACTIVE_ORDER_STATUSES,
        states=("KASPI_DELIVERY",),
        lookback_days=KASPI_ORDER_LOOKBACK_DAYS,
    )
    with _KASPI_CANDIDATE_ORDERS_CACHE_LOCK:
        _KASPI_CANDIDATE_ORDERS_CACHE["orders"] = copy.deepcopy(orders)
        _KASPI_CANDIDATE_ORDERS_CACHE["expiresAt"] = (
            time.monotonic() + KASPI_CANDIDATE_ORDERS_CACHE_TTL_SECONDS
        )
    return orders


def _clear_candidate_orders_cache() -> None:
    with _KASPI_CANDIDATE_ORDERS_CACHE_LOCK:
        _KASPI_CANDIDATE_ORDERS_CACHE["orders"] = []
        _KASPI_CANDIDATE_ORDERS_CACHE["expiresAt"] = 0.0


def _fetch_orders_by_status_and_state(
    *,
    statuses: tuple[str, ...],
    states: tuple[str, ...],
    lookback_days: int,
) -> list[dict[str, Any]]:
    aggregated: list[dict[str, Any]] = []
    seen_order_ids: set[str] = set()
    for created_ge_ms, created_le_ms in _iter_order_creation_ranges(lookback_days):
        for state in states:
            for status in statuses:
                page_number = 0
                while True:
                    payload = _kaspi_get_json(
                        f"{KASPI_SHOP_API_BASE}/orders",
                        {
                            "page[number]": page_number,
                            "page[size]": KASPI_PAGE_SIZE,
                            "filter[orders][state]": state,
                            "filter[orders][creationDate][$ge]": created_ge_ms,
                            "filter[orders][creationDate][$le]": created_le_ms,
                            "filter[orders][status]": status,
                            "include[orders]": "user",
                        },
                    )
                    data = payload.get("data") or []
                    included = payload.get("included") or []
                    if not isinstance(data, list) or not data:
                        break
                    customers = _index_customers(included)
                    for item in data:
                        if not isinstance(item, dict):
                            continue
                        order_id = str(item.get("id") or "").strip()
                        if not order_id or order_id in seen_order_ids:
                            continue
                        seen_order_ids.add(order_id)
                        aggregated.append(
                            {
                                "order": item,
                                "customer": _resolve_order_customer(item, customers),
                            }
                        )
                    meta = payload.get("meta") or {}
                    page_count = int(meta.get("pageCount") or 0)
                    page_number += 1
                    if page_count and page_number >= page_count:
                        break
    return aggregated


def _iter_order_creation_ranges(
    lookback_days: int = KASPI_ORDER_LOOKBACK_DAYS,
) -> list[tuple[int, int]]:
    now = datetime.now(tz=timezone.utc)
    cursor = now
    boundary = now - timedelta(days=max(1, int(lookback_days)))
    ranges: list[tuple[int, int]] = []
    while cursor > boundary:
        start = max(boundary, cursor - timedelta(days=KASPI_CREATION_DATE_WINDOW_DAYS))
        ranges.append(
            (
                int(start.timestamp() * 1000),
                int(cursor.timestamp() * 1000),
            )
        )
        cursor = start
    return ranges


def _build_listing_waybill_order(
    payload: tuple[dict[str, Any], dict[str, Any]],
) -> dict[str, Any]:
    order_bundle, preview = payload
    try:
        return _build_normalized_waybill_order(order_bundle, preview)
    except KaspiWaybillError as exc:
        fallback_haystack = " ".join(
            part
            for part in (
                preview.get("orderCode"),
                preview.get("phone"),
                preview.get("city"),
                preview.get("deliveryMethod"),
            )
            if part
        ).lower()
        return {
            **preview,
            "productLines": [],
            "productSummary": f"Не удалось загрузить товары: {exc}",
            "searchHaystack": fallback_haystack,
            "loadError": str(exc),
        }


def _build_lightweight_waybill_order(
    order_bundle: dict[str, Any],
    preview: dict[str, Any],
) -> dict[str, Any]:
    search_haystack = " ".join(
        part
        for part in (
            preview.get("orderCode"),
            preview.get("phone"),
            preview.get("city"),
            preview.get("deliveryMethod"),
        )
        if part
    ).lower()
    return {
        **preview,
        "productLines": [],
        "productSummary": "-",
        "searchHaystack": search_haystack,
    }


def _build_normalized_waybill_order(
    order_bundle: dict[str, Any],
    preview: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base = preview or _build_order_preview(order_bundle)
    order_id = base["orderId"]
    entries = _fetch_order_entries(order_id)
    product_lines = _build_order_product_lines(entries)
    search_haystack = " ".join(
        part
        for part in (
            base["orderCode"],
            base["phone"],
            base["city"],
            base["deliveryMethod"],
            " ".join(line["title"] for line in product_lines),
        )
        if part
    ).lower()

    return {
        **base,
        "productLines": product_lines,
        "productSummary": "; ".join(
            f"{line['title']} × {line['quantity']}" for line in product_lines
        ),
        "searchHaystack": search_haystack,
    }


def _build_order_preview(order_bundle: dict[str, Any]) -> dict[str, Any]:
    order = order_bundle["order"]
    customer = order_bundle.get("customer") or {}
    order_id = str(order.get("id") or "").strip()
    attributes = order.get("attributes") or {}
    inline_customer = attributes.get("customer") or {}
    kaspi_delivery = attributes.get("kaspiDelivery") or {}
    delivery_address = attributes.get("deliveryAddress") or {}
    phone = _first_real_phone(
        customer.get("cellPhone"),
        inline_customer.get("cellPhone"),
        attributes.get("phoneAlias"),
    )
    city = str(delivery_address.get("town") or "").strip() or "-"
    order_code = str(attributes.get("code") or "").strip()
    return {
        "orderId": order_id,
        "orderCode": order_code,
        "orderSearchValue": " ".join(part for part in (order_code, order_id) if part).lower(),
        "phone": phone,
        "customerName": _format_customer_name(customer),
        "city": city,
        "deliveryMethod": _format_delivery_mode(
            str(attributes.get("deliveryMode") or "").strip(),
            bool(attributes.get("express")),
            bool(attributes.get("isKaspiDelivery", True)),
        ),
        "price": float(attributes.get("totalPrice") or 0),
        "status": str(attributes.get("status") or "").strip(),
        "state": str(attributes.get("state") or "").strip(),
        "createdAt": _timestamp_ms_to_iso(attributes.get("creationDate")),
        "waybillUrl": str(kaspi_delivery.get("waybill") or attributes.get("waybill") or "").strip(),
        "waybillNumber": str(kaspi_delivery.get("waybillNumber") or attributes.get("waybillNumber") or "").strip(),
        "numberOfSpace": int(attributes.get("numberOfSpace") or 1),
        "stage": _classify_order_stage(attributes),
        "visible": _is_visible_waybill_order(attributes),
    }


def _build_stage_counts(order_bundles: list[dict[str, Any]]) -> dict[str, int]:
    counts = {key: 0 for key in KASPI_WAYBILL_STAGES}
    for bundle in order_bundles:
        attributes = (bundle.get("order") or {}).get("attributes") or {}
        if not _is_visible_waybill_order(attributes):
            continue
        stage = _classify_order_stage(attributes)
        counts[stage] += 1
    return counts


def _classify_order_stage(attributes: dict[str, Any]) -> str:
    kaspi_delivery = attributes.get("kaspiDelivery") or {}
    courier_transmission_date = (
        kaspi_delivery.get("courierTransmissionDate")
        or attributes.get("courierTransmissionDate")
    )
    waybill = str(kaspi_delivery.get("waybill") or attributes.get("waybill") or "").strip()
    if courier_transmission_date:
        return "delivered"
    if waybill:
        return "transfer"
    return "packaging"


def _is_visible_waybill_order(attributes: dict[str, Any]) -> bool:
    return str(attributes.get("status") or "").strip().upper() != "CANCELLING"


def _fetch_order_entries(order_id: str) -> list[dict[str, Any]]:
    payload = _kaspi_get_json(f"{KASPI_SHOP_API_BASE}/orders/{order_id}/entries")
    data = payload.get("data") or []
    return data if isinstance(data, list) else []


def _build_order_product_lines(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_id = str(entry.get("id") or "").strip()
        if not entry_id:
            continue
        attributes = entry.get("attributes") or {}
        offer = attributes.get("offer") or {}
        title = str(offer.get("name") or "").strip()
        brand = ""
        if not title:
            product_payload = _kaspi_get_json(f"{KASPI_SHOP_API_BASE}/orderentries/{entry_id}/product")
            product_data = product_payload.get("data") or {}
            product_attributes = product_data.get("attributes") or {}
            title = (
                str(product_attributes.get("title") or product_attributes.get("name") or "").strip()
                or str(attributes.get("category", {}).get("title") or "").strip()
                or "Товар без названия"
            )
            brand = str(product_attributes.get("brand") or "").strip()
        else:
            title = title or str(attributes.get("category", {}).get("title") or "").strip() or "Товар без названия"
        quantity = int(attributes.get("quantity") or 0)
        lines.append(
            {
                "entryId": entry_id,
                "title": title,
                "brand": brand,
                "quantity": quantity,
                "totalPrice": float(attributes.get("totalPrice") or 0),
                "basePrice": float(attributes.get("basePrice") or 0),
            }
        )
    return lines


def _format_customer_name(customer: dict[str, Any]) -> str:
    parts = [
        str(customer.get("firstName") or "").strip(),
        str(customer.get("lastName") or "").strip(),
    ]
    name = " ".join(part for part in parts if part).strip()
    return name or str(customer.get("name") or "").strip() or "-"


def _format_delivery_mode(delivery_mode: str, express: bool, is_kaspi_delivery: bool) -> str:
    if delivery_mode == "DELIVERY_PICKUP" and not is_kaspi_delivery:
        label = "Самовывоз"
    else:
        label = DELIVERY_MODE_LABELS.get(delivery_mode, delivery_mode or "Не указан")
    if express:
        return f"{label} · Express"
    return label


def _timestamp_ms_to_iso(value: Any) -> str:
    try:
        timestamp_ms = int(value)
    except (TypeError, ValueError):
        return ""
    if timestamp_ms <= 0:
        return ""
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).isoformat()


def _extract_city_from_lines(product_lines: list[dict[str, Any]]) -> str:
    return "-"


def _resolve_order_customer(order: dict[str, Any], customers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    attributes = order.get("attributes") or {}
    inline_customer = attributes.get("customer") or {}
    inline_customer = inline_customer if isinstance(inline_customer, dict) else {}

    relationships = order.get("relationships") or {}
    user_relationship = relationships.get("user") or {}
    user_data = user_relationship.get("data") or {}
    customer_id = str(user_data.get("id") or "").strip()
    related_customer = customers.get(customer_id) if customer_id else None
    related_customer = related_customer if isinstance(related_customer, dict) else {}

    if inline_customer and related_customer:
        merged = {**related_customer, **inline_customer}
        if not _is_real_phone(merged.get("cellPhone")) and _is_real_phone(
            related_customer.get("cellPhone")
        ):
            merged["cellPhone"] = related_customer.get("cellPhone")
        return merged
    if inline_customer:
        return inline_customer
    if related_customer:
        return related_customer

    return {}


def _first_real_phone(*values: Any) -> str:
    for value in values:
        phone = _normalize_order_phone(value)
        if phone:
            return phone
    return ""


def _is_real_phone(value: Any) -> bool:
    return bool(_normalize_order_phone(value))


def _normalize_order_phone(value: Any) -> str:
    phone = str(value or "").strip()
    if not phone:
        return ""
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) < 11:
        return ""
    digits = digits[:11]
    if set(digits) == {"0"}:
        return ""
    if digits[0] not in {"7", "8"}:
        return ""
    digits = f"7{digits[1:]}"
    return f"+7 {digits[1:4]} {digits[4:7]} {digits[7:9]} {digits[9:11]}"


def _index_customers(included: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    customers: dict[str, dict[str, Any]] = {}
    for item in included:
        if not isinstance(item, dict):
            continue
        if str(item.get("type") or "").strip().lower() != "customers":
            continue
        customer_id = str(item.get("id") or "").strip()
        if not customer_id:
            continue
        customers[customer_id] = item.get("attributes") or {}
    return customers


def _kaspi_get_json(url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    query = urlencode([(key, value) for key, value in (params or {}).items() if value is not None])
    request_url = f"{url}?{query}" if query else url
    config = load_config()
    token = ensure_key(config.kaspi_api_token, "KASPI_API_TOKEN")
    request = urllib.request.Request(
        request_url,
        headers={
            "Content-Type": "application/vnd.api+json",
            "Accept": "application/vnd.api+json",
            "X-Auth-Token": token,
        },
        method="GET",
    )
    return _open_json_request(request)


def _kaspi_post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    token = ensure_key(config.kaspi_api_token, "KASPI_API_TOKEN")
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/vnd.api+json",
            "Accept": "application/vnd.api+json",
            "X-Auth-Token": token,
        },
        method="POST",
    )
    return _open_json_request(request)


def _open_json_request(request: urllib.request.Request) -> dict[str, Any]:
    if KASPI_API_PROXY_URL and KASPI_API_PROXY_TOKEN:
        payload = _open_json_request_via_proxy(request)
        if not isinstance(payload, dict):
            raise KaspiWaybillError("Kaspi API proxy вернул неожиданный формат ответа.")
        return payload

    if request.get_method().upper() == "GET" and (shutil.which("pwsh") or shutil.which("powershell")):
        payload = _open_json_request_via_powershell(request)
        if not isinstance(payload, dict):
            raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.")
        return payload

    try:
        with urllib.request.urlopen(request, timeout=KASPI_API_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise KaspiWaybillError(_format_kaspi_error(exc.code, exc.reason, body)) from exc
    except urllib.error.URLError as exc:
        raise KaspiWaybillError(f"Не удалось подключиться к API Kaspi: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        if request.get_method().upper() == "GET":
            payload = _open_json_request_via_powershell(request)
        else:
            raise KaspiWaybillError("Kaspi API не ответил вовремя. Попробуйте обновить позже.") from exc

    if not isinstance(payload, dict):
        raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.")
    return payload


def _open_json_request_via_proxy(request: urllib.request.Request) -> dict[str, Any]:
    body = request.data.decode("utf-8") if isinstance(request.data, bytes) else ""
    proxy_payload = {
        "url": request.full_url,
        "method": request.get_method().upper(),
        "headers": dict(request.header_items()),
        "body": body,
    }
    proxy_request = urllib.request.Request(
        KASPI_API_PROXY_URL,
        data=json.dumps(proxy_payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-Dos-Seller-Token": KASPI_API_PROXY_TOKEN,
            "User-Agent": "Mozilla/5.0 dos-seller-kaspi-proxy-client",
        },
    )
    try:
        with urllib.request.urlopen(proxy_request, timeout=KASPI_API_TIMEOUT_SECONDS + 15) as response:
            proxy_body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise KaspiWaybillError(f"Kaspi API proxy HTTP {exc.code}: {body_text}") from exc
    except urllib.error.URLError as exc:
        raise KaspiWaybillError(f"Не удалось подключиться к Kaspi API proxy: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise KaspiWaybillError("Kaspi API proxy не ответил вовремя. Попробуйте обновить позже.") from exc

    try:
        proxy_result = json.loads(proxy_body)
    except json.JSONDecodeError as exc:
        raise KaspiWaybillError("Kaspi API proxy вернул невалидный JSON.") from exc
    if not isinstance(proxy_result, dict) or proxy_result.get("ok") is False:
        raise KaspiWaybillError(f"Kaspi API proxy rejected request: {proxy_body}")
    status = int(proxy_result.get("status") or 0)
    content = str(proxy_result.get("content") or "")
    if status >= 400:
        raise KaspiWaybillError(_format_kaspi_error(status, "HTTP Error", content))
    if status <= 0 or not content.strip():
        raise KaspiWaybillError("Kaspi API proxy вернул пустой ответ.")
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.") from exc
    if not isinstance(payload, dict):
        raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.")
    return payload


def _open_json_request_via_powershell(request: urllib.request.Request) -> dict[str, Any]:
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if not powershell:
        raise KaspiWaybillError("Kaspi API не ответил вовремя. Попробуйте обновить позже.")

    payload = {
        "url": request.full_url,
        "headers": dict(request.header_items()),
        "timeoutSec": KASPI_API_TIMEOUT_SECONDS,
    }
    script = f"""$payload = ConvertFrom-Json @'
{json.dumps(payload, ensure_ascii=False)}
'@
$headers = @{{}}
$payload.headers.PSObject.Properties | ForEach-Object {{
  $headers[$_.Name] = [string]$_.Value
}}
$response = Invoke-WebRequest -Uri $payload.url -Headers $headers -Method GET -TimeoutSec $payload.timeoutSec -SkipHttpErrorCheck
$content = $response.Content
if ($content -is [byte[]]) {{
  $content = [System.Text.Encoding]::UTF8.GetString($content)
}}
$result = @{{
  status = [int]$response.StatusCode
  content = $content
}}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$result | ConvertTo-Json -Compress"""
    try:
        completed = subprocess.run(
            [powershell, "-NoProfile", "-Command", script],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=KASPI_API_TIMEOUT_SECONDS + 10,
        )
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        raise KaspiWaybillError("Kaspi API не ответил вовремя. Попробуйте обновить позже.") from exc

    try:
        result = json.loads((completed.stdout or "").strip())
    except json.JSONDecodeError as exc:
        raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.") from exc

    status = int(result.get("status") or 0)
    body = str(result.get("content") or "")
    if status >= 400:
        raise KaspiWaybillError(_format_kaspi_error(status, "HTTP Error", body))
    if status <= 0 or not body.strip():
        raise KaspiWaybillError("Kaspi API не ответил вовремя. Попробуйте обновить позже.")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.") from exc
    if not isinstance(payload, dict):
        raise KaspiWaybillError("Kaspi API вернул неожиданный формат ответа.")
    return payload


def _format_kaspi_error(status_code: int, reason: str, body: str) -> str:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return f"{status_code} {reason}: {body}"
    if isinstance(payload, dict):
        errors = payload.get("errors") or []
        if isinstance(errors, list) and errors:
            detail = errors[0].get("detail") or errors[0].get("title")
            if detail:
                return f"{status_code} {reason}: {detail}"
        message = payload.get("message") or payload.get("error")
        if message:
            return f"{status_code} {reason}: {message}"
    return f"{status_code} {reason}: {body}"


def _validate_waybill_url(url: str) -> str:
    normalized = str(url or "").strip()
    if not normalized:
        raise KaspiWaybillError("Не передана ссылка на накладную.")
    parsed = urlparse(normalized)
    if parsed.scheme != "https" or parsed.netloc.lower() not in KASPI_ALLOWED_WAYBILL_HOSTS:
        raise KaspiWaybillError("Разрешены только HTTPS-ссылки на Kaspi накладные.")
    return normalized


def _resolve_waybill_filename(content_disposition: str | None) -> str:
    value = str(content_disposition or "").strip()
    if "filename=" not in value:
        return "kaspi-waybill.pdf"
    return value.split("filename=", 1)[1].strip().strip('"') or "kaspi-waybill.pdf"
