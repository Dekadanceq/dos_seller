from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from backend.kaspi_waybill_service import (
    build_kaspi_order_notification_item,
    fetch_kaspi_order_notification_bundles,
)
from backend.workflow_logger import OUTPUT_DIR


KASPI_ORDER_NOTIFICATION_STATE_PATH = OUTPUT_DIR / "kaspi_order_notifications_state.json"
KASPI_ORDER_NOTIFICATION_MAX_SEEN_IDS = 1000
KASPI_ORDER_NOTIFICATION_MAX_MESSAGE_ORDERS = 5
KASPI_ORDER_NOTIFICATION_MAX_PRODUCT_LINES = 3
KASPI_ORDER_NOTIFICATION_SEPARATOR = "------------------------------"


class KaspiOrderNotificationError(RuntimeError):
    """Raised when Kaspi order notification state cannot be handled."""


def collect_kaspi_order_notifications() -> dict[str, Any]:
    state = _read_state()
    scan_started_at = _now_iso()
    try:
        order_bundles = fetch_kaspi_order_notification_bundles()
        orders = _build_order_items(order_bundles)
    except Exception as exc:
        state["lastScanAt"] = scan_started_at
        state["lastError"] = str(exc)
        _save_state(state)
        raise

    current_order_ids = [order["orderId"] for order in orders if order.get("orderId")]
    seen_order_ids = _normalize_seen_order_ids(state.get("seenOrderIds"))
    seen_order_id_set = set(seen_order_ids)
    initialized = state.get("initialized") is True
    if not initialized:
        updated_state = {
            **state,
            "initialized": True,
            "lastScanAt": scan_started_at,
            "lastError": "",
            "lastScannedCount": len(orders),
            "lastNotifiedCount": 0,
            "lastSeededCount": len(current_order_ids),
            "seenOrderIds": _trim_seen_order_ids(current_order_ids + seen_order_ids),
        }
        _save_state(updated_state)
        return {
            "status": "seeded",
            "scannedCount": len(orders),
            "seededCount": len(current_order_ids),
            "notifiedCount": 0,
            "orders": [],
            "lastScanAt": scan_started_at,
            "statePath": str(KASPI_ORDER_NOTIFICATION_STATE_PATH),
        }

    new_orders = [
        order
        for order in orders
        if order.get("orderId") and order["orderId"] not in seen_order_id_set
    ]
    updated_state = {
        **state,
        "initialized": True,
        "lastScanAt": scan_started_at,
        "lastError": "",
        "lastScannedCount": len(orders),
        "lastNotifiedCount": len(new_orders),
        "lastSeededCount": int(state.get("lastSeededCount") or 0),
        "seenOrderIds": _trim_seen_order_ids(current_order_ids + seen_order_ids),
    }
    _save_state(updated_state)
    return {
        "status": "ok",
        "scannedCount": len(orders),
        "notifiedCount": len(new_orders),
        "orders": new_orders,
        "lastScanAt": scan_started_at,
        "statePath": str(KASPI_ORDER_NOTIFICATION_STATE_PATH),
    }


def format_kaspi_order_notification_message(orders: list[dict[str, Any]]) -> str:
    visible_orders = [order for order in orders if isinstance(order, dict)]
    shown_orders = visible_orders[:KASPI_ORDER_NOTIFICATION_MAX_MESSAGE_ORDERS]
    lines = [
        f"Новые заказы Kaspi: {len(visible_orders)}",
        KASPI_ORDER_NOTIFICATION_SEPARATOR,
    ]
    for index, order in enumerate(shown_orders, start=1):
        code = str(order.get("orderCode") or order.get("orderId") or "-").strip()
        status = _format_status(str(order.get("status") or ""))
        price = _format_money(order.get("price"))
        phone = _format_phone(order.get("phone"))
        city = str(order.get("city") or "-").strip()
        delivery_method = str(order.get("deliveryMethod") or "-").strip()
        products = _format_products(order.get("productLines"))
        if index > 1:
            lines.append(KASPI_ORDER_NOTIFICATION_SEPARATOR)
        lines.extend(
            [
                f"Заказ: {code}",
                f"Статус: {status}",
                f"Сумма: {price}",
                f"Телефон: {phone}",
                f"Город: {city}",
                f"Доставка: {delivery_method}",
                f"Товары: {products}",
            ]
        )
    hidden_count = len(visible_orders) - len(shown_orders)
    if hidden_count > 0:
        lines.extend([KASPI_ORDER_NOTIFICATION_SEPARATOR, f"Еще заказов: {hidden_count}"])
    return "\n".join(lines).strip()


def _build_order_items(order_bundles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for order_bundle in order_bundles:
        if not isinstance(order_bundle, dict):
            continue
        item = build_kaspi_order_notification_item(order_bundle)
        if not item or not item.get("orderId"):
            continue
        items.append(item)
    return items


def _read_state(path: Path | None = None) -> dict[str, Any]:
    state_path = path or KASPI_ORDER_NOTIFICATION_STATE_PATH
    if not state_path.exists():
        return {}
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise KaspiOrderNotificationError(
            "Не удалось прочитать состояние уведомлений о заказах Kaspi."
        ) from exc
    if not isinstance(payload, dict):
        return {}
    return payload


def _save_state(state: dict[str, Any], path: Path | None = None) -> None:
    state_path = path or KASPI_ORDER_NOTIFICATION_STATE_PATH
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        raise KaspiOrderNotificationError(
            "Не удалось сохранить состояние уведомлений о заказах Kaspi."
        ) from exc


def _normalize_seen_order_ids(raw_value: Any) -> list[str]:
    if not isinstance(raw_value, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_value:
        order_id = str(item or "").strip()
        if not order_id or order_id in seen:
            continue
        seen.add(order_id)
        result.append(order_id)
    return result


def _trim_seen_order_ids(order_ids: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw_order_id in order_ids:
        order_id = str(raw_order_id or "").strip()
        if not order_id or order_id in seen:
            continue
        seen.add(order_id)
        result.append(order_id)
        if len(result) >= KASPI_ORDER_NOTIFICATION_MAX_SEEN_IDS:
            break
    return result


def _format_status(status: str) -> str:
    normalized = str(status or "").strip().upper()
    labels = {
        "APPROVED_BY_BANK": "новый, нужно обработать",
        "ACCEPTED_BY_MERCHANT": "принят магазином",
        "ASSEMBLE": "на сборке",
        "COMPLETED": "завершен",
        "CANCELLED": "отменен",
        "CANCELLING": "отменяется",
    }
    return labels.get(normalized, normalized or "-")


def _format_money(value: Any) -> str:
    try:
        numeric = float(value or 0)
    except (TypeError, ValueError):
        numeric = 0
    return f"{numeric:,.0f}".replace(",", " ") + " тг"


def _format_phone(value: Any) -> str:
    phone = str(value or "").strip()
    return phone or "недоступен через API"


def _format_products(raw_product_lines: Any) -> str:
    if not isinstance(raw_product_lines, list) or not raw_product_lines:
        return "-"
    parts: list[str] = []
    for line in raw_product_lines[:KASPI_ORDER_NOTIFICATION_MAX_PRODUCT_LINES]:
        if not isinstance(line, dict):
            continue
        title = str(line.get("title") or "Товар без названия").strip()
        quantity = int(line.get("quantity") or 0)
        suffix = f" x {quantity}" if quantity > 0 else ""
        parts.append(f"{title}{suffix}")
    hidden_count = len(raw_product_lines) - len(parts)
    if hidden_count > 0:
        parts.append(f"еще {hidden_count}")
    return "; ".join(parts) if parts else "-"


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()
