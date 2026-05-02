from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import socket
import threading
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from backend.kaspi_attach_rules import extract_product_code_from_url, extract_product_schema
from backend.kaspi_pricing_cloud_feed_service import (
    get_kaspi_pricing_cloud_feed_url,
    is_kaspi_pricing_cloud_feed_mode_enabled,
    mirror_kaspi_pricing_feed,
)


ROOT_DIR = Path(__file__).resolve().parent.parent
KASPI_PRICING_STATE_PATH = ROOT_DIR / "output" / "kaspi_pricing_state.json"
KASPI_PRICING_FEED_PATH = ROOT_DIR / "output" / "kaspi_pricefeed.xml"
KASPI_PRICING_FEED_URL = "/api/kaspi/pricing/feed.xml"
KASPI_PUBLIC_CARD_PREFIX = "https://kaspi.kz/shop/p/"
KASPI_SHORT_LINK_PREFIX = "https://l.kaspi.kz/shop/"
KASPI_GROUP_ASSIGNMENT_URL_PATTERN = re.compile(
    r"https?://kaspi\.kz/shop/p/\S+|https?://l\.kaspi\.kz/shop/\S+",
    re.IGNORECASE,
)
KASPI_PUBLIC_OFFERS_URL_TEMPLATE = "https://kaspi.kz/yml/offer-view/offers/{product_id}"
KASPI_PRICING_CITY_ID = "750000000"
KASPI_PRICING_OWN_MERCHANT_NAME = "MiraCYL"
KASPI_PRICING_TIMEOUT_SECONDS = 20
KASPI_PRICING_MAX_WORKERS = 6
KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES = 2
KASPI_PRICING_AUTO_MIN_INTERVAL_MINUTES = 1
KASPI_SHOPPING_NAMESPACE = "kaspiShopping"
XML_NAMESPACES = {
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
EDITABLE_PRODUCT_FIELDS = {
    "group",
    "enabled",
    "minPrice",
    "maxPrice",
    "step",
    "publicCardUrl",
}
KASPI_PRICING_AUTO_LOCK = threading.RLock()
KASPI_PRICING_STATE_LOCK = threading.RLock()
KASPI_PRICING_AUTO_STOP_EVENT = threading.Event()
KASPI_PRICING_AUTO_THREAD: threading.Thread | None = None
KASPI_PRICING_AUTO_STATE: dict[str, Any] = {
    "enabled": False,
    "status": "stopped",
    "groupQuery": "",
    "intervalMinutes": KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES,
    "startedAt": None,
    "stoppedAt": None,
    "lastRunAt": None,
    "nextRunAt": None,
    "lastCheckedCount": 0,
    "lastChangedCount": 0,
    "lastNewChangedCount": 0,
    "lastPushedCount": 0,
    "lastPushFailedCount": 0,
    "lastPushSkippedCount": 0,
    "lastFeedGeneratedAt": None,
    "lastFeedUrl": KASPI_PRICING_FEED_URL,
    "lastError": "",
    "runInProgress": False,
}
KASPI_PRICING_AUTO_STATE_KEY = "autoCycle"


class KaspiPricingError(RuntimeError):
    """Raised when Kaspi pricing module cannot continue."""


def list_kaspi_pricing_products(
    group_query: str = "",
    search_query: str = "",
    include_items: bool = True,
) -> dict[str, Any]:
    state = _load_state()
    products = state["products"]
    lowered_group_query = str(group_query or "").strip().lower()
    lowered_search_query = str(search_query or "").strip().lower()

    filtered_items: list[dict[str, Any]] = []
    visible_count = 0
    visible_enabled_count = 0
    visible_with_card_url_count = 0
    visible_pending_changed_count = 0
    for item in products:
        if not _matches_product_filters(item, lowered_group_query, lowered_search_query):
            continue
        visible_count += 1
        if item.get("enabled") is True:
            visible_enabled_count += 1
        if str(item.get("publicCardUrl") or "").strip():
            visible_with_card_url_count += 1
        current_price = item.get("currentPrice")
        suggested_price = item.get("suggestedPrice")
        if (
            isinstance(current_price, int)
            and current_price > 0
            and isinstance(suggested_price, int)
            and suggested_price > 0
            and suggested_price != current_price
        ):
            visible_pending_changed_count += 1
        if include_items:
            filtered_items.append(_public_product_view(item))

    groups = sorted(
        {
            str(item.get("group") or "").strip()
            for item in products
            if str(item.get("group") or "").strip()
        }
    )
    return {
        "company": state.get("company", ""),
        "merchantId": state.get("merchantId", ""),
        "importedAt": state.get("importedAt"),
        "lastRepricedAt": state.get("lastRepricedAt"),
        "feedUrl": KASPI_PRICING_FEED_URL,
        "groupQuery": str(group_query or "").strip(),
        "searchQuery": str(search_query or "").strip(),
        "counts": {
            "total": len(products),
            "visible": visible_count,
            "visibleEnabled": visible_enabled_count,
            "visibleWithCardUrl": visible_with_card_url_count,
            "visiblePendingChanged": visible_pending_changed_count,
            "enabled": sum(1 for item in products if item.get("enabled") is True),
            "withCardUrl": sum(1 for item in products if str(item.get("publicCardUrl") or "").strip()),
            "groups": len(groups),
        },
        "groups": groups,
        "items": filtered_items,
    }


def import_kaspi_pricing_catalog(xml_text: str, include_items: bool = True) -> dict[str, Any]:
    raw_xml = str(xml_text or "").strip()
    if not raw_xml:
        raise KaspiPricingError("Нужен XML прайс-лист Kaspi для импорта каталога.")

    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        raise KaspiPricingError("Не удалось разобрать XML прайс-лист Kaspi.") from exc

    if _local_name(root.tag) != "kaspi_catalog":
        raise KaspiPricingError("Корневой тег XML должен быть <kaspi_catalog>.")

    existing_state = _load_state()
    existing_by_sku = {
        str(item.get("sku") or "").strip(): item
        for item in existing_state["products"]
        if str(item.get("sku") or "").strip()
    }
    offers_parent = _find_child(root, "offers")
    if offers_parent is None:
        raise KaspiPricingError("В XML прайс-листе не найден блок <offers>.")

    imported_products: list[dict[str, Any]] = []
    seen_skus: set[str] = set()
    for offer in offers_parent:
        if _local_name(offer.tag) != "offer":
            continue
        parsed_product = _parse_offer(offer)
        sku = parsed_product["sku"]
        if sku in seen_skus:
            raise KaspiPricingError(f"В XML найден дублирующийся sku: {sku}")
        seen_skus.add(sku)
        imported_products.append(
            _merge_preserved_product_fields(parsed_product, existing_by_sku.get(sku))
        )

    if not imported_products:
        raise KaspiPricingError("XML прайс-лист не содержит товаров в блоке <offers>.")

    state = {
        "company": _child_text(root, "company"),
        "merchantId": _child_text(root, "merchantid"),
        "importedAt": _now_iso(),
        "lastRepricedAt": existing_state.get("lastRepricedAt"),
        "products": sorted(imported_products, key=lambda item: (item["model"].lower(), item["sku"])),
    }
    _save_state(state)
    return list_kaspi_pricing_products(include_items=include_items)


def save_kaspi_pricing_products(
    product_updates: list[dict[str, Any]],
    group_query: str = "",
    search_query: str = "",
    include_items: bool = True,
) -> dict[str, Any]:
    if not isinstance(product_updates, list) or not product_updates:
        raise KaspiPricingError("Нужен список товаров для сохранения правил repricing.")

    state = _load_state()
    products_by_sku = {
        str(item.get("sku") or "").strip(): item
        for item in state["products"]
    }
    updated_count = 0
    for raw_item in product_updates:
        if not isinstance(raw_item, dict):
            continue
        sku = str(raw_item.get("sku") or "").strip()
        if not sku or sku not in products_by_sku:
            continue
        current = products_by_sku[sku]
        current["group"] = str(raw_item.get("group") or "").strip()
        current["enabled"] = bool(raw_item.get("enabled"))
        current["minPrice"] = _normalize_optional_int(raw_item.get("minPrice"), "Минимальная цена")
        current["maxPrice"] = _normalize_optional_int(raw_item.get("maxPrice"), "Максимальная цена")
        current["step"] = _normalize_positive_int(
            raw_item.get("step", current.get("step") or 100),
            "Шаг repricing",
        )
        current["publicCardUrl"] = _normalize_public_card_url(
            str(raw_item.get("publicCardUrl") or "").strip(),
            allow_blank=True,
        )
        if (
            current["minPrice"] is not None
            and current["maxPrice"] is not None
            and current["minPrice"] > current["maxPrice"]
        ):
            raise KaspiPricingError(
                f"Для sku {sku} минимальная цена не может быть выше максимальной."
            )
        updated_count += 1

    _save_state(state)
    payload = list_kaspi_pricing_products(
        group_query=group_query,
        search_query=search_query,
        include_items=include_items,
    )
    payload["savedCount"] = updated_count
    return payload


def assign_kaspi_pricing_group(
    group_name: str,
    sku_values: str | list[str],
    group_query: str = "",
    search_query: str = "",
    include_items: bool = True,
) -> dict[str, Any]:
    normalized_group = str(group_name or "").strip()
    if not normalized_group:
        raise KaspiPricingError("Нужно указать название группы.")

    requested_entries = _parse_group_assignment_entries(sku_values)
    if not requested_entries:
        raise KaspiPricingError("Нужен хотя бы один SKU или ссылка Kaspi для присвоения группы.")

    state = _load_state()
    products_by_sku = {
        str(item.get("sku") or "").strip(): item
        for item in state["products"]
        if str(item.get("sku") or "").strip()
    }
    assigned_skus: set[str] = set()
    missing_skus: list[str] = []
    for entry in requested_entries:
        products = _resolve_group_assignment_products(entry, products_by_sku)
        if not products:
            missing_skus.append(
                entry.get("sku")
                or entry.get("productCode")
                or entry.get("publicCardUrl")
                or ""
            )
            continue
        for product in products:
            sku = str(product.get("sku") or "").strip()
            product["group"] = normalized_group
            if entry.get("publicCardUrl"):
                product["publicCardUrl"] = _normalize_public_card_url(entry["publicCardUrl"])
            if sku:
                assigned_skus.add(sku)

    if not assigned_skus:
        raise KaspiPricingError(_build_group_assignment_not_found_message(missing_skus))

    _save_state(state)
    payload = list_kaspi_pricing_products(
        group_query=group_query,
        search_query=search_query,
        include_items=include_items,
    )
    payload["assignedCount"] = len(assigned_skus)
    payload["missingSkus"] = missing_skus
    payload["groupName"] = normalized_group
    return payload


def delete_kaspi_pricing_group(
    group_name: str,
    include_items: bool = True,
) -> dict[str, Any]:
    normalized_group = str(group_name or "").strip()
    if not normalized_group:
        raise KaspiPricingError("Нужно указать группу для удаления.")
    lowered_group = normalized_group.lower()

    should_stop_auto = False
    with KASPI_PRICING_AUTO_LOCK:
        auto_group = str(KASPI_PRICING_AUTO_STATE.get("groupQuery") or "").strip().lower()
        if auto_group == lowered_group and KASPI_PRICING_AUTO_STATE.get("enabled") is True:
            if KASPI_PRICING_AUTO_STATE.get("runInProgress") is True:
                raise KaspiPricingError(
                    f'Группа "{normalized_group}" сейчас проверяется автоциклом. '
                    "Дождитесь завершения или остановите автоцикл."
                )
            should_stop_auto = True

    state = _load_state()
    deleted_count = 0
    for item in state["products"]:
        if str(item.get("group") or "").strip().lower() != lowered_group:
            continue
        item["group"] = ""
        deleted_count += 1

    if deleted_count <= 0:
        raise KaspiPricingError(f'Группа "{normalized_group}" не найдена.')

    _save_state(state)
    if should_stop_auto:
        stop_kaspi_pricing_auto_cycle()

    payload = list_kaspi_pricing_products(include_items=include_items)
    payload["deletedGroup"] = normalized_group
    payload["deletedCount"] = deleted_count
    payload["autoStopped"] = should_stop_auto
    return payload


def remove_kaspi_pricing_group_items(
    group_name: str,
    sku_values: str | list[str],
    include_items: bool = True,
) -> dict[str, Any]:
    normalized_group = str(group_name or "").strip()
    if not normalized_group:
        raise KaspiPricingError("Нужно указать группу для удаления SKU.")
    skus = _parse_sku_values(sku_values)
    if not skus:
        raise KaspiPricingError("Нужно указать хотя бы один SKU для удаления из группы.")

    lowered_group = normalized_group.lower()
    with KASPI_PRICING_AUTO_LOCK:
        auto_group = str(KASPI_PRICING_AUTO_STATE.get("groupQuery") or "").strip().lower()
        if (
            auto_group == lowered_group
            and KASPI_PRICING_AUTO_STATE.get("enabled") is True
            and KASPI_PRICING_AUTO_STATE.get("runInProgress") is True
        ):
            raise KaspiPricingError(
                f'Группа "{normalized_group}" сейчас проверяется автоциклом. '
                "Дождитесь завершения или остановите автоцикл."
            )

    state = _load_state()
    removed_skus: list[str] = []
    missing_skus: list[str] = []
    products_by_sku = {
        str(item.get("sku") or "").strip(): item
        for item in state["products"]
        if str(item.get("sku") or "").strip()
    }

    for sku in skus:
        item = products_by_sku.get(sku)
        if not item or str(item.get("group") or "").strip().lower() != lowered_group:
            missing_skus.append(sku)
            continue
        item["group"] = ""
        removed_skus.append(sku)

    if not removed_skus:
        raise KaspiPricingError("Ни один SKU из списка не найден в выбранной группе.")

    _save_state(state)
    payload = list_kaspi_pricing_products(
        group_query=normalized_group,
        search_query="",
        include_items=include_items,
    )
    payload["groupName"] = normalized_group
    payload["removedCount"] = len(removed_skus)
    payload["removedSkus"] = removed_skus
    payload["missingSkus"] = missing_skus
    return payload


def normalize_kaspi_pricing_public_card_urls(
    group_query: str = "",
    search_query: str = "",
    include_items: bool = True,
) -> dict[str, Any]:
    state = _load_state()
    lowered_group_query = str(group_query or "").strip().lower()
    lowered_search_query = str(search_query or "").strip().lower()

    normalized_count = 0
    skipped_count = 0
    for item in state["products"]:
        if not _matches_product_filters(item, lowered_group_query, lowered_search_query):
            continue
        current_url = str(item.get("publicCardUrl") or "").strip()
        if not current_url:
            continue
        try:
            normalized_url = _normalize_public_card_url(current_url)
        except KaspiPricingError:
            skipped_count += 1
            continue
        if normalized_url != current_url:
            item["publicCardUrl"] = normalized_url
            normalized_count += 1

    if normalized_count:
        _save_state(state)

    payload = list_kaspi_pricing_products(
        group_query=group_query,
        search_query=search_query,
        include_items=include_items,
    )
    payload["normalizedCount"] = normalized_count
    payload["skippedCount"] = skipped_count
    return payload


def apply_kaspi_pricing_bulk_rules(
    *,
    group_query: str = "",
    search_query: str = "",
    enabled: bool | None = None,
    min_price: Any = None,
    max_price: Any = None,
    step: Any = None,
    include_items: bool = True,
) -> dict[str, Any]:
    normalized_group_query = str(group_query or "").strip()
    normalized_search_query = str(search_query or "").strip()
    lowered_group_query = normalized_group_query.lower()
    lowered_search_query = normalized_search_query.lower()
    if not lowered_group_query and not lowered_search_query:
        raise KaspiPricingError("Сначала выберите группу или задайте поиск для массового правила.")

    normalized_min_price = _normalize_optional_int(min_price, "Минимальная цена")
    normalized_max_price = _normalize_optional_int(max_price, "Максимальная цена")
    normalized_step = (
        _normalize_positive_int(step, "Снижение ниже рынка")
        if step not in ("", None)
        else None
    )
    if (
        normalized_min_price is not None
        and normalized_max_price is not None
        and normalized_min_price > normalized_max_price
    ):
        raise KaspiPricingError("Минимальная цена не может быть выше максимальной.")

    state = _load_state()
    updated_count = 0
    for item in state["products"]:
        if not _matches_product_filters(item, lowered_group_query, lowered_search_query):
            continue
        if enabled is not None:
            item["enabled"] = bool(enabled)
        item["minPrice"] = normalized_min_price
        item["maxPrice"] = normalized_max_price
        if normalized_step is not None:
            item["step"] = normalized_step
        updated_count += 1

    if updated_count <= 0:
        raise KaspiPricingError("По выбранной группе или поиску не найдено SKU.")

    _save_state(state)
    payload = list_kaspi_pricing_products(
        group_query=normalized_group_query,
        search_query=normalized_search_query,
        include_items=include_items,
    )
    payload["updatedCount"] = updated_count
    return payload


def refresh_kaspi_pricing_market_snapshot(
    group_query: str = "",
    search_query: str = "",
    include_items: bool = True,
) -> dict[str, Any]:
    state = _load_state()
    products = state["products"]
    lowered_group_query = str(group_query or "").strip().lower()
    lowered_search_query = str(search_query or "").strip().lower()
    checked_count = 0
    changed_count = 0
    checked_at = _now_iso()
    candidates: list[dict[str, Any]] = []
    base_prices_by_sku: dict[str, int | None] = {}
    for item in products:
        if not _matches_product_filters(item, lowered_group_query, lowered_search_query):
            continue
        base_prices_by_sku[str(item.get("sku") or "")] = _effective_current_price(item)
        item["marketPrice"] = None
        item["marketSeller"] = ""
        item["marketMerchantId"] = ""
        item["marketMerchantSku"] = ""
        item["competitorPrice"] = None
        item["competitorSeller"] = ""
        item["competitorMerchantId"] = ""
        item["competitorMerchantSku"] = ""
        item["ownOfferPrice"] = None
        item["ownOfferIsLowest"] = False
        item["ownOfferPosition"] = None
        item["offerCount"] = None
        item["suggestedPrice"] = None
        item["monitorError"] = ""
        item["lastCheckAt"] = checked_at
        public_card_url = str(item.get("publicCardUrl") or "").strip()
        product_code = _extract_product_code_from_sku(item.get("sku"))
        if not public_card_url and not product_code:
            continue
        checked_count += 1
        candidates.append(
            {
                "item": item,
                "publicCardUrl": public_card_url,
                "productCode": product_code,
            }
        )

    if candidates:
        worker_count = min(KASPI_PRICING_MAX_WORKERS, len(candidates))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            future_to_item = {
                executor.submit(_fetch_market_snapshot_for_candidate, candidate): candidate["item"]
                for candidate in candidates
            }
            for future in as_completed(future_to_item):
                item = future_to_item[future]
                try:
                    market_snapshot = future.result()
                except KaspiPricingError as exc:
                    item["monitorError"] = str(exc)
                    continue

                market_price = market_snapshot["marketPrice"]
                item["marketPrice"] = market_price
                item["marketSeller"] = market_snapshot.get("marketSeller") or ""
                item["marketMerchantId"] = market_snapshot.get("marketMerchantId") or ""
                item["marketMerchantSku"] = market_snapshot.get("marketMerchantSku") or ""
                item["competitorPrice"] = market_snapshot.get("competitorPrice")
                item["competitorSeller"] = market_snapshot.get("competitorSeller") or ""
                item["competitorMerchantId"] = market_snapshot.get("competitorMerchantId") or ""
                item["competitorMerchantSku"] = market_snapshot.get("competitorMerchantSku") or ""
                item["ownOfferPrice"] = market_snapshot.get("ownOfferPrice")
                item["ownOfferIsLowest"] = market_snapshot.get("ownOfferIsLowest") is True
                item["ownOfferPosition"] = market_snapshot.get("ownOfferPosition")
                item["offerCount"] = market_snapshot.get("offerCount")
                public_own_offer_price = _normalize_price_string(item["ownOfferPrice"])
                if public_own_offer_price is not None:
                    item["currentPrice"] = public_own_offer_price
                    if (
                        item.get("lastPricePushPrice") == public_own_offer_price
                        and str(item.get("lastPricePushStatus") or "").strip().lower()
                        in {"submitted", "accepted", "pushed"}
                    ):
                        item["lastPricePushStatus"] = "applied"
                        item["lastPricePushError"] = ""
                        item["lastPricePushApplyBefore"] = None
                    base_current_price = public_own_offer_price
                else:
                    base_current_price = base_prices_by_sku.get(str(item.get("sku") or ""))
                if not item.get("enabled"):
                    continue
                target_market_price = (
                    item["competitorPrice"]
                    if item["ownOfferIsLowest"]
                    else market_price
                )
                if item["ownOfferIsLowest"] and target_market_price is None:
                    suggested_price = base_current_price
                else:
                    suggested_price = _suggest_repricing_price(
                        current_price=base_current_price,
                        original_price=item.get("currentPrice"),
                        market_price=target_market_price,
                        min_price=item.get("minPrice"),
                        max_price=item.get("maxPrice"),
                        step=item.get("step") or 100,
                    )
                item["suggestedPrice"] = suggested_price
                if suggested_price is not None and suggested_price != base_current_price:
                    changed_count += 1

    state["lastRepricedAt"] = _now_iso()
    _save_state(state)
    payload = list_kaspi_pricing_products(
        group_query=group_query,
        search_query=search_query,
        include_items=include_items,
    )
    payload["checkedCount"] = checked_count
    payload["changedCount"] = changed_count
    payload["pendingChangedCount"] = _count_pending_feed_changes(
        state,
        lowered_group_query=lowered_group_query,
        lowered_search_query=lowered_search_query,
    )
    return payload


def get_kaspi_pricing_auto_status() -> dict[str, Any]:
    with KASPI_PRICING_AUTO_LOCK:
        _sync_auto_thread_status_locked()
        return copy.deepcopy(KASPI_PRICING_AUTO_STATE)


def restore_kaspi_pricing_auto_cycle_if_configured() -> dict[str, Any]:
    config = _load_persisted_auto_cycle_config()
    if config.get("enabled") is not True:
        return get_kaspi_pricing_auto_status()

    group_query = str(config.get("groupQuery") or "").strip()
    if not group_query:
        return get_kaspi_pricing_auto_status()

    interval_minutes = config.get("intervalMinutes") or KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES
    try:
        return start_kaspi_pricing_auto_cycle(group_query, interval_minutes)
    except KaspiPricingError as exc:
        with KASPI_PRICING_AUTO_LOCK:
            KASPI_PRICING_AUTO_STATE.update(
                {
                    "enabled": False,
                    "status": "error",
                    "groupQuery": group_query,
                    "intervalMinutes": interval_minutes,
                    "stoppedAt": _now_iso(),
                    "nextRunAt": None,
                    "lastError": str(exc),
                    "runInProgress": False,
                }
            )
            status = copy.deepcopy(KASPI_PRICING_AUTO_STATE)
        _persist_auto_cycle_config(status)
        return status


def start_kaspi_pricing_auto_cycle(
    group_query: str,
    interval_minutes: Any = KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES,
) -> dict[str, Any]:
    global KASPI_PRICING_AUTO_STOP_EVENT, KASPI_PRICING_AUTO_THREAD

    normalized_group = _normalize_auto_group_query(group_query)
    normalized_interval = _normalize_auto_interval_minutes(interval_minutes)
    _validate_auto_group_has_products(normalized_group)

    thread_to_join: threading.Thread | None = None
    with KASPI_PRICING_AUTO_LOCK:
        if _auto_thread_alive_locked():
            if KASPI_PRICING_AUTO_STATE.get("runInProgress") is True:
                current_group = str(KASPI_PRICING_AUTO_STATE.get("groupQuery") or "").strip()
                raise KaspiPricingError(
                    "Автоцикл сейчас выполняет проверку"
                    + (f' группы "{current_group}".' if current_group else ".")
                    + " Дождитесь завершения и повторите запуск."
                )
            KASPI_PRICING_AUTO_STOP_EVENT.set()
            thread_to_join = KASPI_PRICING_AUTO_THREAD

    if thread_to_join and thread_to_join.is_alive():
        thread_to_join.join(timeout=2.0)

    with KASPI_PRICING_AUTO_LOCK:
        if KASPI_PRICING_AUTO_THREAD is thread_to_join and (
            thread_to_join is None or not thread_to_join.is_alive()
        ):
            KASPI_PRICING_AUTO_THREAD = None
        if _auto_thread_alive_locked():
            current_group = str(KASPI_PRICING_AUTO_STATE.get("groupQuery") or "").strip()
            raise KaspiPricingError(
                "Не удалось остановить текущий автоцикл"
                + (f' группы "{current_group}".' if current_group else ".")
                + " Повторите запуск через несколько секунд."
            )
        KASPI_PRICING_AUTO_STOP_EVENT = threading.Event()
        started_at = _now_iso()
        KASPI_PRICING_AUTO_STATE.update(
            {
                "enabled": True,
                "status": "waiting",
                "groupQuery": normalized_group,
                "intervalMinutes": normalized_interval,
                "startedAt": started_at,
                "stoppedAt": None,
                "lastRunAt": None,
                "nextRunAt": started_at,
                "lastCheckedCount": 0,
                "lastChangedCount": 0,
                "lastNewChangedCount": 0,
                "lastPushedCount": 0,
                "lastPushFailedCount": 0,
                "lastPushSkippedCount": 0,
                "lastFeedGeneratedAt": None,
                "lastFeedUrl": KASPI_PRICING_FEED_URL,
                "lastError": "",
                "runInProgress": False,
            }
        )
        KASPI_PRICING_AUTO_THREAD = threading.Thread(
            target=_run_kaspi_pricing_auto_loop,
            args=(KASPI_PRICING_AUTO_STOP_EVENT,),
            daemon=True,
            name="kaspi-pricing-auto-cycle",
        )
        KASPI_PRICING_AUTO_THREAD.start()
        status = copy.deepcopy(KASPI_PRICING_AUTO_STATE)

    _persist_auto_cycle_config(status)
    return status


def stop_kaspi_pricing_auto_cycle() -> dict[str, Any]:
    global KASPI_PRICING_AUTO_THREAD

    thread_to_join: threading.Thread | None = None
    should_persist = False
    with KASPI_PRICING_AUTO_LOCK:
        should_persist = bool(KASPI_PRICING_AUTO_STATE.get("enabled")) or (
            KASPI_PRICING_AUTO_THREAD is not None
        )
        KASPI_PRICING_AUTO_STOP_EVENT.set()
        thread_to_join = KASPI_PRICING_AUTO_THREAD
        KASPI_PRICING_AUTO_STATE.update(
            {
                "enabled": False,
                "status": "stopped",
                "stoppedAt": _now_iso(),
                "nextRunAt": None,
            }
        )

    if thread_to_join and thread_to_join.is_alive():
        thread_to_join.join(timeout=0.2)

    with KASPI_PRICING_AUTO_LOCK:
        if KASPI_PRICING_AUTO_THREAD is thread_to_join and (
            thread_to_join is None or not thread_to_join.is_alive()
        ):
            KASPI_PRICING_AUTO_THREAD = None
        status = copy.deepcopy(KASPI_PRICING_AUTO_STATE)

    if should_persist:
        _persist_auto_cycle_config(status)
    return status


def run_kaspi_pricing_auto_cycle_now(group_query: str = "") -> dict[str, Any]:
    normalized_group = str(group_query or "").strip()
    if not normalized_group:
        with KASPI_PRICING_AUTO_LOCK:
            normalized_group = str(KASPI_PRICING_AUTO_STATE.get("groupQuery") or "").strip()
    normalized_group = _normalize_auto_group_query(normalized_group)
    _validate_auto_group_has_products(normalized_group)
    return _execute_kaspi_pricing_auto_cycle(normalized_group)


def build_kaspi_pricing_feed() -> dict[str, Any]:
    state = _load_state()
    if not state["products"]:
        raise KaspiPricingError("Сначала импортируйте XML прайс-лист Kaspi.")

    xml_text = _build_xml_feed_text(state)
    KASPI_PRICING_FEED_PATH.parent.mkdir(parents=True, exist_ok=True)
    KASPI_PRICING_FEED_PATH.write_text(xml_text, encoding="utf-8")
    return {
        "generatedAt": _now_iso(),
        "itemCount": len(state["products"]),
        "feedPath": str(KASPI_PRICING_FEED_PATH),
        "feedUrl": KASPI_PRICING_FEED_URL,
    }


def get_kaspi_pricing_feed_bytes() -> bytes:
    state = _load_state()
    if not state["products"]:
        raise KaspiPricingError("Сначала импортируйте XML прайс-лист Kaspi.")
    xml_text = _build_xml_feed_text(state)
    return xml_text.encode("utf-8")


def _build_xml_feed_text(state: dict[str, Any]) -> str:
    ET.register_namespace("", KASPI_SHOPPING_NAMESPACE)
    ET.register_namespace("xsi", XML_NAMESPACES["xsi"])
    root = ET.Element(
        f"{{{KASPI_SHOPPING_NAMESPACE}}}kaspi_catalog",
        {
            "date": _now_iso(),
            f"{{{XML_NAMESPACES['xsi']}}}schemaLocation": (
                "kaspiShopping http://kaspi.kz/kaspishopping.xsd"
            ),
        },
    )
    company = ET.SubElement(root, f"{{{KASPI_SHOPPING_NAMESPACE}}}company")
    company.text = str(state.get("company") or "DOS Seller")
    merchant_id = ET.SubElement(root, f"{{{KASPI_SHOPPING_NAMESPACE}}}merchantid")
    merchant_id.text = str(state.get("merchantId") or "UNKNOWN")
    offers = ET.SubElement(root, f"{{{KASPI_SHOPPING_NAMESPACE}}}offers")

    for item in state["products"]:
        offer = ET.SubElement(
            offers,
            f"{{{KASPI_SHOPPING_NAMESPACE}}}offer",
            {"sku": str(item["sku"])},
        )
        model = ET.SubElement(offer, f"{{{KASPI_SHOPPING_NAMESPACE}}}model")
        model.text = str(item["model"])
        brand = ET.SubElement(offer, f"{{{KASPI_SHOPPING_NAMESPACE}}}brand")
        brand.text = str(item.get("brand") or "")

        availabilities = ET.SubElement(offer, f"{{{KASPI_SHOPPING_NAMESPACE}}}availabilities")
        for availability in item.get("availabilities") or []:
            attrs = {
                "available": str(availability.get("available") or "yes"),
                "storeId": str(availability.get("storeId") or ""),
            }
            if availability.get("preOrder") not in ("", None):
                attrs["preOrder"] = str(availability.get("preOrder"))
            if availability.get("stockCount") not in ("", None):
                attrs["stockCount"] = str(availability.get("stockCount"))
            ET.SubElement(
                availabilities,
                f"{{{KASPI_SHOPPING_NAMESPACE}}}availability",
                attrs,
            )

        effective_price = _effective_feed_price(item)
        if item.get("cityPrices"):
            city_prices = ET.SubElement(offer, f"{{{KASPI_SHOPPING_NAMESPACE}}}cityprices")
            for city_price in item["cityPrices"]:
                entry = ET.SubElement(
                    city_prices,
                    f"{{{KASPI_SHOPPING_NAMESPACE}}}cityprice",
                    {"cityId": str(city_price.get("cityId") or "")},
                )
                entry.text = str(effective_price)
        else:
            price = ET.SubElement(offer, f"{{{KASPI_SHOPPING_NAMESPACE}}}price")
            price.text = str(effective_price)

    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return xml_bytes.decode("utf-8")


def _parse_offer(offer: ET.Element) -> dict[str, Any]:
    sku = str(offer.attrib.get("sku") or "").strip()
    if not sku:
        raise KaspiPricingError("Каждый <offer> должен содержать sku.")
    model = _child_text(offer, "model")
    if not model:
        raise KaspiPricingError(f"У offer sku={sku} отсутствует <model>.")

    city_prices = _parse_city_prices(_find_child(offer, "cityprices"))
    single_price = _normalize_optional_int(_child_text(offer, "price"), "Цена товара")
    current_price = single_price if single_price is not None else _first_city_price(city_prices)
    if current_price is None:
        raise KaspiPricingError(f"У offer sku={sku} отсутствует цена.")

    return {
        "sku": sku,
        "model": model,
        "brand": _child_text(offer, "brand"),
        "priceMode": "city" if city_prices else "single",
        "currentPrice": current_price,
        "cityPrices": city_prices,
        "availabilities": _parse_availabilities(_find_child(offer, "availabilities")),
        "group": "",
        "enabled": False,
        "minPrice": None,
        "maxPrice": None,
        "step": 100,
        "publicCardUrl": "",
        "marketPrice": None,
        "marketSeller": "",
        "marketMerchantId": "",
        "marketMerchantSku": "",
        "competitorPrice": None,
        "competitorSeller": "",
        "competitorMerchantId": "",
        "competitorMerchantSku": "",
        "ownOfferPrice": None,
        "ownOfferIsLowest": False,
        "ownOfferPosition": None,
        "offerCount": None,
        "suggestedPrice": None,
        "monitorError": "",
        "lastCheckAt": None,
        "lastPricePushAt": None,
        "lastPricePushPrice": None,
        "lastPricePushStatus": "",
        "lastPricePushError": "",
        "lastPricePushApplyBefore": None,
        "lastPricePushProtocol": {},
    }


def _parse_city_prices(node: ET.Element | None) -> list[dict[str, Any]]:
    if node is None:
        return []
    result: list[dict[str, Any]] = []
    for child in node:
        if _local_name(child.tag) != "cityprice":
            continue
        city_id = str(child.attrib.get("cityId") or "").strip()
        value = _normalize_optional_int(child.text or "", "Цена города")
        if city_id and value is not None:
            result.append({"cityId": city_id, "value": value})
    return result


def _parse_availabilities(node: ET.Element | None) -> list[dict[str, Any]]:
    if node is None:
        return []
    result: list[dict[str, Any]] = []
    for child in node:
        if _local_name(child.tag) != "availability":
            continue
        result.append(
            {
                "available": str(child.attrib.get("available") or "yes"),
                "storeId": str(child.attrib.get("storeId") or "").strip(),
                "preOrder": str(child.attrib.get("preOrder") or "").strip(),
                "stockCount": str(child.attrib.get("stockCount") or "").strip(),
            }
        )
    return result


def _merge_preserved_product_fields(
    parsed_product: dict[str, Any],
    existing_product: dict[str, Any] | None,
) -> dict[str, Any]:
    if not existing_product:
        return parsed_product

    merged = dict(parsed_product)
    for key in EDITABLE_PRODUCT_FIELDS:
        merged[key] = existing_product.get(key, merged.get(key))
    return merged


def _public_product_view(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "sku": item["sku"],
        "model": item["model"],
        "brand": item.get("brand") or "",
        "group": item.get("group") or "",
        "enabled": item.get("enabled") is True,
        "currentPrice": item.get("currentPrice"),
        "marketPrice": item.get("marketPrice"),
        "marketSeller": item.get("marketSeller") or "",
        "marketMerchantId": item.get("marketMerchantId") or "",
        "marketMerchantSku": item.get("marketMerchantSku") or "",
        "competitorPrice": item.get("competitorPrice"),
        "competitorSeller": item.get("competitorSeller") or "",
        "competitorMerchantId": item.get("competitorMerchantId") or "",
        "competitorMerchantSku": item.get("competitorMerchantSku") or "",
        "ownOfferPrice": item.get("ownOfferPrice"),
        "ownOfferIsLowest": item.get("ownOfferIsLowest") is True,
        "ownOfferPosition": item.get("ownOfferPosition"),
        "offerCount": item.get("offerCount"),
        "suggestedPrice": item.get("suggestedPrice"),
        "minPrice": item.get("minPrice"),
        "maxPrice": item.get("maxPrice"),
        "step": item.get("step") or 100,
        "publicCardUrl": item.get("publicCardUrl") or "",
        "monitorError": item.get("monitorError") or "",
        "lastCheckAt": item.get("lastCheckAt"),
        "lastPricePushAt": item.get("lastPricePushAt"),
        "lastPricePushPrice": item.get("lastPricePushPrice"),
        "lastPricePushStatus": item.get("lastPricePushStatus") or "",
        "lastPricePushError": item.get("lastPricePushError") or "",
        "lastPricePushApplyBefore": item.get("lastPricePushApplyBefore"),
        "lastPricePushProtocol": item.get("lastPricePushProtocol") or {},
        "lastPricePushMerchantUid": item.get("lastPricePushMerchantUid") or "",
        "lastPricePushStoreId": item.get("lastPricePushStoreId") or "",
    }


def _matches_product_filters(
    item: dict[str, Any],
    lowered_group_query: str,
    lowered_search_query: str,
) -> bool:
    if lowered_group_query and lowered_group_query not in str(item.get("group") or "").lower():
        return False
    haystack = " ".join(
        [
            str(item.get("sku") or ""),
            str(item.get("model") or ""),
            str(item.get("brand") or ""),
            str(item.get("group") or ""),
        ]
    ).lower()
    if lowered_search_query and lowered_search_query not in haystack:
        return False
    return True


def _load_state() -> dict[str, Any]:
    with KASPI_PRICING_STATE_LOCK:
        if not KASPI_PRICING_STATE_PATH.exists():
            return {
                "company": "",
                "merchantId": "",
                "importedAt": None,
                "lastRepricedAt": None,
                "products": [],
            }
        try:
            payload = json.loads(KASPI_PRICING_STATE_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise KaspiPricingError(
                "Не удалось прочитать сохраненное состояние repricing."
            ) from exc
    if not isinstance(payload, dict):
        raise KaspiPricingError("Повреждено состояние repricing Kaspi.")
    payload.setdefault("products", [])
    payload.setdefault("company", "")
    payload.setdefault("merchantId", "")
    payload.setdefault("importedAt", None)
    payload.setdefault("lastRepricedAt", None)
    payload.setdefault(KASPI_PRICING_AUTO_STATE_KEY, {})
    return payload


def _save_state(state: dict[str, Any]) -> None:
    with KASPI_PRICING_STATE_LOCK:
        KASPI_PRICING_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = KASPI_PRICING_STATE_PATH.with_name(
            f"{KASPI_PRICING_STATE_PATH.name}.{threading.get_ident()}.tmp"
        )
        tmp_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(KASPI_PRICING_STATE_PATH)


def _load_persisted_auto_cycle_config() -> dict[str, Any]:
    state = _load_state()
    config = state.get(KASPI_PRICING_AUTO_STATE_KEY)
    return config if isinstance(config, dict) else {}


def _persist_auto_cycle_config(status: dict[str, Any]) -> None:
    state = _load_state()
    state[KASPI_PRICING_AUTO_STATE_KEY] = {
        "enabled": status.get("enabled") is True,
        "status": str(status.get("status") or ""),
        "groupQuery": str(status.get("groupQuery") or "").strip(),
        "intervalMinutes": int(
            status.get("intervalMinutes") or KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES
        ),
        "startedAt": status.get("startedAt"),
        "stoppedAt": status.get("stoppedAt"),
        "lastRunAt": status.get("lastRunAt"),
        "nextRunAt": status.get("nextRunAt"),
        "lastCheckedCount": _coerce_state_int(status.get("lastCheckedCount")),
        "lastChangedCount": _coerce_state_int(status.get("lastChangedCount")),
        "lastNewChangedCount": _coerce_state_int(status.get("lastNewChangedCount")),
        "lastPushedCount": _coerce_state_int(status.get("lastPushedCount")),
        "lastPushFailedCount": _coerce_state_int(status.get("lastPushFailedCount")),
        "lastPushSkippedCount": _coerce_state_int(status.get("lastPushSkippedCount")),
        "lastFeedGeneratedAt": status.get("lastFeedGeneratedAt"),
        "lastFeedUrl": str(status.get("lastFeedUrl") or KASPI_PRICING_FEED_URL),
        "lastError": str(status.get("lastError") or ""),
        "runInProgress": status.get("runInProgress") is True,
    }
    _save_state(state)


def _coerce_state_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _suggest_repricing_price(
    current_price: int | None,
    original_price: int | None,
    market_price: int | None,
    min_price: int | None,
    max_price: int | None,
    step: int,
) -> int | None:
    if current_price is None or market_price is None:
        return None

    target_price = market_price - max(1, int(step))
    suggested = target_price
    if min_price is not None:
        suggested = max(min_price, suggested)
    if max_price is not None:
        suggested = min(max_price, suggested)
    if suggested <= 0:
        return None
    if (
        isinstance(original_price, int)
        and original_price > 0
        and target_price <= original_price
        and suggested > original_price
    ):
        return original_price
    if target_price <= current_price and suggested > current_price:
        return current_price
    return suggested


def _fetch_public_market_price(public_card_url: str) -> int:
    return _fetch_public_market_snapshot(public_card_url)["marketPrice"]


def _fetch_public_market_snapshot(public_card_url: str) -> dict[str, Any]:
    normalized_url = _normalize_public_card_url(public_card_url)
    page_source = _fetch_public_card_page(normalized_url)
    product_id = extract_product_code_from_url(normalized_url)
    if product_id:
        return _fetch_public_offers_market_snapshot(
            product_id=product_id,
            referer_url=normalized_url,
        )

    schema = extract_product_schema(page_source)
    if not schema:
        raise KaspiPricingError("На публичной карточке не найден product schema.")
    market_price = _extract_market_price_from_schema(schema)
    if market_price is None:
        raise KaspiPricingError("На публичной карточке Kaspi не найдена текущая цена.")
    return {
        "marketPrice": market_price,
        "marketSeller": "",
        "marketMerchantId": "",
        "marketMerchantSku": "",
        "competitorPrice": market_price,
        "competitorSeller": "",
        "competitorMerchantId": "",
        "competitorMerchantSku": "",
        "ownOfferPrice": None,
        "ownOfferIsLowest": False,
        "ownOfferPosition": None,
        "offerCount": None,
        "source": "schema",
    }


def _fetch_market_snapshot_for_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    public_card_url = str(candidate.get("publicCardUrl") or "").strip()
    if public_card_url:
        return _fetch_public_market_snapshot(public_card_url)

    product_code = str(candidate.get("productCode") or "").strip()
    if not product_code:
        raise KaspiPricingError("Не найден код товара Kaspi для проверки рынка.")
    return _fetch_public_offers_market_snapshot(
        product_id=product_code,
        referer_url=_product_code_referer_url(product_code),
    )


def _fetch_public_card_page(normalized_url: str) -> str:
    request = urllib.request.Request(
        normalized_url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "ru-RU,ru;q=0.9",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=KASPI_PRICING_TIMEOUT_SECONDS) as response:
            page_source = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise KaspiPricingError(
            f"Kaspi вернул HTTP {exc.code} при чтении карточки {normalized_url}."
        ) from exc
    except urllib.error.URLError as exc:
        raise KaspiPricingError(f"Не удалось открыть публичную карточку Kaspi: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise KaspiPricingError("Kaspi не ответил вовремя при чтении публичной карточки.") from exc

    return page_source


def _fetch_public_offers_market_snapshot(product_id: str, referer_url: str) -> dict[str, Any]:
    offers_url = KASPI_PUBLIC_OFFERS_URL_TEMPLATE.format(product_id=product_id)
    request_payload = json.dumps(
        {
            "cityId": KASPI_PRICING_CITY_ID,
            "sort": True,
            "limit": 10,
            "page": 0,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        offers_url,
        data=request_payload,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "ru-RU,ru;q=0.9",
            "Content-Type": "application/json",
            "X-KS-City": KASPI_PRICING_CITY_ID,
            "Referer": referer_url,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=KASPI_PRICING_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raise KaspiPricingError(
            f"Kaspi вернул HTTP {exc.code} при чтении продавцов карточки {product_id}."
        ) from exc
    except urllib.error.URLError as exc:
        raise KaspiPricingError(f"Не удалось прочитать продавцов Kaspi: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise KaspiPricingError("Kaspi не ответил вовремя при чтении продавцов карточки.") from exc
    except json.JSONDecodeError as exc:
        raise KaspiPricingError("Kaspi вернул невалидный JSON со списком продавцов.") from exc

    offers = payload.get("offers") if isinstance(payload, dict) else None
    if not isinstance(offers, list) or not offers:
        raise KaspiPricingError("На публичной карточке Kaspi не найден список продавцов.")
    return _extract_market_snapshot_from_offers(offers, KASPI_PRICING_OWN_MERCHANT_NAME)


def _extract_market_snapshot_from_offers(
    offers: list[Any],
    own_merchant_name: str,
) -> dict[str, Any]:
    normalized_own_merchant = _normalize_merchant_name(own_merchant_name)
    parsed_offers: list[dict[str, Any]] = []
    for raw_offer in offers:
        if not isinstance(raw_offer, dict):
            continue
        price = _normalize_price_string(raw_offer.get("price"))
        if price is None:
            continue
        parsed_offers.append(
            {
                "price": price,
                "merchantName": str(raw_offer.get("merchantName") or "").strip(),
                "merchantId": str(raw_offer.get("merchantId") or "").strip(),
                "merchantSku": str(raw_offer.get("merchantSku") or "").strip(),
            }
        )

    if not parsed_offers:
        raise KaspiPricingError("На публичной карточке Kaspi не найдены цены продавцов.")

    parsed_offers.sort(key=lambda item: item["price"])
    lowest_offer = parsed_offers[0]
    own_offer_price: int | None = None
    own_offer_position: int | None = None
    competitor_offer: dict[str, Any] | None = None
    for index, offer in enumerate(parsed_offers, start=1):
        if _normalize_merchant_name(offer.get("merchantName")) == normalized_own_merchant:
            if own_offer_position is None:
                own_offer_price = offer["price"]
                own_offer_position = index
            continue
        if competitor_offer is None:
            competitor_offer = offer

    return {
        "marketPrice": lowest_offer["price"],
        "marketSeller": lowest_offer.get("merchantName") or "",
        "marketMerchantId": lowest_offer.get("merchantId") or "",
        "marketMerchantSku": lowest_offer.get("merchantSku") or "",
        "competitorPrice": competitor_offer["price"] if competitor_offer else None,
        "competitorSeller": competitor_offer.get("merchantName") if competitor_offer else "",
        "competitorMerchantId": competitor_offer.get("merchantId") if competitor_offer else "",
        "competitorMerchantSku": competitor_offer.get("merchantSku") if competitor_offer else "",
        "ownOfferPrice": own_offer_price,
        "ownOfferIsLowest": own_offer_position == 1,
        "ownOfferPosition": own_offer_position,
        "offerCount": len(parsed_offers),
        "source": "offers",
    }


def _extract_market_price_from_schema(schema: dict[str, Any]) -> int | None:
    offers = schema.get("offers")
    if isinstance(offers, dict):
        offers = [offers]

    aggregate_low_price: int | None = None
    if isinstance(offers, list):
        for item in offers:
            if not isinstance(item, dict):
                continue
            offer_type = str(item.get("@type") or "").strip().lower()
            price = _normalize_price_string(item.get("price"))
            availability = str(item.get("availability") or "").strip().lower()
            if offer_type == "offer" and price is not None and availability != "outofstock":
                return price
            if offer_type == "aggregateoffer":
                aggregate_low_price = _normalize_price_string(item.get("lowPrice"))
        if aggregate_low_price is not None:
            return aggregate_low_price
        for item in offers:
            if not isinstance(item, dict):
                continue
            price = _normalize_price_string(item.get("price"))
            if price is not None:
                return price
    return None


def _normalize_public_card_url(value: str, allow_blank: bool = False) -> str:
    normalized = str(value or "").strip().rstrip(".,;)")
    if not normalized and allow_blank:
        return ""
    if not normalized:
        raise KaspiPricingError("Нужна ссылка на публичную карточку Kaspi.")
    if _is_kaspi_short_link(normalized):
        normalized = _resolve_kaspi_short_public_card_url(normalized)
    if not normalized.startswith(KASPI_PUBLIC_CARD_PREFIX):
        raise KaspiPricingError("Ссылка карточки должна вести на публичный товар Kaspi.")
    return _canonical_public_card_url(normalized)


def _canonical_public_card_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    path = parsed.path or ""
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != "kaspi.kz":
        raise KaspiPricingError("Ссылка карточки должна вести на публичный товар Kaspi.")
    if not path.startswith("/shop/p/"):
        raise KaspiPricingError("Ссылка карточки должна вести на публичный товар Kaspi.")
    if not path.endswith("/"):
        path = f"{path}/"
    return urllib.parse.urlunsplit(("https", "kaspi.kz", path, "", ""))


def _product_code_referer_url(product_code: str) -> str:
    return f"https://kaspi.kz/shop/p/product-{product_code}/"


def _is_kaspi_short_link(value: str) -> bool:
    normalized = str(value or "").strip().lower()
    return normalized.startswith("https://l.kaspi.kz/shop/") or normalized.startswith(
        "http://l.kaspi.kz/shop/"
    )


def _resolve_kaspi_short_public_card_url(value: str) -> str:
    request = urllib.request.Request(
        str(value or "").strip(),
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "ru-RU,ru;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(
            request,
            timeout=KASPI_PRICING_TIMEOUT_SECONDS,
        ) as response:
            resolved_url = str(response.geturl() or "").strip()
    except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
        raise KaspiPricingError("Не удалось раскрыть короткую ссылку Kaspi.") from exc

    if not resolved_url.startswith(KASPI_PUBLIC_CARD_PREFIX):
        raise KaspiPricingError("Короткая ссылка Kaspi не ведет на публичную карточку товара.")
    return resolved_url


def _effective_current_price(item: dict[str, Any]) -> int | None:
    suggested = item.get("suggestedPrice")
    if isinstance(suggested, int) and suggested > 0:
        return suggested
    current = item.get("currentPrice")
    return current if isinstance(current, int) and current > 0 else None


def _extract_product_code_from_sku(value: Any) -> str:
    match = re.match(r"^(\d{6,})_", str(value or "").strip())
    return match.group(1) if match else ""


def _effective_feed_price(item: dict[str, Any]) -> int:
    suggested_price = item.get("suggestedPrice")
    if isinstance(suggested_price, int) and suggested_price > 0:
        return suggested_price
    current_price = item.get("currentPrice")
    if isinstance(current_price, int) and current_price > 0:
        return current_price
    raise KaspiPricingError(f"У товара sku={item.get('sku')} отсутствует цена для feed.")


def _count_pending_feed_changes(
    state: dict[str, Any],
    *,
    lowered_group_query: str,
    lowered_search_query: str,
) -> int:
    count = 0
    for item in state.get("products") or []:
        if not isinstance(item, dict):
            continue
        if not _matches_product_filters(item, lowered_group_query, lowered_search_query):
            continue
        current_price = item.get("currentPrice")
        suggested_price = item.get("suggestedPrice")
        if (
            isinstance(current_price, int)
            and current_price > 0
            and isinstance(suggested_price, int)
            and suggested_price > 0
            and suggested_price != current_price
        ):
            count += 1
    return count


def _find_child(node: ET.Element, local_name: str) -> ET.Element | None:
    for child in node:
        if _local_name(child.tag) == local_name:
            return child
    return None


def _child_text(node: ET.Element, local_name: str) -> str:
    child = _find_child(node, local_name)
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _normalize_optional_int(value: Any, label: str) -> int | None:
    if value in ("", None):
        return None
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise KaspiPricingError(f"{label} должна быть целым числом.") from exc
    if parsed < 0:
        raise KaspiPricingError(f"{label} не может быть отрицательной.")
    return parsed


def _normalize_positive_int(value: Any, label: str) -> int:
    parsed = _normalize_optional_int(value, label)
    if parsed is None or parsed <= 0:
        raise KaspiPricingError(f"{label} должна быть больше нуля.")
    return parsed


def _normalize_price_string(value: Any) -> int | None:
    if value in ("", None):
        return None
    raw = str(value).strip().replace(" ", "")
    if raw.endswith(".0"):
        raw = raw[:-2]
    if not raw or not raw.isdigit():
        return None
    return int(raw)


def _normalize_merchant_name(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _first_city_price(city_prices: list[dict[str, Any]]) -> int | None:
    if not city_prices:
        return None
    numeric_values = [int(item["value"]) for item in city_prices if item.get("value") is not None]
    return min(numeric_values) if numeric_values else None


def _parse_sku_values(value: str | list[str]) -> list[str]:
    raw_values: list[str]
    if isinstance(value, list):
        raw_values = [str(item or "").strip() for item in value]
    else:
        raw_values = re.split(r"[,;\r\n\t]+", str(value or "").strip())

    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw_values:
        candidate = str(item or "").strip()
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        normalized.append(candidate)
    return normalized


def _build_group_assignment_not_found_message(missing_values: list[str]) -> str:
    visible_values = [
        str(item or "").strip()
        for item in missing_values
        if str(item or "").strip()
    ][:5]
    suffix = f" Не найдены: {', '.join(visible_values)}." if visible_values else ""
    return (
        "Ни один SKU из списка не найден в текущем каталоге. "
        "Проверьте, что этот товар есть в импортированном XML прайсе Kaspi. "
        "Если отправляете артикул из карточки, он найдется только когда SKU в XML содержит этот "
        "артикул или код товара Kaspi."
        f"{suffix}"
    )


def _parse_group_assignment_entries(value: str | list[str]) -> list[dict[str, str]]:
    if isinstance(value, list):
        raw_values = [str(item or "").strip() for item in value]
    else:
        raw_text = str(value or "").strip()
        if "\n" in raw_text or "\r" in raw_text:
            raw_values = re.split(r"[\r\n]+", raw_text)
        elif not KASPI_GROUP_ASSIGNMENT_URL_PATTERN.search(raw_text) and len(raw_text.split()) > 1:
            raw_values = re.split(r"\s+", raw_text)
        else:
            raw_values = re.split(r"[,;\t]+", raw_text)

    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_item in raw_values:
        candidate = str(raw_item or "").strip()
        if not candidate:
            continue

        public_card_url = ""
        product_code = ""
        url_matches = list(KASPI_GROUP_ASSIGNMENT_URL_PATTERN.finditer(candidate))
        if len(url_matches) > 1:
            for url_match in url_matches:
                public_card_url = _normalize_public_card_url(url_match.group(0))
                product_code = extract_product_code_from_url(public_card_url) or ""
                identity = f"product:{product_code}" if product_code else f"url:{public_card_url}"
                if not product_code or identity in seen:
                    continue
                seen.add(identity)
                entries.append(
                    {
                        "sku": "",
                        "publicCardUrl": public_card_url,
                        "productCode": product_code,
                    }
                )
            continue

        url_match = url_matches[0] if url_matches else None
        if url_match:
            public_card_url = _normalize_public_card_url(url_match.group(0))
            product_code = extract_product_code_from_url(public_card_url) or ""
            sku_part = f"{candidate[:url_match.start()]} {candidate[url_match.end():]}".strip()
            tokens = [
                token.strip(":-,;")
                for token in re.split(r"\s+", sku_part)
                if token.strip(":-,;")
            ]
            sku = next((token for token in tokens if re.search(r"\d", token)), "")
        else:
            sku = candidate

        identity = sku or (f"product:{product_code}" if product_code else f"url:{public_card_url}")
        if not (sku or product_code) or identity in seen:
            continue
        seen.add(identity)
        entries.append(
            {
                "sku": sku,
                "publicCardUrl": public_card_url,
                "productCode": product_code,
            }
        )
    return entries


def _resolve_group_assignment_products(
    entry: dict[str, str],
    products_by_sku: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    sku = str(entry.get("sku") or "").strip()
    if sku:
        product = products_by_sku.get(sku)
        if product:
            return [product]
        alias_matches = _resolve_group_assignment_products_by_sku_alias(
            sku,
            products_by_sku,
        )
        if alias_matches:
            return alias_matches

    product_code = str(entry.get("productCode") or "").strip()
    if not product_code and entry.get("publicCardUrl"):
        product_code = extract_product_code_from_url(entry["publicCardUrl"]) or ""
    if not product_code:
        return []

    matches: list[dict[str, Any]] = []
    seen_skus: set[str] = set()
    expected_prefix = f"{product_code}_"

    for candidate_sku, product in products_by_sku.items():
        if candidate_sku == product_code or candidate_sku.startswith(expected_prefix):
            matches.append(product)
            seen_skus.add(candidate_sku)

    for candidate_sku, product in products_by_sku.items():
        if candidate_sku in seen_skus:
            continue
        existing_url = str(product.get("publicCardUrl") or "").strip()
        if existing_url and extract_product_code_from_url(existing_url) == product_code:
            matches.append(product)
            seen_skus.add(candidate_sku)

    return matches


def _resolve_group_assignment_products_by_sku_alias(
    value: str,
    products_by_sku: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized_value = str(value or "").strip()
    if not normalized_value:
        return []

    matches: list[dict[str, Any]] = []
    seen_skus: set[str] = set()
    if re.fullmatch(r"\d{6,}", normalized_value):
        expected_prefix = f"{normalized_value}_"
        for candidate_sku, product in products_by_sku.items():
            if candidate_sku.startswith(expected_prefix):
                matches.append(product)
                seen_skus.add(candidate_sku)

    expected_suffix = f"_{normalized_value}"
    for candidate_sku, product in products_by_sku.items():
        if candidate_sku in seen_skus:
            continue
        if candidate_sku.endswith(expected_suffix):
            matches.append(product)
            seen_skus.add(candidate_sku)

    return matches


def _run_kaspi_pricing_auto_loop(stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        with KASPI_PRICING_AUTO_LOCK:
            group_query = str(KASPI_PRICING_AUTO_STATE.get("groupQuery") or "").strip()
            interval_minutes = int(
                KASPI_PRICING_AUTO_STATE.get("intervalMinutes")
                or KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES
            )
        try:
            _execute_kaspi_pricing_auto_cycle(group_query)
        except KaspiPricingError:
            pass
        except Exception as exc:
            with KASPI_PRICING_AUTO_LOCK:
                KASPI_PRICING_AUTO_STATE.update(
                    {
                        "status": "error",
                        "lastRunAt": _now_iso(),
                        "lastError": f"Неожиданная ошибка автоцикла Kaspi: {exc}",
                        "runInProgress": False,
                    }
                )

        if stop_event.is_set():
            break

        next_run_at = datetime.now(tz=timezone.utc) + timedelta(minutes=interval_minutes)
        with KASPI_PRICING_AUTO_LOCK:
            KASPI_PRICING_AUTO_STATE.update(
                {
                    "status": "error" if KASPI_PRICING_AUTO_STATE.get("lastError") else "waiting",
                    "nextRunAt": next_run_at.isoformat(),
                    "runInProgress": False,
                }
            )
            status = copy.deepcopy(KASPI_PRICING_AUTO_STATE)
        _persist_auto_cycle_config(status)
        stop_event.wait(max(1, interval_minutes) * 60)

    with KASPI_PRICING_AUTO_LOCK:
        if not KASPI_PRICING_AUTO_STATE.get("enabled"):
            KASPI_PRICING_AUTO_STATE.update(
                {
                    "status": "stopped",
                    "nextRunAt": None,
                    "runInProgress": False,
                }
            )


def _execute_kaspi_pricing_auto_cycle(group_query: str) -> dict[str, Any]:
    normalized_group = _normalize_auto_group_query(group_query)
    with KASPI_PRICING_AUTO_LOCK:
        if KASPI_PRICING_AUTO_STATE.get("runInProgress") is True:
            raise KaspiPricingError("Автоцикл Kaspi уже выполняет проверку рынка.")
        KASPI_PRICING_AUTO_STATE.update(
            {
                "status": "running",
                "groupQuery": normalized_group,
                "lastError": "",
                "runInProgress": True,
            }
        )
        status = copy.deepcopy(KASPI_PRICING_AUTO_STATE)
    _persist_auto_cycle_config(status)

    market_payload: dict[str, Any] | None = None
    feed_payload: dict[str, Any] | None = None
    push_payload: dict[str, Any] | None = None
    try:
        market_payload = refresh_kaspi_pricing_market_snapshot(group_query=normalized_group)
        feed_payload = build_kaspi_pricing_feed()
        if is_kaspi_pricing_cloud_feed_mode_enabled():
            push_payload = _mirror_auto_cycle_feed_to_cloud(
                normalized_group,
                market_payload,
                feed_payload,
            )
            feed_payload["feedUrl"] = push_payload.get("feedUrl") or feed_payload.get("feedUrl")
        else:
            from backend import kaspi_pricing_push_service

            push_payload = _run_auto_cycle_seller_push(
                kaspi_pricing_push_service,
                normalized_group,
            )
            if push_payload.get("lastError"):
                raise KaspiPricingError(str(push_payload["lastError"]))
    except KaspiPricingError as exc:
        with KASPI_PRICING_AUTO_LOCK:
            KASPI_PRICING_AUTO_STATE.update(
                {
                    "status": "error",
                    "lastRunAt": _auto_cycle_last_run_at(market_payload),
                    "lastCheckedCount": _auto_cycle_market_int(market_payload, "checkedCount"),
                    "lastChangedCount": _auto_cycle_market_int(
                        market_payload,
                        "pendingChangedCount",
                        fallback_key="changedCount",
                    ),
                    "lastNewChangedCount": _auto_cycle_market_int(market_payload, "changedCount"),
                    "lastPushedCount": _auto_cycle_push_int(push_payload, "pushedCount"),
                    "lastPushFailedCount": _auto_cycle_push_int(push_payload, "failedCount"),
                    "lastPushSkippedCount": _auto_cycle_push_int(push_payload, "skippedCount"),
                    "lastFeedGeneratedAt": (
                        feed_payload.get("generatedAt") if isinstance(feed_payload, dict) else None
                    ),
                    "lastFeedUrl": (
                        feed_payload.get("feedUrl")
                        if isinstance(feed_payload, dict) and feed_payload.get("feedUrl")
                        else KASPI_PRICING_FEED_URL
                    ),
                    "lastError": str(exc),
                    "runInProgress": False,
                }
            )
            status = copy.deepcopy(KASPI_PRICING_AUTO_STATE)
        _persist_auto_cycle_config(status)
        return status

    with KASPI_PRICING_AUTO_LOCK:
        KASPI_PRICING_AUTO_STATE.update(
            {
                "status": "waiting" if KASPI_PRICING_AUTO_STATE.get("enabled") else "stopped",
                "lastRunAt": market_payload.get("lastRepricedAt") or _now_iso(),
                "lastCheckedCount": int(market_payload.get("checkedCount") or 0),
                "lastChangedCount": int(
                    market_payload.get("pendingChangedCount")
                    or market_payload.get("changedCount")
                    or 0
                ),
                "lastNewChangedCount": int(market_payload.get("changedCount") or 0),
                "lastPushedCount": int(push_payload.get("pushedCount") or 0),
                "lastPushFailedCount": int(push_payload.get("failedCount") or 0),
                "lastPushSkippedCount": int(push_payload.get("skippedCount") or 0),
                "lastFeedGeneratedAt": feed_payload.get("generatedAt"),
                "lastFeedUrl": feed_payload.get("feedUrl") or KASPI_PRICING_FEED_URL,
                "lastError": "",
                "runInProgress": False,
            }
        )
        status = copy.deepcopy(KASPI_PRICING_AUTO_STATE)
    _persist_auto_cycle_config(status)
    return status


def _auto_cycle_last_run_at(market_payload: dict[str, Any] | None) -> str:
    if isinstance(market_payload, dict) and market_payload.get("lastRepricedAt"):
        return str(market_payload["lastRepricedAt"])
    return _now_iso()


def _auto_cycle_market_int(
    market_payload: dict[str, Any] | None,
    key: str,
    fallback_key: str = "",
) -> int:
    if not isinstance(market_payload, dict):
        return 0
    value = market_payload.get(key)
    if value in ("", None) and fallback_key:
        value = market_payload.get(fallback_key)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _auto_cycle_push_int(push_payload: dict[str, Any] | None, key: str) -> int:
    if not isinstance(push_payload, dict):
        return 0
    try:
        return int(push_payload.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _run_auto_cycle_seller_push(
    kaspi_pricing_push_service: Any,
    group_query: str,
) -> dict[str, Any]:
    if _seller_http_auth_running_for_auto_cycle():
        return _auto_cycle_deferred_push_payload(
            "Авторизация Kaspi уже выполняется. Автоцикл не запускает вторую отправку цен."
        )

    push_status = kaspi_pricing_push_service.get_kaspi_pricing_push_status()
    if isinstance(push_status, dict) and push_status.get("runInProgress") is True:
        return _auto_cycle_deferred_push_payload(
            "Отправка цен уже выполняется. Автоцикл повторит отправку на следующем запуске."
        )

    try:
        return kaspi_pricing_push_service.run_kaspi_pricing_push_once(
            group_query=group_query,
            max_items=kaspi_pricing_push_service.KASPI_PRICING_PUSH_MAX_ITEMS,
            allow_browser_bootstrap=False,
            allow_http_auth=False,
        )
    except kaspi_pricing_push_service.KaspiPricingPushError as exc:
        if _is_push_already_running_error(str(exc)):
            return _auto_cycle_deferred_push_payload(
                "Отправка цен уже выполняется. Автоцикл повторит отправку на следующем запуске."
            )
        raise KaspiPricingError(f"Отправка цен в кабинет Kaspi не выполнена: {exc}") from exc
    except Exception as exc:
        raise KaspiPricingError(f"Отправка цен в кабинет Kaspi не выполнена: {exc}") from exc


def _auto_cycle_deferred_push_payload(message: str) -> dict[str, Any]:
    return {
        "status": "deferred",
        "plannedCount": 0,
        "pushedCount": 0,
        "failedCount": 0,
        "skippedCount": 0,
        "lastError": "",
        "message": message,
        "items": [],
    }


def _is_push_already_running_error(message: str) -> bool:
    return "уже выполня" in str(message or "").lower()


def _seller_http_auth_running_for_auto_cycle() -> bool:
    try:
        from backend.kaspi_seller_http_auth import is_kaspi_seller_http_auth_running

        return is_kaspi_seller_http_auth_running()
    except Exception:
        return False


def _mirror_auto_cycle_feed_to_cloud(
    group_query: str,
    market_payload: dict[str, Any],
    feed_payload: dict[str, Any],
) -> dict[str, Any]:
    changed_count = int(
        market_payload.get("pendingChangedCount")
        or market_payload.get("changedCount")
        or 0
    )
    status = {
        "ok": True,
        "status": "completed",
        "trigger": "auto",
        "groupQuery": group_query,
        "checkedAt": market_payload.get("lastRepricedAt") or _now_iso(),
        "checkedCount": int(market_payload.get("checkedCount") or 0),
        "changedCount": changed_count,
        "errorCount": 0,
        "feedGeneratedAt": feed_payload.get("generatedAt"),
        "feedUrl": get_kaspi_pricing_cloud_feed_url(),
    }
    feed_text = KASPI_PRICING_FEED_PATH.read_text(encoding="utf-8")
    mirror_payload = mirror_kaspi_pricing_feed(feed_text, status)
    return {
        "status": "mirrored",
        "groupQuery": group_query,
        "plannedCount": changed_count,
        "pushedCount": changed_count,
        "failedCount": 0,
        "skippedCount": 0,
        "lastError": "",
        "feedUrl": mirror_payload.get("feedUrl") or get_kaspi_pricing_cloud_feed_url(),
        "items": [],
    }


def _sync_auto_thread_status_locked() -> None:
    if (
        KASPI_PRICING_AUTO_STATE.get("enabled")
        and KASPI_PRICING_AUTO_THREAD is not None
        and not KASPI_PRICING_AUTO_THREAD.is_alive()
    ):
        KASPI_PRICING_AUTO_STATE.update(
            {
                "enabled": False,
                "status": "error",
                "nextRunAt": None,
                "runInProgress": False,
                "lastError": KASPI_PRICING_AUTO_STATE.get("lastError")
                or "Фоновый автоцикл остановился.",
            }
        )


def _auto_thread_alive_locked() -> bool:
    return KASPI_PRICING_AUTO_THREAD is not None and KASPI_PRICING_AUTO_THREAD.is_alive()


def _normalize_auto_group_query(group_query: str) -> str:
    normalized = str(group_query or "").strip()
    if not normalized:
        raise KaspiPricingError("Для автоцикла нужно выбрать группу товаров.")
    return normalized


def _normalize_auto_interval_minutes(value: Any) -> int:
    try:
        parsed = int(str(value or KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES).strip())
    except (TypeError, ValueError) as exc:
        raise KaspiPricingError("Интервал автоцикла должен быть целым числом минут.") from exc
    if parsed < KASPI_PRICING_AUTO_MIN_INTERVAL_MINUTES:
        raise KaspiPricingError(
            f"Интервал автоцикла должен быть не меньше {KASPI_PRICING_AUTO_MIN_INTERVAL_MINUTES} минуты."
        )
    return parsed


def _validate_auto_group_has_products(group_query: str) -> None:
    state = _load_state()
    lowered_group_query = str(group_query or "").strip().lower()
    if not state["products"]:
        raise KaspiPricingError("Сначала импортируйте XML прайс-лист Kaspi.")
    matching_count = sum(
        1
        for item in state["products"]
        if _matches_product_filters(item, lowered_group_query, "")
    )
    if matching_count <= 0:
        raise KaspiPricingError("По выбранной группе не найдено SKU для автоцикла.")


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()
