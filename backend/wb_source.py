from __future__ import annotations

from collections.abc import Iterable
import base64
import copy
import json
import socket
import time
from typing import Any
from urllib.parse import urlencode
from urllib.parse import urlparse
import urllib.error
import urllib.request

from backend.wb_api import WBRequestError, fetch_subject_characteristics
from backend.wb_pipeline import extract_nm_id


PUBLIC_CARD_BASE = "https://card.wb.ru/cards/v4/detail"
DEFAULT_PUBLIC_PARAMS = {
    "appType": "1",
    "curr": "rub",
    "dest": "-1257786",
    "locale": "ru",
    "spp": "0",
}
MAX_BASKET_HOST_INDEX = 44
BASKET_HOSTS = [f"https://basket-{index:02d}.wbbasket.ru" for index in range(1, MAX_BASKET_HOST_INDEX + 1)]
RETRYABLE_DNS_ERRNOS = {11001, -2, -3}
SOURCE_CACHE_TTL_SECONDS = 600
SOURCE_BUNDLE_CACHE: dict[int, tuple[float, dict[str, Any]]] = {}
SOURCE_CONTEXT_CACHE: dict[int, tuple[float, dict[str, Any]]] = {}


class WBSourceError(RuntimeError):
    """Raised when a public WB source card cannot be resolved."""


def resolve_source_bundle(raw_value: str) -> dict[str, Any]:
    nm_id, normalized_url, resolver = extract_nm_id(raw_value)
    cached = _read_cached_payload(SOURCE_BUNDLE_CACHE, nm_id)
    if cached:
        return _hydrate_cached_request(cached, raw_value, normalized_url, resolver)

    summary = fetch_public_card_summary(nm_id)
    card_storage = fetch_public_card_storage(nm_id)
    source = build_source_snapshot(summary, card_storage)
    template = build_template_snapshot(source["subjectId"], source["characteristics"])
    characteristics_text = format_characteristics_text(source["characteristics"])

    stages = [
        {
            "code": "link_received",
            "title": "Ссылка принята",
            "status": "done",
            "note": "Входное значение прошло базовую валидацию.",
        },
        {
            "code": "nm_id_resolved",
            "title": "nmId определен",
            "status": "done",
            "note": f"Из ссылки получен артикул WB: {nm_id}.",
        },
        {
            "code": "source_card_fetch",
            "title": "Исходная карточка прочитана",
            "status": "done",
            "note": (
                f"Получены публичные данные карточки, описание и характеристики. "
                f"basket host: {source['basketHost']}."
            ),
        },
        {
            "code": "subject_template_selection",
            "title": "Шаблон по subjectID получен",
            "status": "done",
            "note": (
                f"По subjectID {source['subjectId']} получен seller template "
                f"из {template['totalCharacteristics']} характеристик."
            ),
        },
        {
            "code": "characteristics_normalization",
            "title": "Нормализация характеристик",
            "status": "next",
            "note": (
                f"Из источника получено {source['characteristicsCount']} характеристик. "
                f"С template по названию уже совпадают {template['matchedCount']}."
            ),
        },
        {
            "code": "draft_generation",
            "title": "Черновик новой карточки",
            "status": "blocked",
            "note": "Следующий шаг - собрать нормализованный draft без бренда и без имени магазина источника.",
        },
        {
            "code": "wb_upload",
            "title": "Загрузка в WB",
            "status": "blocked",
            "note": "Для загрузки нужен полный payload карточки, включая размеры, фото и целевые характеристики.",
        },
    ]

    bundle = {
        "input": raw_value.strip(),
        "normalizedUrl": normalized_url,
        "resolver": resolver,
        "nmId": nm_id,
        "source": source,
        "template": template,
        "characteristicsText": characteristics_text,
        "rewritePolicy": {
            "sellerName": "MiraCYL",
            "brand": "без бренда",
            "descriptionStrategy": "generate-from-characteristics",
        },
        "stages": stages,
    }
    _write_cached_payload(SOURCE_BUNDLE_CACHE, nm_id, bundle)
    return bundle


def resolve_source_context(raw_value: str) -> dict[str, Any]:
    nm_id, normalized_url, resolver = extract_nm_id(raw_value)
    cached = _read_cached_payload(SOURCE_CONTEXT_CACHE, nm_id)
    if cached:
        return _hydrate_cached_request(cached, raw_value, normalized_url, resolver)

    summary = fetch_public_card_summary(nm_id)
    card_storage = fetch_public_card_storage(nm_id)
    source = build_source_snapshot(summary, card_storage)
    context = {
        "input": raw_value.strip(),
        "normalizedUrl": normalized_url,
        "resolver": resolver,
        "nmId": nm_id,
        "source": source,
        "characteristicsText": format_characteristics_text(source["characteristics"]),
    }
    _write_cached_payload(SOURCE_CONTEXT_CACHE, nm_id, context)
    return context


