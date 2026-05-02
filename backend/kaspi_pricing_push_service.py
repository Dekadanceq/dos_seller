from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import os
import threading
from typing import Any

from backend import kaspi_pricing_service
from backend.kaspi_pricing_seller_session import (
    _reset_kaspi_pricing_seller_session_for_tests,
    build_cached_kaspi_pricing_seller_api,
    cache_kaspi_pricing_seller_context,
    clear_kaspi_pricing_seller_context,
)
from backend.kaspi_seller_api import (
    KaspiSellerApiAuthRequiredError,
    KaspiSellerApiError,
    KaspiSellerContext,
)


SELLER_PRODUCTS_URL = "https://kaspi.kz/mc/#/products"
KASPI_PRICING_PUSH_MAX_ITEMS = 200
KASPI_PRICING_PENDING_RETRY_MINUTES = 30
TRUTHY_VALUES = {"1", "true", "yes", "on", "y", "да"}
KASPI_PRICING_PUSH_LOCK = threading.RLock()
KASPI_PRICING_PUSH_THREAD: threading.Thread | None = None
KASPI_PRICING_PUSH_STATE: dict[str, Any] = {
    "status": "idle",
    "sellerUrl": SELLER_PRODUCTS_URL,
    "groupQuery": "",
    "searchQuery": "",
    "maxItems": KASPI_PRICING_PUSH_MAX_ITEMS,
    "startedAt": None,
    "finishedAt": None,
    "plannedCount": 0,
    "pushedCount": 0,
    "failedCount": 0,
    "skippedCount": 0,
    "lastError": "",
    "runInProgress": False,
    "feedGeneratedAt": None,
    "feedUrl": kaspi_pricing_service.KASPI_PRICING_FEED_URL,
    "merchantUid": "",
    "authorizedMerchantUid": "",
    "cityId": "",
    "storeId": "",
    "items": [],
}


class KaspiPricingPushError(RuntimeError):
    """Raised when Kaspi pricing push cannot continue."""


def get_kaspi_pricing_push_status() -> dict[str, Any]:
    with KASPI_PRICING_PUSH_LOCK:
        _sync_push_thread_status_locked()
        return copy.deepcopy(KASPI_PRICING_PUSH_STATE)


def preview_kaspi_pricing_push(
    group_query: str = "",
    search_query: str = "",
    max_items: Any = KASPI_PRICING_PUSH_MAX_ITEMS,
) -> dict[str, Any]:
    plan = _build_push_plan(group_query, search_query, max_items)
    payload = {
        **_empty_push_payload(
            status="dry_run",
            group_query=plan["groupQuery"],
            search_query=plan["searchQuery"],
            max_items=plan["maxItems"],
        ),
        "plannedCount": plan["plannedCount"],
        "skippedCount": plan["skippedCount"],
        "items": plan["items"],
        "finishedAt": _now_iso(),
    }
    with KASPI_PRICING_PUSH_LOCK:
        KASPI_PRICING_PUSH_STATE.update(copy.deepcopy(payload))
        return copy.deepcopy(KASPI_PRICING_PUSH_STATE)


def start_kaspi_pricing_push(
    group_query: str = "",
    search_query: str = "",
    max_items: Any = KASPI_PRICING_PUSH_MAX_ITEMS,
    confirm: bool = False,
    allow_browser_bootstrap: bool = True,
    allow_http_auth: bool = True,
) -> dict[str, Any]:
    global KASPI_PRICING_PUSH_THREAD

    if confirm is not True:
        return preview_kaspi_pricing_push(group_query, search_query, max_items)

    plan = _build_push_plan(group_query, search_query, max_items)
    if plan["plannedCount"] <= 0:
        return _store_empty_push_plan(plan)

    with KASPI_PRICING_PUSH_LOCK:
        if _push_run_active_locked():
            raise KaspiPricingPushError("Отправка цен уже выполняется.")

        _mark_push_run_started_locked(plan)
        KASPI_PRICING_PUSH_THREAD = threading.Thread(
            target=_run_kaspi_pricing_push_job,
            args=(copy.deepcopy(plan),),
            kwargs={
                "allow_browser_bootstrap": allow_browser_bootstrap,
                "allow_http_auth": allow_http_auth,
            },
            daemon=True,
            name="kaspi-pricing-push",
        )
        KASPI_PRICING_PUSH_THREAD.start()
        return copy.deepcopy(KASPI_PRICING_PUSH_STATE)


