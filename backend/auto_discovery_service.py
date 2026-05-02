from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import quote
import urllib.error
import urllib.request

from backend.workflow_logger import collect_seen_catalog_nm_ids
from backend.wb_source import WBSourceError


PUBLIC_SEARCH_BASE = "https://u-search.wb.ru/exactmatch/ru/common/v18/search"
PUBLIC_SEARCH_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.wildberries.ru/",
}
AUTO_DISCOVERY_MAX_ITEMS = 10
AUTO_DISCOVERY_QUERY_PRESETS = {
    "headphones": "беспроводные наушники для iphone android",
    "smartwatch": "смарт часы для iphone android",
}
AUTO_DISCOVERY_BLOCKLIST_TERMS = {
    "airpods",
    "air pods",
    "apods",
    "a pods",
    "pods",
    "apple watch",
    "applewatch",
    "iwatch",
    "apple",
    "jbl",
    "samsung",
    "xiaomi",
    "redmi",
    "huawei",
    "honor",
    "sony",
    "marshall",
    "amazfit",
    "realme",
    "nothing",
}
AUTO_DISCOVERY_ENTITY_ALLOWLIST = {
    "headphones": ("наушники",),
    "smartwatch": ("часы",),
}
AUTO_DISCOVERY_BLOCKLIST_PATTERNS = (
    re.compile(r"\bair\s*(?:pro|\d)\b", re.IGNORECASE),
    re.compile(r"\bultra\s*watch\b", re.IGNORECASE),
    re.compile(r"\bwatch\s*(?:8|9|10|ultra)\b", re.IGNORECASE),
    re.compile(r"\bseries\s*(?:8|9|10)\b", re.IGNORECASE),
)


class AutoDiscoveryError(RuntimeError):
    """Raised when public auto discovery cannot collect candidates."""


def discover_generic_catalog_urls(
    category: str = "both",
    limit: int = AUTO_DISCOVERY_MAX_ITEMS,
    excluded_nm_ids: set[int] | None = None,
) -> dict[str, Any]:
    normalized_category = normalize_discovery_category(category)
    normalized_limit = max(1, min(int(limit), AUTO_DISCOVERY_MAX_ITEMS))
    queries = build_discovery_queries(normalized_category)

    candidates: list[dict[str, Any]] = []
    seen_nm_ids = set(collect_seen_catalog_nm_ids())
    if excluded_nm_ids:
        seen_nm_ids.update(int(item) for item in excluded_nm_ids)
    skipped_known_count = 0
    for query_category, query_text in queries:
        search_results = fetch_public_search_results(query_text)
        filtered = filter_discovery_candidates(search_results, query_category)
        for item in filtered:
            nm_id = int(item["nmId"])
            if nm_id in seen_nm_ids:
                skipped_known_count += 1
                continue
            seen_nm_ids.add(nm_id)
            candidates.append(item)
            if len(candidates) >= normalized_limit:
                break
        if len(candidates) >= normalized_limit:
            break
        time.sleep(0.4)

    if not candidates:
        raise AutoDiscoveryError(
            "Не удалось подобрать generic-кандидатов без брендовых маркеров. "
            "Попробуйте ручную очередь или повторите запрос позже."
        )

    return {
        "category": normalized_category,
        "limit": normalized_limit,
        "count": len(candidates),
        "skippedKnownCount": skipped_known_count,
        "urls": [item["url"] for item in candidates],
        "items": candidates,
        "blocklistTerms": sorted(AUTO_DISCOVERY_BLOCKLIST_TERMS),
    }


def normalize_discovery_category(category: str) -> str:
    normalized = str(category).strip().lower()
    if normalized in {"headphones", "smartwatch", "both"}:
        return normalized
    return "both"


def build_discovery_queries(category: str) -> list[tuple[str, str]]:
    if category == "headphones":
        return [("headphones", AUTO_DISCOVERY_QUERY_PRESETS["headphones"])]
    if category == "smartwatch":
        return [("smartwatch", AUTO_DISCOVERY_QUERY_PRESETS["smartwatch"])]
    return [
        ("headphones", AUTO_DISCOVERY_QUERY_PRESETS["headphones"]),
        ("smartwatch", AUTO_DISCOVERY_QUERY_PRESETS["smartwatch"]),
    ]


def fetch_public_search_results(query: str, page: int = 1) -> list[dict[str, Any]]:
    encoded_query = quote(query)
    url = (
        f"{PUBLIC_SEARCH_BASE}?ab_testing=false&appType=1&curr=rub&dest=-1257786"
        f"&inheritFilters=false&lang=ru&page={max(1, int(page))}&query={encoded_query}"
        "&resultset=catalog&sort=popular&spp=0&suppressSpellcheck=false"
    )
    request = urllib.request.Request(url, headers=PUBLIC_SEARCH_HEADERS, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise AutoDiscoveryError(
            f"WB public search вернул {exc.code} {exc.reason}: {body[:180]}"
        ) from exc
    except urllib.error.URLError as exc:
        raise AutoDiscoveryError(f"Не удалось подключиться к WB public search: {exc.reason}") from exc

    products = payload.get("products", [])
    if not isinstance(products, list):
        raise AutoDiscoveryError("WB public search вернул неожиданный формат candidates.")
    return [item for item in products if isinstance(item, dict)]


def filter_discovery_candidates(
    products: list[dict[str, Any]],
    query_category: str,
) -> list[dict[str, Any]]:
    allowed_entity_terms = AUTO_DISCOVERY_ENTITY_ALLOWLIST.get(query_category, ())
    results: list[dict[str, Any]] = []
    for product in products:
        nm_id = product.get("id")
        try:
            normalized_nm_id = int(nm_id)
        except (TypeError, ValueError):
            continue

        title = str(product.get("name", "")).strip()
        brand = str(product.get("brand", "")).strip()
        supplier = str(product.get("supplier", "")).strip()
        entity = str(product.get("entity", "")).strip()
        haystack = normalize_discovery_text(" ".join([title, brand, supplier, entity]))

        if any(normalize_discovery_text(term) in haystack for term in AUTO_DISCOVERY_BLOCKLIST_TERMS):
            continue
        if any(pattern.search(haystack) for pattern in AUTO_DISCOVERY_BLOCKLIST_PATTERNS):
            continue
        if allowed_entity_terms and not any(term in entity.lower() for term in allowed_entity_terms):
            continue

        results.append(
            {
                "nmId": normalized_nm_id,
                "url": f"https://global.wildberries.ru/catalog/{normalized_nm_id}/detail.aspx",
                "title": title,
                "brand": brand,
                "supplier": supplier,
                "entity": entity,
                "queryCategory": query_category,
                "query": AUTO_DISCOVERY_QUERY_PRESETS.get(query_category, ""),
                "subjectId": product.get("subjectId"),
                "subjectParentId": product.get("subjectParentId"),
                "rating": product.get("reviewRating") or product.get("rating"),
                "feedbacks": product.get("feedbacks") or product.get("nmFeedbacks"),
            }
        )
    return results


def normalize_discovery_text(value: str) -> str:
    normalized = str(value).lower()
    for symbol in (".", ",", ";", ":", "/", "\\", "-", "_", "(", ")", "[", "]", "{", "}", "+"):
        normalized = normalized.replace(symbol, " ")
    return " ".join(normalized.split())
