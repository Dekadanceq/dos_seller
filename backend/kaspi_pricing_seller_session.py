from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import threading

from backend.kaspi_seller_api import KaspiSellerApi, KaspiSellerContext


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_KASPI_PRICING_SELLER_SESSION_PATH = ROOT_DIR / "output" / "kaspi_seller_session.json"
KASPI_PRICING_SELLER_SESSION_PATH = Path(
    os.environ.get("KASPI_PRICING_SELLER_SESSION_PATH")
    or DEFAULT_KASPI_PRICING_SELLER_SESSION_PATH
)
KASPI_PRICING_SELLER_SESSION_LOCK = threading.RLock()
KASPI_PRICING_SELLER_CONTEXT: KaspiSellerContext | None = None


def cache_kaspi_pricing_seller_context(context: KaspiSellerContext) -> None:
    normalized_context = _normalize_context(context)
    with KASPI_PRICING_SELLER_SESSION_LOCK:
        global KASPI_PRICING_SELLER_CONTEXT
        KASPI_PRICING_SELLER_CONTEXT = normalized_context
        _save_context_to_disk(normalized_context)


def build_cached_kaspi_pricing_seller_api() -> KaspiSellerApi | None:
    global KASPI_PRICING_SELLER_CONTEXT
    with KASPI_PRICING_SELLER_SESSION_LOCK:
        context = KASPI_PRICING_SELLER_CONTEXT
        if context is None:
            context = _load_context_from_disk()
            if context is not None:
                KASPI_PRICING_SELLER_CONTEXT = context
    if context is None:
        return None
    return KaspiSellerApi(context)


def clear_kaspi_pricing_seller_context() -> None:
    with KASPI_PRICING_SELLER_SESSION_LOCK:
        global KASPI_PRICING_SELLER_CONTEXT
        KASPI_PRICING_SELLER_CONTEXT = None
        try:
            KASPI_PRICING_SELLER_SESSION_PATH.unlink()
        except FileNotFoundError:
            pass


def _reset_kaspi_pricing_seller_session_for_tests() -> None:
    with KASPI_PRICING_SELLER_SESSION_LOCK:
        global KASPI_PRICING_SELLER_CONTEXT
        KASPI_PRICING_SELLER_CONTEXT = None
        if KASPI_PRICING_SELLER_SESSION_PATH == DEFAULT_KASPI_PRICING_SELLER_SESSION_PATH:
            return
        try:
            KASPI_PRICING_SELLER_SESSION_PATH.unlink()
        except FileNotFoundError:
            pass


def _normalize_context(context: KaspiSellerContext) -> KaspiSellerContext:
    return KaspiSellerContext(
        merchant_uid=str(context.merchant_uid or "").strip(),
        city_id=str(context.city_id or "").strip(),
        store_id=str(context.store_id or "").strip(),
        user_agent=str(context.user_agent or ""),
        cookies=tuple(copy.deepcopy(list(context.cookies or ()))),
    )


def _context_to_payload(context: KaspiSellerContext) -> dict[str, object]:
    return {
        "merchantUid": context.merchant_uid,
        "cityId": context.city_id,
        "storeId": context.store_id,
        "userAgent": context.user_agent,
        "cookies": list(copy.deepcopy(context.cookies or ())),
    }


def _context_from_payload(payload: dict[str, object]) -> KaspiSellerContext | None:
    cookies = payload.get("cookies")
    if not isinstance(cookies, list) or not cookies:
        return None
    context = KaspiSellerContext(
        merchant_uid=str(payload.get("merchantUid") or "").strip(),
        city_id=str(payload.get("cityId") or "").strip(),
        store_id=str(payload.get("storeId") or "").strip(),
        user_agent=str(payload.get("userAgent") or ""),
        cookies=tuple(copy.deepcopy(cookies)),
    )
    if not context.merchant_uid:
        return None
    return context


def _save_context_to_disk(context: KaspiSellerContext) -> None:
    KASPI_PRICING_SELLER_SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = KASPI_PRICING_SELLER_SESSION_PATH.with_name(
        f".{KASPI_PRICING_SELLER_SESSION_PATH.name}.tmp"
    )
    tmp_path.write_text(
        json.dumps(_context_to_payload(context), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_path.replace(KASPI_PRICING_SELLER_SESSION_PATH)
    try:
        os.chmod(KASPI_PRICING_SELLER_SESSION_PATH, 0o600)
    except OSError:
        pass


def _load_context_from_disk() -> KaspiSellerContext | None:
    try:
        payload = json.loads(
            KASPI_PRICING_SELLER_SESSION_PATH.read_text(encoding="utf-8")
        )
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    if not isinstance(payload, dict):
        return None
    return _context_from_payload(payload)