def run_kaspi_pricing_push_once(
    group_query: str = "",
    search_query: str = "",
    max_items: Any = KASPI_PRICING_PUSH_MAX_ITEMS,
    allow_browser_bootstrap: bool = True,
    allow_http_auth: bool = True,
) -> dict[str, Any]:
    plan = _build_push_plan(group_query, search_query, max_items)
    if plan["plannedCount"] <= 0:
        return _store_empty_push_plan(plan)

    with KASPI_PRICING_PUSH_LOCK:
        if _push_run_active_locked():
            raise KaspiPricingPushError("Отправка цен уже выполняется.")
        _mark_push_run_started_locked(plan)

    _run_kaspi_pricing_push_job(
        copy.deepcopy(plan),
        allow_browser_bootstrap=allow_browser_bootstrap,
        allow_http_auth=allow_http_auth,
    )
    return get_kaspi_pricing_push_status()


def _store_empty_push_plan(plan: dict[str, Any]) -> dict[str, Any]:
    payload = {
        **_empty_push_payload(
            status="completed",
            group_query=plan["groupQuery"],
            search_query=plan["searchQuery"],
            max_items=plan["maxItems"],
        ),
        "plannedCount": 0,
        "skippedCount": plan["skippedCount"],
        "items": plan["items"],
        "finishedAt": _now_iso(),
    }
    with KASPI_PRICING_PUSH_LOCK:
        KASPI_PRICING_PUSH_STATE.update(copy.deepcopy(payload))
        return copy.deepcopy(KASPI_PRICING_PUSH_STATE)


def _mark_push_run_started_locked(plan: dict[str, Any]) -> None:
    KASPI_PRICING_PUSH_STATE.update(
        {
            "status": "running",
            "sellerUrl": SELLER_PRODUCTS_URL,
            "groupQuery": plan["groupQuery"],
            "searchQuery": plan["searchQuery"],
            "maxItems": plan["maxItems"],
            "startedAt": _now_iso(),
            "finishedAt": None,
            "plannedCount": plan["plannedCount"],
            "pushedCount": 0,
            "failedCount": 0,
            "skippedCount": plan["skippedCount"],
            "lastError": "",
            "runInProgress": True,
            "feedGeneratedAt": None,
            "feedUrl": kaspi_pricing_service.KASPI_PRICING_FEED_URL,
            "merchantUid": "",
            "authorizedMerchantUid": "",
            "cityId": "",
            "storeId": "",
            "items": copy.deepcopy(plan["items"]),
        }
    )


