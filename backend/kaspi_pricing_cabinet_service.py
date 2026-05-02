from __future__ import annotations

import copy
from datetime import datetime, timezone
import threading
from typing import Any

from backend.kaspi_attach_workflow import SELLER_PRODUCTS_URL, _build_seller_api, _build_seller_driver
from backend.kaspi_pricing_seller_session import (
    _reset_kaspi_pricing_seller_session_for_tests,
    cache_kaspi_pricing_seller_context,
)


KASPI_PRICING_CABINET_LOCK = threading.RLock()
KASPI_PRICING_CABINET_THREAD: threading.Thread | None = None
KASPI_PRICING_CABINET_STATE: dict[str, Any] = {
    "status": "idle",
    "sellerUrl": SELLER_PRODUCTS_URL,
    "startedAt": None,
    "checkedAt": None,
    "merchantUid": "",
    "cityId": "",
    "storeId": "",
    "lastError": "",
    "runInProgress": False,
}


class KaspiPricingCabinetError(RuntimeError):
    """Raised when Kaspi pricing cannot prepare seller cabinet authorization."""


def get_kaspi_pricing_cabinet_status() -> dict[str, Any]:
    with KASPI_PRICING_CABINET_LOCK:
        _sync_cabinet_thread_status_locked()
        payload = copy.deepcopy(KASPI_PRICING_CABINET_STATE)
    try:
        from backend.kaspi_telegram_auth import get_kaspi_telegram_auth_status

        payload["telegramAuth"] = get_kaspi_telegram_auth_status()
    except Exception:
        payload["telegramAuth"] = {}
    return payload


def start_kaspi_pricing_cabinet_authorization() -> dict[str, Any]:
    global KASPI_PRICING_CABINET_THREAD

    with KASPI_PRICING_CABINET_LOCK:
        if _cabinet_thread_alive_locked():
            return copy.deepcopy(KASPI_PRICING_CABINET_STATE)

        KASPI_PRICING_CABINET_STATE.update(
            {
                "status": "waiting_for_auth",
                "sellerUrl": SELLER_PRODUCTS_URL,
                "startedAt": _now_iso(),
                "checkedAt": None,
                "merchantUid": "",
                "cityId": "",
                "storeId": "",
                "lastError": "",
                "runInProgress": True,
            }
        )
        KASPI_PRICING_CABINET_THREAD = threading.Thread(
            target=_run_kaspi_pricing_cabinet_authorization,
            daemon=True,
            name="kaspi-pricing-cabinet-auth",
        )
        KASPI_PRICING_CABINET_THREAD.start()
        return copy.deepcopy(KASPI_PRICING_CABINET_STATE)


def _run_kaspi_pricing_cabinet_authorization() -> None:
    driver = None
    try:
        driver = _build_seller_driver()
        seller_api = _build_seller_api(driver)
        context = seller_api.context
        cache_kaspi_pricing_seller_context(context)
    except Exception as exc:
        with KASPI_PRICING_CABINET_LOCK:
            KASPI_PRICING_CABINET_STATE.update(
                {
                    "status": "failed",
                    "checkedAt": _now_iso(),
                    "lastError": str(exc),
                    "runInProgress": False,
                }
            )
        return
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass

    with KASPI_PRICING_CABINET_LOCK:
        KASPI_PRICING_CABINET_STATE.update(
            {
                "status": "authorized",
                "checkedAt": _now_iso(),
                "merchantUid": context.merchant_uid,
                "cityId": context.city_id,
                "storeId": context.store_id,
                "lastError": "",
                "runInProgress": False,
            }
        )


def _sync_cabinet_thread_status_locked() -> None:
    if (
        KASPI_PRICING_CABINET_STATE.get("runInProgress") is True
        and KASPI_PRICING_CABINET_THREAD is not None
        and not KASPI_PRICING_CABINET_THREAD.is_alive()
    ):
        KASPI_PRICING_CABINET_STATE.update(
            {
                "status": "failed",
                "checkedAt": KASPI_PRICING_CABINET_STATE.get("checkedAt") or _now_iso(),
                "lastError": KASPI_PRICING_CABINET_STATE.get("lastError")
                or "Проверка авторизации Kaspi seller остановилась.",
                "runInProgress": False,
            }
        )


def _cabinet_thread_alive_locked() -> bool:
    return KASPI_PRICING_CABINET_THREAD is not None and KASPI_PRICING_CABINET_THREAD.is_alive()


def _reset_kaspi_pricing_cabinet_state_for_tests() -> None:
    global KASPI_PRICING_CABINET_THREAD

    with KASPI_PRICING_CABINET_LOCK:
        KASPI_PRICING_CABINET_THREAD = None
        KASPI_PRICING_CABINET_STATE.update(
            {
                "status": "idle",
                "sellerUrl": SELLER_PRODUCTS_URL,
                "startedAt": None,
                "checkedAt": None,
                "merchantUid": "",
                "cityId": "",
                "storeId": "",
                "lastError": "",
                "runInProgress": False,
            }
        )
    _reset_kaspi_pricing_seller_session_for_tests()


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()