def apply_characteristics_override(
    bundle: dict[str, Any],
    characteristics_text: str,
) -> dict[str, Any]:
    if not characteristics_text.strip():
        return copy.deepcopy(bundle)

    parsed = parse_characteristics_text(characteristics_text)
    cloned = copy.deepcopy(bundle)
    cloned["characteristicsText"] = format_characteristics_text(parsed)
    cloned["source"]["characteristics"] = parsed
    cloned["source"]["characteristicsCount"] = len(parsed)
    cloned["template"] = summarize_template_snapshot(
        cloned["template"].get("subjectId") or cloned["source"].get("subjectId"),
        cloned["template"].get("items", []),
        parsed,
    )

    for stage in cloned.get("stages", []):
        if stage.get("code") == "characteristics_normalization":
            stage["note"] = (
                f"Используются {len(parsed)} характеристик после ручного редактирования. "
                f"С template по названию совпадают {cloned['template']['matchedCount']}."
            )
        if stage.get("code") == "source_card_fetch":
            stage["note"] = (
                f"Получены публичные данные карточки, описание и характеристики. "
                f"basket host: {cloned['source']['basketHost']}. "
                f"Дальше применено локальное редактирование характеристик."
            )
    return cloned


def fetch_source_photo_asset(raw_value: str, photo_index: int = 1) -> dict[str, Any]:
    context = resolve_source_context(raw_value)
    return fetch_source_photo_asset_from_source(context["source"], photo_index)


def fetch_source_photo_asset_from_source(
    source: dict[str, Any],
    photo_index: int = 1,
) -> dict[str, Any]:
    photos = source.get("photos", [])
    if not photos:
        raise WBSourceError("В source-карточке не найдено фотографий.")

    safe_index = max(1, photo_index)
    if safe_index > len(photos):
        safe_index = 1
    photo_url = photos[safe_index - 1]
    mime_type, data = _fetch_binary_as_base64(photo_url)
    return {
        "sourcePhotoUrl": photo_url,
        "sourcePhotoIndex": safe_index,
        "mimeType": mime_type,
        "data": data,
        "source": source,
    }


def fetch_public_card_summary(nm_id: int) -> dict[str, Any]:
    params = DEFAULT_PUBLIC_PARAMS | {"nm": str(nm_id)}
    url = f"{PUBLIC_CARD_BASE}?{urlencode(params)}"
    payload = _public_get_json(url)
    products = payload.get("products", [])
    if not products:
        raise WBSourceError(f"WB public summary не вернул товар для nmId {nm_id}.")
    return products[0]


def fetch_public_card_storage(nm_id: int) -> dict[str, Any]:
    vol, part = get_storage_segments(nm_id)
    relative_path = f"/vol{vol}/part{part}/{nm_id}/info/ru/card.json"
    errors: list[str] = []

    for host in get_basket_host_candidates(nm_id):
        url = f"{host}{relative_path}"
        try:
            payload = _public_get_json(url)
            return {"host": host, "card": payload}
        except WBSourceError as exc:
            errors.append(str(exc))
            continue

    raise WBSourceError(
        f"Не удалось получить card.json для nmId {nm_id} ни с одного basket host. "
        f"Последняя ошибка: {errors[-1] if errors else 'нет деталей'}"
    )


def build_source_snapshot(
    summary: dict[str, Any],
    card_storage: dict[str, Any],
) -> dict[str, Any]:
    card = card_storage["card"]
    nm_id = int(summary["id"])
    vol, part = get_storage_segments(nm_id)
    photo_count = int(card.get("media", {}).get("photo_count", 0))
    characteristics = extract_characteristics(card.get("grouped_options", []))
    sizes_summary = build_sizes_summary(summary.get("sizes", []))

    return {
        "nmId": nm_id,
        "imtId": card.get("imt_id"),
        "title": card.get("imt_name") or summary.get("name"),
        "slug": card.get("slug"),
        "brand": summary.get("brand"),
        "supplier": summary.get("supplier"),
        "vendorCode": card.get("vendor_code"),
        "description": card.get("description", "").strip(),
        "subjectId": card.get("data", {}).get("subject_id") or summary.get("subjectId"),
        "subjectName": card.get("subj_name") or summary.get("entity"),
        "subjectRootName": card.get("subj_root_name"),
        "subjectParentId": summary.get("subjectParentId"),
        "basketHost": card_storage["host"],
        "basketPath": f"/vol{vol}/part{part}/{nm_id}",
        "vol": vol,
        "part": part,
        "colors": _normalize_colors(summary.get("colors", [])),
        "photoCount": photo_count,
        "photos": build_photo_urls(card_storage["host"], nm_id, photo_count),
        "hasVideo": bool(card.get("media", {}).get("has_video")),
        "price": infer_source_price(sizes_summary),
        "sizesSummary": sizes_summary,
        "characteristicsCount": len(characteristics),
        "characteristics": characteristics,
        "contents": _normalize_contents(card.get("contents")),
    }