def _run_kaspi_pricing_push_job(
    plan: dict[str, Any],
    *,
    allow_browser_bootstrap: bool = True,
    allow_http_auth: bool = True,
) -> None:
    driver = None
    items = copy.deepcopy(plan.get("items") or [])
    pushed_count = 0
    failed_count = 0
    skipped_count = sum(1 for item in items if item.get("status") == "skipped")
    fatal_error = ""
    feed_generated_at = None
    feed_url = kaspi_pricing_service.KASPI_PRICING_FEED_URL

    try:
        seller_api = build_cached_kaspi_pricing_seller_api()
        if seller_api is None and allow_http_auth:
            seller_api = _build_http_auth_seller_api_if_enabled(plan)
        if seller_api is None:
            if not allow_browser_bootstrap:
                raise KaspiSellerApiAuthRequiredError(
                    "Требуется авторизация Kaspi seller. Автоцикл не открывает Chrome автоматически: "
                    "нажмите авторизацию Kaspi в интерфейсе или пройдите авторизацию через Telegram."
                )
            driver = _build_seller_driver()
            seller_api = _build_seller_api(driver, allow_manual_auth_wait=False)
            cache_kaspi_pricing_seller_context(seller_api.context)
        context = seller_api.context
        target_merchant_uid = str(plan.get("targetMerchantUid") or context.merchant_uid).strip()
        target_city_id = str(plan.get("targetCityId") or context.city_id).strip()
        target_store_id = str(plan.get("targetStoreId") or context.store_id).strip()
        with KASPI_PRICING_PUSH_LOCK:
            KASPI_PRICING_PUSH_STATE.update(
                {
                    "merchantUid": target_merchant_uid,
                    "authorizedMerchantUid": context.merchant_uid,
                    "cityId": target_city_id,
                    "storeId": target_store_id,
                }
            )

        for index, item in enumerate(items):
            if item.get("status") != "planned":
                continue

            item_city_id = str(item.get("cityId") or target_city_id or context.city_id).strip()
            stock_payload = _resolve_stock_count(item, preferred_store_id=target_store_id)
            if stock_payload is None:
                item["status"] = "skipped"
                item["message"] = "Не найден stockCount для активного склада."
                skipped_count += 1
                _publish_progress(items, pushed_count, failed_count, skipped_count)
                continue
            item["stockCount"] = stock_payload["stockCount"]
            item["stockStoreId"] = stock_payload["storeId"]
            item["cityId"] = item_city_id

            try:
                response = seller_api.upload_price_and_stock(
                    sku=str(item["sku"]),
                    model=str(item["model"]),
                    price=int(item["suggestedPrice"]),
                    stock_count=int(item["stockCount"]),
                    merchant_uid=target_merchant_uid,
                    city_id=item_city_id,
                    store_id=str(item["stockStoreId"]),
                )
                protocol = _fetch_protocol_status_once(
                    seller_api,
                    str(item["sku"]),
                    merchant_uid=target_merchant_uid,
                )
                protocol_status = _classify_protocol_status(protocol)
                if protocol_status["status"] == "error":
                    item["status"] = "error"
                    item["message"] = protocol_status["message"]
                    if protocol:
                        item["protocol"] = protocol
                    failed_count += 1
                    _mark_product_push_result(
                        str(item["sku"]),
                        price=int(item["suggestedPrice"]),
                        status="error",
                        message=protocol_status["message"],
                        pushed_at=_now_iso(),
                        protocol=protocol,
                        merchant_uid=target_merchant_uid,
                        store_id=str(item["stockStoreId"]),
                    )
                    _publish_progress(items, pushed_count, failed_count, skipped_count)
                    continue
                item["status"] = protocol_status["status"]
                item["message"] = protocol_status["message"]
                item["response"] = response if isinstance(response, dict) else {}
                if protocol:
                    item["protocol"] = protocol
                    if protocol.get("appliedBeforeDateTime"):
                        item["appliedBeforeDateTime"] = protocol.get("appliedBeforeDateTime")
                item["pushedAt"] = _now_iso()
                pushed_count += 1
                _mark_product_push_result(
                    str(item["sku"]),
                    price=int(item["suggestedPrice"]),
                    status=str(item["status"]),
                    message="",
                    pushed_at=str(item["pushedAt"]),
                    protocol=protocol,
                    merchant_uid=target_merchant_uid,
                    store_id=str(item["stockStoreId"]),
                )
            except KaspiSellerApiAuthRequiredError as exc:
                clear_kaspi_pricing_seller_context()
                message = str(exc)
                item["status"] = "error"
                item["message"] = message
                failed_count += 1
                _mark_product_push_result(
                    str(item["sku"]),
                    price=int(item["suggestedPrice"]),
                    status="error",
                    message=message,
                    pushed_at=_now_iso(),
                    merchant_uid=target_merchant_uid,
                    store_id=str(item.get("stockStoreId") or ""),
                )
                for rest_item in items[index + 1 :]:
                    if rest_item.get("status") == "planned":
                        rest_item["status"] = "skipped"
                        rest_item["message"] = "Отправка остановлена: требуется повторная авторизация."
                        skipped_count += 1
                fatal_error = message
                break
            except KaspiSellerApiError as exc:
                message = str(exc)
                item["status"] = "error"
                item["message"] = message
                failed_count += 1
                _mark_product_push_result(
                    str(item["sku"]),
                    price=int(item["suggestedPrice"]),
                    status="error",
                    message=message,
                    pushed_at=_now_iso(),
                    merchant_uid=target_merchant_uid,
                    store_id=str(item.get("stockStoreId") or ""),
                )
            _publish_progress(items, pushed_count, failed_count, skipped_count)

        if pushed_count > 0:
            feed_payload = kaspi_pricing_service.build_kaspi_pricing_feed()
            feed_generated_at = feed_payload.get("generatedAt")
            feed_url = feed_payload.get("feedUrl") or feed_url
    except Exception as exc:
        fatal_error = str(exc)
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass

    if fatal_error and pushed_count <= 0:
        status = "failed"
    elif failed_count > 0 or fatal_error:
        status = "partial"
    else:
        status = "completed"

    with KASPI_PRICING_PUSH_LOCK:
        KASPI_PRICING_PUSH_STATE.update(
            {
                "status": status,
                "finishedAt": _now_iso(),
                "pushedCount": pushed_count,
                "failedCount": failed_count,
                "skippedCount": skipped_count,
                "lastError": fatal_error,
                "runInProgress": False,
                "feedGeneratedAt": feed_generated_at,
                "feedUrl": feed_url,
                "items": copy.deepcopy(items),
            }
        )


def _build_push_plan(
    group_query: str,
    search_query: str,
    max_items: Any,
) -> dict[str, Any]:
    normalized_group_query = str(group_query or "").strip()
    normalized_search_query = str(search_query or "").strip()
    if not normalized_group_query:
        raise KaspiPricingPushError("Для отправки цен выберите группу товаров.")
    normalized_max_items = _normalize_max_items(max_items)
    lowered_group_query = normalized_group_query.lower()
    lowered_search_query = normalized_search_query.lower()

    state = kaspi_pricing_service._load_state()
    products = state.get("products") or []
    if not products:
        raise KaspiPricingPushError("Сначала импортируйте XML прайс-лист Kaspi.")
    target_merchant_uid = _resolve_target_merchant_uid(state)

    items: list[dict[str, Any]] = []
    planned_count = 0
    skipped_count = 0
    for product in products:
        if not isinstance(product, dict):
            continue
        if not kaspi_pricing_service._matches_product_filters(
            product,
            lowered_group_query,
            lowered_search_query,
        ):
            continue
        suggested_price = product.get("suggestedPrice")
        current_price = product.get("currentPrice")
        if not isinstance(suggested_price, int) or suggested_price <= 0:
            continue
        if not isinstance(current_price, int) or current_price <= 0:
            continue
        if suggested_price == current_price:
            continue

        stock_payload = _resolve_stock_count(product)
        city_id = _resolve_item_city_id(product)
        item_status = "planned"
        message = ""
        if stock_payload is None:
            item_status = "skipped"
            message = "В XML нет активного склада со stockCount."
            skipped_count += 1
        else:
            planned_count += 1

        items.append(
            {
                "sku": str(product.get("sku") or "").strip(),
                "model": str(product.get("model") or "").strip(),
                "brand": str(product.get("brand") or "").strip(),
                "group": str(product.get("group") or "").strip(),
                "currentPrice": current_price,
                "suggestedPrice": suggested_price,
                "priceDelta": suggested_price - current_price,
                "cityId": city_id,
                "stockCount": stock_payload["stockCount"] if stock_payload else None,
                "stockStoreId": stock_payload["storeId"] if stock_payload else "",
                "availabilities": copy.deepcopy(product.get("availabilities") or []),
                "status": item_status,
                "message": message,
            }
        )
        if _has_pending_same_push(product, suggested_price, target_merchant_uid):
            items[-1]["status"] = "skipped"
            items[-1]["message"] = _pending_same_push_message(product)
            if item_status == "planned":
                planned_count -= 1
                skipped_count += 1

    if planned_count > normalized_max_items:
        raise KaspiPricingPushError(
            f"К отправке готово {planned_count} SKU, лимит одного запуска {normalized_max_items}. "
            "Сузьте группу или увеличьте лимит в пределах 200."
        )

    return {
        "groupQuery": normalized_group_query,
        "searchQuery": normalized_search_query,
        "maxItems": normalized_max_items,
        "targetMerchantUid": target_merchant_uid,
        "targetCityId": _first_item_value(items, "cityId"),
        "targetStoreId": _first_item_value(items, "stockStoreId"),
        "plannedCount": planned_count,
        "skippedCount": skipped_count,
        "items": items,
    }


def _resolve_target_merchant_uid(state: dict[str, Any]) -> str:
    merchant_uid = str(state.get("merchantId") or "").strip()
    return merchant_uid if merchant_uid.isdigit() else ""