def build_template_snapshot(
    subject_id: int,
    source_characteristics: list[dict[str, Any]],
) -> dict[str, Any]:
    template_response = fetch_subject_characteristics(subject_id)
    template_characteristics = template_response.get("data", [])
    return summarize_template_snapshot(subject_id, template_characteristics, source_characteristics)


def summarize_template_snapshot(
    subject_id: int,
    template_characteristics: list[dict[str, Any]],
    source_characteristics: list[dict[str, Any]],
) -> dict[str, Any]:
    template_names = {item.get("name", "").strip(): item for item in template_characteristics}
    source_names = {item["name"] for item in source_characteristics}

    matched_names = sorted(name for name in source_names if name in template_names)
    unmatched_source_names = sorted(name for name in source_names if name not in template_names)
    required_missing = sorted(
        item.get("name", "")
        for item in template_characteristics
        if item.get("required") and item.get("name", "").strip() not in source_names
    )

    return {
        "subjectId": subject_id,
        "totalCharacteristics": len(template_characteristics),
        "requiredCount": sum(1 for item in template_characteristics if item.get("required")),
        "matchedCount": len(matched_names),
        "matchedNames": matched_names,
        "unmatchedSourceNames": unmatched_source_names,
        "requiredMissingNames": required_missing,
        "items": [
            {
                "id": item.get("charcID"),
                "name": item.get("name"),
                "required": bool(item.get("required")),
                "charcType": item.get("charcType"),
                "unitName": item.get("unitName"),
                "maxCount": item.get("maxCount"),
            }
            for item in template_characteristics
        ],
    }


def get_storage_segments(nm_id: int) -> tuple[int, int]:
    return nm_id // 100000, nm_id // 1000


def get_basket_host_index(nm_id: int) -> int:
    vol = nm_id // 100000
    thresholds = (
        143,
        287,
        431,
        719,
        1007,
        1061,
        1115,
        1169,
        1313,
        1601,
        1655,
        1919,
        2045,
        2189,
        2405,
        2621,
        2837,
        3053,
        3269,
        3485,
        3701,
        3917,
        4133,
        4349,
        4565,
        4877,
        5189,
        5501,
        5813,
        6125,
        6437,
        6749,
        7061,
        7373,
        7685,
        7997,
        8309,
        8741,
        9173,
        9605,
        10373,
        11141,
        11909,
    )
    for index, upper_bound in enumerate(thresholds, start=1):
        if vol <= upper_bound:
            return index
    return MAX_BASKET_HOST_INDEX


def get_basket_host_candidates(nm_id: int) -> list[str]:
    preferred_index = get_basket_host_index(nm_id)
    preferred_host = f"https://basket-{preferred_index:02d}.wbbasket.ru"
    return [preferred_host, *(host for host in BASKET_HOSTS if host != preferred_host)]


def build_photo_urls(host: str, nm_id: int, photo_count: int) -> list[str]:
    vol, part = get_storage_segments(nm_id)
    return [
        f"{host}/vol{vol}/part{part}/{nm_id}/images/big/{index}.webp"
        for index in range(1, photo_count + 1)
    ]