def _resolve_item_city_id(item: dict[str, Any]) -> str:
    city_prices = item.get("cityPrices") or []
    if not isinstance(city_prices, list):
        return ""
    for city_price in city_prices:
        if not isinstance(city_price, dict):
            continue
        city_id = str(city_price.get("cityId") or "").strip()
        if city_id:
            return city_id
    return ""


def _first_item_value(items: list[dict[str, Any]], key: str) -> str:
    for item in items:
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


def _build_http_auth_seller_api_if_enabled(plan: dict[str, Any]):
    seller_api = _build_browser_auth_seller_api_if_enabled(plan)
    if seller_api is not None:
        cache_kaspi_pricing_seller_context(seller_api.context)
        return seller_api

    if str(os.environ.get("KASPI_SELLER_HTTP_AUTH_ENABLED") or "").strip().lower() not in TRUTHY_VALUES:
        return None
    from backend.kaspi_seller_http_auth import build_kaspi_seller_api_via_telegram_http_auth

    seller_api = build_kaspi_seller_api_via_telegram_http_auth(
        intro_message="Kaspi seller требует авторизацию для моментального обновления цен.",
        merchant_uid=str(plan.get("targetMerchantUid") or "").strip(),
        city_id=str(plan.get("targetCityId") or "").strip(),
        store_id=str(plan.get("targetStoreId") or "").strip(),
    )
    if seller_api is not None:
        if hasattr(seller_api, "resolve_default_store"):
            city_id, store_id = seller_api.resolve_default_store()
            seller_api.context = KaspiSellerContext(
                merchant_uid=str(seller_api.context.merchant_uid or "").strip(),
                city_id=str(city_id or seller_api.context.city_id or "").strip(),
                store_id=str(store_id or seller_api.context.store_id or "").strip(),
                user_agent=str(seller_api.context.user_agent or ""),
                cookies=tuple(seller_api.context.cookies or ()),
            )
        cache_kaspi_pricing_seller_context(seller_api.context)
    return seller_api


def _build_browser_auth_seller_api_if_enabled(plan: dict[str, Any]):
    try:
        from backend.kaspi_seller_browser_auth import (
            build_kaspi_seller_api_via_telegram_browser_auth,
            is_kaspi_seller_browser_auth_enabled,
        )
    except Exception:
        return None

    if not is_kaspi_seller_browser_auth_enabled():
        return None
    seller_api = build_kaspi_seller_api_via_telegram_browser_auth(
        intro_message="Kaspi seller требует авторизацию для моментального обновления цен.",
        merchant_uid=str(plan.get("targetMerchantUid") or "").strip(),
        city_id=str(plan.get("targetCityId") or "").strip(),
        store_id=str(plan.get("targetStoreId") or "").strip(),
    )
    return seller_api


def _build_seller_driver():
    from backend.kaspi_attach_workflow import _build_seller_driver as build_seller_driver

    return build_seller_driver()


def _build_seller_api(driver, *, allow_manual_auth_wait: bool = True):
    from backend.kaspi_attach_workflow import _build_seller_api as build_seller_api

    return build_seller_api(driver, allow_manual_auth_wait=allow_manual_auth_wait)


def _resolve_stock_count(
    item: dict[str, Any],
    preferred_store_id: str = "",
) -> dict[str, Any] | None:
    availabilities = item.get("availabilities") or []
    if not isinstance(availabilities, list):
        return None
    candidates: list[dict[str, Any]] = []
    for availability in availabilities:
        if not isinstance(availability, dict):
            continue
        if str(availability.get("available") or "").strip().lower() != "yes":
            continue
        stock_count = _parse_stock_count(availability.get("stockCount"))
        if stock_count is None:
            continue
        store_id = str(availability.get("storeId") or "").strip()
        candidates.append({"stockCount": stock_count, "storeId": store_id})
    if not candidates:
        return None
    normalized_store_id = str(preferred_store_id or "").strip()
    if normalized_store_id:
        for candidate in candidates:
            if candidate["storeId"] == normalized_store_id:
                return candidate
    return candidates[0]


def _parse_stock_count(value: Any) -> int | None:
    raw_value = str(value or "").strip()
    if raw_value.endswith(".0"):
        raw_value = raw_value[:-2]
    try:
        stock_count = int(raw_value)
    except (TypeError, ValueError):
        return None
    return stock_count if stock_count >= 0 else None


def _fetch_protocol_status_once(
    seller_api: Any,
    sku: str,
    merchant_uid: str = "",
) -> dict[str, Any]:
    try:
        statuses = seller_api.fetch_protocol_status([sku], merchant_uid=merchant_uid)
    except Exception:
        return {}
    if not statuses:
        return {}
    first = statuses[0]
    return first if isinstance(first, dict) else {}


def _classify_protocol_status(protocol: dict[str, Any]) -> dict[str, str]:
    if not protocol:
        return {
            "status": "submitted",
            "message": "Kaspi принял запрос, протокол еще не вернул статус применения.",
        }
    errors = protocol.get("errors") or protocol.get("errorCodes")
    if (
        protocol.get("rejected") is True
        or protocol.get("wrongPrice") is True
        or protocol.get("miscErrors") is True
        or protocol.get("klErrors") is True
        or errors
    ):
        return {
            "status": "error",
            "message": str(errors or protocol.get("status") or "Kaspi отклонил изменение цены."),
        }
    apply_before = str(protocol.get("appliedBeforeDateTime") or "").strip()
    if protocol.get("operationType") == "IN_PROGRESS":
        suffix = f" Применение до {apply_before}." if apply_before else ""
        return {
            "status": "submitted",
            "message": f"Kaspi принял цену и применяет изменение.{suffix}",
        }
    suffix = f" Применение до {apply_before}." if apply_before else ""
    return {
        "status": "accepted",
        "message": f"Kaspi принял изменение цены.{suffix}",
    }


def _has_pending_same_push(
    product: dict[str, Any],
    suggested_price: int,
    expected_merchant_uid: str = "",
) -> bool:
    status = str(product.get("lastPricePushStatus") or "").strip().lower()
    if status not in {"submitted", "accepted", "pushed"}:
        return False
    if product.get("lastPricePushPrice") != suggested_price:
        return False
    normalized_expected_merchant_uid = str(expected_merchant_uid or "").strip()
    if normalized_expected_merchant_uid:
        last_merchant_uid = _resolve_last_push_merchant_uid(product)
        if last_merchant_uid and last_merchant_uid != normalized_expected_merchant_uid:
            return False
    return not _pending_same_push_expired(product)


def _resolve_last_push_merchant_uid(product: dict[str, Any]) -> str:
    explicit_value = str(product.get("lastPricePushMerchantUid") or "").strip()
    if explicit_value:
        return explicit_value
    protocol = product.get("lastPricePushProtocol")
    if not isinstance(protocol, dict):
        return ""
    protocol_id = str(protocol.get("id") or "").strip()
    if "_" not in protocol_id:
        return ""
    prefix = protocol_id.split("_", 1)[0].strip()
    return prefix if prefix.isdigit() else ""


def _pending_same_push_expired(product: dict[str, Any]) -> bool:
    apply_before = _parse_push_datetime(product.get("lastPricePushApplyBefore"))
    if apply_before is not None:
        return _datetime_has_passed(apply_before)
    pushed_at = _parse_push_datetime(product.get("lastPricePushAt"))
    if pushed_at is None:
        return False
    fallback_deadline = pushed_at + timedelta(minutes=KASPI_PRICING_PENDING_RETRY_MINUTES)
    return _datetime_has_passed(fallback_deadline)


def _parse_push_datetime(value: Any) -> datetime | None:
    raw_value = str(value or "").strip()
    if not raw_value:
        return None
    try:
        return datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _datetime_has_passed(value: datetime) -> bool:
    if value.tzinfo is None:
        return datetime.now() >= value
    return datetime.now(value.tzinfo) >= value


def _pending_same_push_message(product: dict[str, Any]) -> str:
    apply_before = str(product.get("lastPricePushApplyBefore") or "").strip()
    if apply_before:
        return f"Эта цена уже отправлена, Kaspi применяет до {apply_before}."
    return "Эта цена уже отправлена, ожидаем применения Kaspi."