def build_sizes_summary(public_sizes: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    summary: list[dict[str, Any]] = []
    for size in public_sizes:
        summary.append(
            {
                "techSize": str(size.get("origName", "")).strip(),
                "wbSize": str(size.get("name", "")).strip(),
                "sourcePrice": normalize_public_price(
                    (size.get("price") or {}).get("product")
                ),
            }
        )
    return summary


def infer_source_price(sizes_summary: list[dict[str, Any]]) -> int | None:
    for item in sizes_summary:
        value = item.get("sourcePrice")
        if isinstance(value, int) and value > 0:
            return value
    return None


def normalize_public_price(value: Any) -> int | None:
    try:
        amount = int(value)
    except (TypeError, ValueError):
        return None
    if amount <= 0:
        return None
    return int(amount / 100)


def extract_characteristics(grouped_options: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    extracted: list[dict[str, Any]] = []
    for group in grouped_options:
        group_name = group.get("group_name", "")
        for option in group.get("options", []):
            name = str(option.get("name", "")).strip()
            value = str(option.get("value", "")).strip()
            if not name or not value:
                continue
            extracted.append(
                {
                    "group": group_name,
                    "name": name,
                    "value": value,
                    "charcType": option.get("charc_type"),
                    "isVariable": bool(option.get("is_variable", False)),
                }
            )
    return extracted


def format_characteristics_text(characteristics: list[dict[str, Any]]) -> str:
    lines = []
    for item in characteristics:
        group = item.get("group", "").strip()
        prefix = f"[{group}] " if group else ""
        lines.append(f"{prefix}{item['name']}: {item['value']}")
    return "\n".join(lines)


def parse_characteristics_text(text: str) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or ":" not in line:
            continue

        group = ""
        if line.startswith("[") and "]" in line:
            prefix, remainder = line.split("]", 1)
            group = prefix[1:].strip()
            line = remainder.strip()

        if ":" not in line:
            continue
        name, value = line.split(":", 1)
        if not name.strip() or not value.strip():
            continue
        parsed.append(
            {
                "group": group,
                "name": name.strip(),
                "value": value.strip(),
                "charcType": None,
                "isVariable": False,
            }
        )
    return parsed


def _normalize_colors(colors: Iterable[dict[str, Any]]) -> list[str]:
    return [str(item.get("name", "")).strip() for item in colors if item.get("name")]


def _normalize_contents(contents: Any) -> list[str]:
    if isinstance(contents, list):
        return [str(item).strip() for item in contents if str(item).strip()]
    if isinstance(contents, str) and contents.strip():
        return [contents.strip()]
    return []


def _read_cached_payload(
    cache: dict[int, tuple[float, dict[str, Any]]],
    nm_id: int,
) -> dict[str, Any] | None:
    cached = cache.get(nm_id)
    if not cached:
        return None
    cached_at, payload = cached
    if time.time() - cached_at > SOURCE_CACHE_TTL_SECONDS:
        cache.pop(nm_id, None)
        return None
    return copy.deepcopy(payload)


def _write_cached_payload(
    cache: dict[int, tuple[float, dict[str, Any]]],
    nm_id: int,
    payload: dict[str, Any],
) -> None:
    cache[nm_id] = (time.time(), copy.deepcopy(payload))


def _hydrate_cached_request(
    payload: dict[str, Any],
    raw_value: str,
    normalized_url: str,
    resolver: str,
) -> dict[str, Any]:
    payload["input"] = raw_value.strip()
    payload["normalizedUrl"] = normalized_url
    payload["resolver"] = resolver
    return payload


def _public_get_json(url: str) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://www.wildberries.ru/",
        },
        method="GET",
    )
    attempts = 3
    host = urlparse(url).netloc or url
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise WBSourceError(f"{exc.code} {exc.reason} for {url}") from exc
        except urllib.error.URLError as exc:
            last_error = exc
            if attempt < attempts and _is_dns_resolution_error(exc.reason):
                time.sleep(0.35 * attempt)
                continue
            raise WBSourceError(_format_public_connection_error(host, exc.reason)) from exc

    if last_error is not None:
        raise WBSourceError(_format_public_connection_error(host, getattr(last_error, "reason", last_error)))
    raise WBSourceError(f"Не удалось подключиться к public WB source: {host}")


def _fetch_binary_as_base64(url: str) -> tuple[str, str]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://www.wildberries.ru/",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            mime_type = response.headers.get("Content-Type") or "image/webp"
            data = base64.b64encode(response.read()).decode("ascii")
    except urllib.error.HTTPError as exc:
        raise WBSourceError(f"{exc.code} {exc.reason} for {url}") from exc
    except urllib.error.URLError as exc:
        raise WBSourceError(f"Не удалось загрузить source image: {exc.reason}") from exc
    return mime_type, data


def _is_dns_resolution_error(reason: Any) -> bool:
    if isinstance(reason, socket.gaierror):
        return reason.errno in RETRYABLE_DNS_ERRNOS or "getaddrinfo failed" in str(reason).lower()
    if isinstance(reason, OSError):
        return getattr(reason, "errno", None) in RETRYABLE_DNS_ERRNOS or "getaddrinfo failed" in str(reason).lower()
    return "getaddrinfo failed" in str(reason).lower()


def _format_public_connection_error(host: str, reason: Any) -> str:
    reason_text = str(reason)
    if _is_dns_resolution_error(reason):
        return (
            f"Не удалось подключиться к public WB source: DNS не резолвит {host}. "
            f"Причина: {reason_text}. Повторите запрос через несколько секунд."
        )
    return f"Не удалось подключиться к public WB source {host}: {reason_text}"