def _mark_product_push_result(
    sku: str,
    *,
    price: int,
    status: str,
    message: str,
    pushed_at: str,
    protocol: dict[str, Any] | None = None,
    merchant_uid: str = "",
    store_id: str = "",
) -> None:
    state = kaspi_pricing_service._load_state()
    for product in state.get("products") or []:
        if str(product.get("sku") or "").strip() != sku:
            continue
        product["lastPricePushAt"] = pushed_at
        product["lastPricePushPrice"] = price
        product["lastPricePushStatus"] = status
        product["lastPricePushError"] = message
        product["lastPricePushProtocol"] = protocol if isinstance(protocol, dict) else {}
        product["lastPricePushMerchantUid"] = str(merchant_uid or "").strip()
        product["lastPricePushStoreId"] = str(store_id or "").strip()
        product["lastPricePushApplyBefore"] = (
            protocol.get("appliedBeforeDateTime")
            if isinstance(protocol, dict)
            else None
        )
        break
    kaspi_pricing_service._save_state(state)


def _publish_progress(
    items: list[dict[str, Any]],
    pushed_count: int,
    failed_count: int,
    skipped_count: int,
) -> None:
    with KASPI_PRICING_PUSH_LOCK:
        KASPI_PRICING_PUSH_STATE.update(
            {
                "pushedCount": pushed_count,
                "failedCount": failed_count,
                "skippedCount": skipped_count,
                "items": copy.deepcopy(items),
            }
        )


def _empty_push_payload(
    *,
    status: str,
    group_query: str,
    search_query: str,
    max_items: int,
) -> dict[str, Any]:
    return {
        "status": status,
        "sellerUrl": SELLER_PRODUCTS_URL,
        "groupQuery": group_query,
        "searchQuery": search_query,
        "maxItems": max_items,
        "startedAt": None,
        "finishedAt": None,
        "plannedCount": 0,
        "pushedCount": 0,
        "failedCount": 0,
        "skippedCount": 0,
        "lastError": "",
        "runInProgress": False,
        "feedGeneratedAt": None,
        "feedUrl": kaspi_pricing_service.KASPI_PRICING_FEED_URL,
        "merchantUid": "",
        "authorizedMerchantUid": "",
        "cityId": "",
        "storeId": "",
        "items": [],
    }


def _normalize_max_items(value: Any) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        parsed = KASPI_PRICING_PUSH_MAX_ITEMS
    if parsed <= 0:
        raise KaspiPricingPushError("Лимит отправки должен быть больше нуля.")
    if parsed > KASPI_PRICING_PUSH_MAX_ITEMS:
        raise KaspiPricingPushError(
            f"Лимит одной отправки: не более {KASPI_PRICING_PUSH_MAX_ITEMS} SKU."
        )
    return parsed


def _sync_push_thread_status_locked() -> None:
    if (
        KASPI_PRICING_PUSH_STATE.get("runInProgress") is True
        and KASPI_PRICING_PUSH_THREAD is not None
        and not KASPI_PRICING_PUSH_THREAD.is_alive()
    ):
        KASPI_PRICING_PUSH_STATE.update(
            {
                "status": "failed",
                "finishedAt": KASPI_PRICING_PUSH_STATE.get("finishedAt") or _now_iso(),
                "lastError": KASPI_PRICING_PUSH_STATE.get("lastError")
                or "Отправка цен Kaspi остановилась.",
                "runInProgress": False,
            }
        )


def _push_thread_alive_locked() -> bool:
    return KASPI_PRICING_PUSH_THREAD is not None and KASPI_PRICING_PUSH_THREAD.is_alive()


def _push_run_active_locked() -> bool:
    return KASPI_PRICING_PUSH_STATE.get("runInProgress") is True or _push_thread_alive_locked()


def _reset_kaspi_pricing_push_state_for_tests() -> None:
    global KASPI_PRICING_PUSH_THREAD

    with KASPI_PRICING_PUSH_LOCK:
        KASPI_PRICING_PUSH_THREAD = None
        KASPI_PRICING_PUSH_STATE.update(
            _empty_push_payload(
                status="idle",
                group_query="",
                search_query="",
                max_items=KASPI_PRICING_PUSH_MAX_ITEMS,
            )
        )
    _reset_kaspi_pricing_seller_session_for_tests()


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()
