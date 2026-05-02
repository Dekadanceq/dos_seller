from __future__ import annotations

from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("KASPI_CLOUD_DATA_DIR", ROOT_DIR / "output"))
STATE_PATH = DATA_DIR / "kaspi_cloud_state.json"
FEED_PATH = DATA_DIR / "kaspi_pricefeed.xml"
STATUS_PATH = DATA_DIR / "kaspi_cloud_status.json"
PUBLIC_OFFERS_URL_TEMPLATE = "https://kaspi.kz/yml/offer-view/offers/{product_id}"
DEFAULT_CITY_ID = "750000000"
DEFAULT_OWN_MERCHANT_NAME = "MiraCYL"
DEFAULT_INTERVAL_SECONDS = 300
DEFAULT_TELEGRAM_STATUS_INTERVAL_SECONDS = 900
PRODUCT_CODE_URL_PATTERN = re.compile(r"-(\d{6,})/?$")
PRODUCT_CODE_SKU_PATTERN = re.compile(r"^(\d{6,})_")
SHOPPING_NAMESPACE = "kaspiShopping"
XSI_NAMESPACE = "http://www.w3.org/2001/XMLSchema-instance"
UTC = timezone.utc


class KaspiCloudAgentError(RuntimeError):
    pass


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    if not args:
        args = ["serve"]
    command = args[0]
    if command == "sync":
        payload = json.load(sys.stdin)
        sync_state(payload)
        print(json.dumps(read_status(), ensure_ascii=False, indent=2))
        return 0
    if command == "run-once":
        print(json.dumps(run_cycle("manual"), ensure_ascii=False, indent=2))
        return 0
    if command == "serve":
        host = os.environ.get("HOST", "0.0.0.0")
        port = int(os.environ.get("PORT", "8080"))
        interval = int(os.environ.get("KASPI_CLOUD_INTERVAL_SECONDS", str(DEFAULT_INTERVAL_SECONDS)))
        start_background_loop(interval)
        server = ThreadingHTTPServer((host, port), AgentHandler)
        print(f"Kaspi cloud agent serving on http://{host}:{port}", flush=True)
        server.serve_forever()
        return 0
    raise KaspiCloudAgentError(f"Unknown command: {command}")


class AgentHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path in {"/", "/health"}:
            self._send_json({"ok": True, "service": "kaspi-cloud-agent"})
            return
        if parsed.path == "/status":
            self._send_json(read_status())
            return
        if parsed.path == "/feed.xml":
            self._send_xml(read_feed())
            return
        self._send_json({"ok": False, "error": "not_found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        try:
            if parsed.path == "/sync":
                require_admin(self.headers.get("X-Dos-Seller-Token"))
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or "0")))
                sync_state(payload)
                self._send_json(read_status())
                return
            if parsed.path == "/run":
                require_admin(self.headers.get("X-Dos-Seller-Token"))
                self._send_json(run_cycle("manual"))
                return
            self._send_json({"ok": False, "error": "not_found"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_json(
                {"ok": False, "error": "request_failed", "message": str(exc)},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_xml(self, payload: bytes) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/xml; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def start_background_loop(interval_seconds: int) -> None:
    thread = threading.Thread(
        target=background_loop,
        args=(max(60, int(interval_seconds)),),
        daemon=True,
        name="kaspi-cloud-agent-loop",
    )
    thread.start()


def background_loop(interval_seconds: int) -> None:
    while True:
        try:
            if STATE_PATH.exists():
                run_cycle("auto")
        except Exception as exc:
            write_status({"ok": False, "status": "failed", "lastError": str(exc), "checkedAt": now_iso()})
        time.sleep(interval_seconds)


def sync_state(payload: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    state = normalize_state(payload)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    FEED_PATH.write_text(build_feed_xml(state), encoding="utf-8")
    write_status(
        status := {
            "ok": True,
            "status": "synced",
            "groupQuery": state.get("groupQuery") or "",
            "checkedAt": now_iso(),
            "checkedCount": 0,
            "changedCount": 0,
            "errorCount": 0,
            "productCount": len(state.get("products") or []),
            "activeCount": count_active_products(state),
            "feedUrl": "/feed.xml",
        }
    )
    mirror_worker_feed(status)


def run_cycle(trigger: str) -> dict[str, Any]:
    state = read_state()
    previous_status = read_status()
    group = str(state.get("groupQuery") or "").strip().lower()
    checked_count = 0
    changed_count = 0
    errors: list[dict[str, str]] = []
    for product in state.get("products") or []:
        if not is_monitored_product(product, group):
            continue
        checked_count += 1
        try:
            snapshot = fetch_market_snapshot(product, state)
            base_price = effective_current_price(product)
            apply_snapshot(product, snapshot)
            target_market_price = (
                snapshot.get("competitorPrice")
                if snapshot.get("ownOfferIsLowest") is True
                else snapshot.get("marketPrice")
            )
            if snapshot.get("ownOfferIsLowest") is True and target_market_price is None:
                suggested = base_price
            else:
                suggested = suggest_price(
                    current_price=base_price,
                    original_price=product.get("currentPrice"),
                    market_price=target_market_price,
                    min_price=product.get("minPrice"),
                    max_price=product.get("maxPrice"),
                    step=product.get("step") or 100,
                )
            product["suggestedPrice"] = suggested
            product["monitorError"] = ""
            product["lastCheckAt"] = now_iso()
            if suggested is not None and suggested != base_price:
                changed_count += 1
        except Exception as exc:
            product["monitorError"] = str(exc)
            product["lastCheckAt"] = now_iso()
            errors.append({"sku": str(product.get("sku") or ""), "message": str(exc)})
    state["lastRepricedAt"] = now_iso()
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    FEED_PATH.write_text(build_feed_xml(state), encoding="utf-8")
    status = {
        "ok": len(errors) == 0,
        "status": "completed" if not errors else "partial",
        "trigger": trigger,
        "groupQuery": state.get("groupQuery") or "",
        "checkedAt": now_iso(),
        "checkedCount": checked_count,
        "changedCount": changed_count,
        "errorCount": len(errors),
        "errors": errors[:20],
        "productCount": len(state.get("products") or []),
        "activeCount": count_active_products(state),
        "feedUrl": "/feed.xml",
    }
    status["lastTelegramAt"] = previous_status.get("lastTelegramAt")
    if should_send_telegram_status(status, previous_status):
        send_telegram_status(status)
        status["lastTelegramAt"] = now_iso()
    write_status(status)
    mirror_worker_feed(status)
    return status


def read_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        raise KaspiCloudAgentError("Cloud agent state is empty. Run /sync first.")
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def read_status() -> dict[str, Any]:
    if not STATUS_PATH.exists():
        return {"ok": True, "status": "empty"}
    return json.loads(STATUS_PATH.read_text(encoding="utf-8"))


def read_feed() -> bytes:
    if not FEED_PATH.exists():
        state = read_state()
        FEED_PATH.write_text(build_feed_xml(state), encoding="utf-8")
    return FEED_PATH.read_bytes()


def write_status(status: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATUS_PATH.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_state(payload: dict[str, Any]) -> dict[str, Any]:
    auto = payload.get("autoCycle") if isinstance(payload.get("autoCycle"), dict) else {}
    products = payload.get("products") if isinstance(payload.get("products"), list) else []
    return {
        "company": str(payload.get("company") or payload.get("merchantId") or "").strip(),
        "merchantId": str(payload.get("merchantId") or payload.get("company") or "").strip(),
        "groupQuery": str(payload.get("groupQuery") or auto.get("groupQuery") or "").strip(),
        "cityId": str(payload.get("cityId") or DEFAULT_CITY_ID).strip(),
        "ownMerchantName": str(payload.get("ownMerchantName") or DEFAULT_OWN_MERCHANT_NAME).strip(),
        "syncedAt": now_iso(),
        "lastRepricedAt": payload.get("lastRepricedAt"),
        "products": [normalize_product(item) for item in products if isinstance(item, dict)],
    }


def normalize_product(item: dict[str, Any]) -> dict[str, Any]:
    sku = str(item.get("sku") or "").strip()
    public_url = str(item.get("publicCardUrl") or "").strip()
    return {
        "sku": sku,
        "model": str(item.get("model") or "").strip(),
        "brand": str(item.get("brand") or "").strip(),
        "currentPrice": normalize_price(item.get("currentPrice")),
        "cityPrices": item.get("cityPrices") if isinstance(item.get("cityPrices"), list) else [],
        "availabilities": item.get("availabilities") if isinstance(item.get("availabilities"), list) else [],
        "group": str(item.get("group") or "").strip(),
        "enabled": item.get("enabled") is True,
        "minPrice": normalize_price(item.get("minPrice")),
        "maxPrice": normalize_price(item.get("maxPrice")),
        "step": normalize_price(item.get("step")) or 100,
        "publicCardUrl": public_url,
        "productCode": str(item.get("productCode") or extract_product_code(public_url) or extract_product_code_from_sku(sku) or "").strip(),
        "marketPrice": normalize_price(item.get("marketPrice")),
        "marketSeller": str(item.get("marketSeller") or ""),
        "competitorPrice": normalize_price(item.get("competitorPrice")),
        "competitorSeller": str(item.get("competitorSeller") or ""),
        "ownOfferPrice": normalize_price(item.get("ownOfferPrice")),
        "ownOfferIsLowest": item.get("ownOfferIsLowest") is True,
        "ownOfferPosition": normalize_price(item.get("ownOfferPosition")),
        "offerCount": normalize_price(item.get("offerCount")),
        "suggestedPrice": normalize_price(item.get("suggestedPrice")),
        "monitorError": str(item.get("monitorError") or ""),
        "lastCheckAt": item.get("lastCheckAt"),
    }


def is_monitored_product(product: dict[str, Any], lowered_group: str) -> bool:
    if product.get("enabled") is not True:
        return False
    if lowered_group and str(product.get("group") or "").strip().lower() != lowered_group:
        return False
    return bool(product.get("sku") and (product.get("productCode") or product.get("publicCardUrl")))


def count_active_products(state: dict[str, Any]) -> int:
    group = str(state.get("groupQuery") or "").strip().lower()
    return sum(1 for item in state.get("products") or [] if is_monitored_product(item, group))


def fetch_market_snapshot(product: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    product_id = str(product.get("productCode") or "").strip()
    if not product_id:
        raise KaspiCloudAgentError("Не найден код товара Kaspi.")
    url = PUBLIC_OFFERS_URL_TEMPLATE.format(product_id=urllib.parse.quote(product_id))
    body = json.dumps(
        {
            "cityId": state.get("cityId") or DEFAULT_CITY_ID,
            "sort": True,
            "limit": 10,
            "page": 0,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "ru-RU,ru;q=0.9",
            "Content-Type": "application/json",
            "X-KS-City": state.get("cityId") or DEFAULT_CITY_ID,
            "Referer": product.get("publicCardUrl")
            or f"https://kaspi.kz/shop/p/product-{product_id}/",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        fallback = fetch_schema_market_snapshot(product, f"Kaspi offers HTTP {exc.code}")
        if fallback:
            return fallback
        raise KaspiCloudAgentError(f"Kaspi offers HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise KaspiCloudAgentError(f"Kaspi offers request failed: {exc.reason}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise KaspiCloudAgentError("Kaspi offers timeout") from exc
    offers = payload.get("offers") if isinstance(payload, dict) else None
    if not isinstance(offers, list) or not offers:
        raise KaspiCloudAgentError("Kaspi не вернул список продавцов.")
    return extract_snapshot_from_offers(offers, str(state.get("ownMerchantName") or DEFAULT_OWN_MERCHANT_NAME))


def fetch_schema_market_snapshot(product: dict[str, Any], fallback_reason: str) -> dict[str, Any] | None:
    public_url = str(product.get("publicCardUrl") or "").strip()
    if not public_url:
        return None
    request = urllib.request.Request(
        public_url,
        method="GET",
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "ru-RU,ru;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            page = response.read().decode("utf-8", errors="replace")
    except Exception:
        return None
    price = extract_schema_price(page)
    if not price:
        return None
    current_price = effective_current_price(product)
    competitor_price = price if current_price and price < current_price else None
    return {
        "marketPrice": price,
        "marketSeller": "",
        "marketMerchantId": "",
        "marketMerchantSku": "",
        "competitorPrice": competitor_price,
        "competitorSeller": "",
        "competitorMerchantId": "",
        "competitorMerchantSku": "",
        "ownOfferPrice": current_price,
        "ownOfferIsLowest": competitor_price is None,
        "ownOfferPosition": 1 if competitor_price is None else None,
        "offerCount": None,
        "source": "schema_fallback",
        "fallbackReason": fallback_reason,
    }


def extract_schema_price(page: str) -> int | None:
    scripts = re.findall(
        r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>([\s\S]*?)</script>",
        str(page or ""),
        flags=re.IGNORECASE,
    )
    for script in scripts:
        if '"@type": "Product"' not in script and '"@type":"Product"' not in script:
            continue
        match = re.search(r'"price"\s*:\s*"?(\d[\d\s]*)"?', script)
        if match:
            return normalize_price(match.group(1))
    return None


def extract_snapshot_from_offers(offers: list[Any], own_merchant_name: str) -> dict[str, Any]:
    normalized_own = normalize_merchant_name(own_merchant_name)
    parsed: list[dict[str, Any]] = []
    for offer in offers:
        if not isinstance(offer, dict):
            continue
        price = normalize_price(offer.get("price"))
        if price is None:
            continue
        parsed.append(
            {
                "price": price,
                "merchantName": str(offer.get("merchantName") or "").strip(),
                "merchantId": str(offer.get("merchantId") or "").strip(),
                "merchantSku": str(offer.get("merchantSku") or "").strip(),
            }
        )
    if not parsed:
        raise KaspiCloudAgentError("Kaspi не вернул цены продавцов.")
    parsed.sort(key=lambda item: item["price"])
    lowest = parsed[0]
    own_offer = None
    own_position = None
    competitor = None
    for index, offer in enumerate(parsed, start=1):
        if normalize_merchant_name(offer.get("merchantName")) == normalized_own:
            if own_offer is None:
                own_offer = offer
                own_position = index
            continue
        if competitor is None:
            competitor = offer
    return {
        "marketPrice": lowest["price"],
        "marketSeller": lowest.get("merchantName") or "",
        "marketMerchantId": lowest.get("merchantId") or "",
        "marketMerchantSku": lowest.get("merchantSku") or "",
        "competitorPrice": competitor["price"] if competitor else None,
        "competitorSeller": competitor.get("merchantName") if competitor else "",
        "competitorMerchantId": competitor.get("merchantId") if competitor else "",
        "competitorMerchantSku": competitor.get("merchantSku") if competitor else "",
        "ownOfferPrice": own_offer["price"] if own_offer else None,
        "ownOfferIsLowest": own_position == 1,
        "ownOfferPosition": own_position,
        "offerCount": len(parsed),
    }


def apply_snapshot(product: dict[str, Any], snapshot: dict[str, Any]) -> None:
    for key in (
        "marketPrice",
        "marketSeller",
        "marketMerchantId",
        "marketMerchantSku",
        "competitorPrice",
        "competitorSeller",
        "competitorMerchantId",
        "competitorMerchantSku",
        "ownOfferPrice",
        "ownOfferIsLowest",
        "ownOfferPosition",
        "offerCount",
    ):
        product[key] = snapshot.get(key)
    own_price = normalize_price(snapshot.get("ownOfferPrice"))
    if own_price:
        product["currentPrice"] = own_price


def suggest_price(
    current_price: int | None,
    original_price: int | None,
    market_price: int | None,
    min_price: int | None,
    max_price: int | None,
    step: int,
) -> int | None:
    current = normalize_price(current_price)
    market = normalize_price(market_price)
    if current is None or market is None:
        return None
    target = market - max(1, int(step))
    suggested = target
    min_value = normalize_price(min_price)
    max_value = normalize_price(max_price)
    if min_value is not None:
        suggested = max(min_value, suggested)
    if max_value is not None:
        suggested = min(max_value, suggested)
    if suggested <= 0:
        return None
    original = normalize_price(original_price)
    if original and target <= original and suggested > original:
        return original
    if target <= current and suggested > current:
        return current
    return suggested


def build_feed_xml(state: dict[str, Any]) -> str:
    ET.register_namespace("", SHOPPING_NAMESPACE)
    ET.register_namespace("xsi", XSI_NAMESPACE)
    root = ET.Element(
        f"{{{SHOPPING_NAMESPACE}}}kaspi_catalog",
        {
            "date": now_iso(),
            f"{{{XSI_NAMESPACE}}}schemaLocation": "kaspiShopping http://kaspi.kz/kaspishopping.xsd",
        },
    )
    ET.SubElement(root, f"{{{SHOPPING_NAMESPACE}}}company").text = str(
        state.get("company") or "DOS Seller"
    )
    ET.SubElement(root, f"{{{SHOPPING_NAMESPACE}}}merchantid").text = str(
        state.get("merchantId") or "UNKNOWN"
    )
    offers = ET.SubElement(root, f"{{{SHOPPING_NAMESPACE}}}offers")
    for item in state.get("products") or []:
        sku = str(item.get("sku") or "").strip()
        if not sku:
            continue
        offer = ET.SubElement(offers, f"{{{SHOPPING_NAMESPACE}}}offer", {"sku": sku})
        ET.SubElement(offer, f"{{{SHOPPING_NAMESPACE}}}model").text = str(item.get("model") or "")
        ET.SubElement(offer, f"{{{SHOPPING_NAMESPACE}}}brand").text = str(item.get("brand") or "")
        availabilities = ET.SubElement(offer, f"{{{SHOPPING_NAMESPACE}}}availabilities")
        for availability in item.get("availabilities") or []:
            attrs = {
                "available": str(availability.get("available") or "yes"),
                "storeId": str(availability.get("storeId") or ""),
            }
            if availability.get("preOrder") not in ("", None):
                attrs["preOrder"] = str(availability.get("preOrder"))
            if availability.get("stockCount") not in ("", None):
                attrs["stockCount"] = str(availability.get("stockCount"))
            ET.SubElement(availabilities, f"{{{SHOPPING_NAMESPACE}}}availability", attrs)
        price = effective_feed_price(item)
        if item.get("cityPrices"):
            city_prices = ET.SubElement(offer, f"{{{SHOPPING_NAMESPACE}}}cityprices")
            for city_price in item.get("cityPrices") or []:
                entry = ET.SubElement(
                    city_prices,
                    f"{{{SHOPPING_NAMESPACE}}}cityprice",
                    {"cityId": str(city_price.get("cityId") or "")},
                )
                entry.text = str(price)
        else:
            ET.SubElement(offer, f"{{{SHOPPING_NAMESPACE}}}price").text = str(price)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True).decode("utf-8")


def effective_current_price(product: dict[str, Any]) -> int | None:
    suggested = normalize_price(product.get("suggestedPrice"))
    return suggested or normalize_price(product.get("currentPrice"))


def effective_feed_price(product: dict[str, Any]) -> int:
    price = normalize_price(product.get("suggestedPrice")) or normalize_price(product.get("currentPrice"))
    if not price:
        raise KaspiCloudAgentError(f"У товара sku={product.get('sku')} нет цены для feed.")
    return price


def normalize_price(value: Any) -> int | None:
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, float) and value > 0:
        return int(round(value))
    digits = re.sub(r"[^\d]", "", str(value or ""))
    if not digits:
        return None
    parsed = int(digits)
    return parsed if parsed > 0 else None


def normalize_merchant_name(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def extract_product_code(value: Any) -> str:
    match = PRODUCT_CODE_URL_PATTERN.search(str(value or "").strip())
    return match.group(1) if match else ""


def extract_product_code_from_sku(value: Any) -> str:
    match = PRODUCT_CODE_SKU_PATTERN.search(str(value or "").strip())
    return match.group(1) if match else ""


def require_admin(value: str | None) -> None:
    expected = os.environ.get("KASPI_CLOUD_ADMIN_TOKEN", "").strip()
    if expected and value != expected:
        raise KaspiCloudAgentError("Unauthorized")


def should_send_telegram_status(status: dict[str, Any], previous_status: dict[str, Any]) -> bool:
    if status.get("changedCount"):
        return True
    interval = normalize_price(os.environ.get("KASPI_CLOUD_TELEGRAM_STATUS_INTERVAL_SECONDS"))
    interval = interval or DEFAULT_TELEGRAM_STATUS_INTERVAL_SECONDS
    last_value = previous_status.get("lastTelegramAt")
    if not last_value:
        return True
    try:
        last_sent = datetime.fromisoformat(str(last_value).replace("Z", "+00:00"))
    except ValueError:
        return True
    if last_sent.tzinfo is None:
        last_sent = last_sent.replace(tzinfo=UTC)
    return (datetime.now(tz=UTC) - last_sent).total_seconds() >= interval


def send_telegram_status(status: dict[str, Any]) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_ids = [item.strip() for item in os.environ.get("TELEGRAM_CHAT_IDS", "").split(",") if item.strip()]
    if not token or not chat_ids:
        return
    text = "\n".join(
        [
            "Демпинг Google VM",
            f"Группа: {status.get('groupQuery') or '-'}",
            f"Проверено: {status.get('checkedCount') or 0}",
            f"Изменено: {status.get('changedCount') or 0}",
            f"Ошибок: {status.get('errorCount') or 0}",
        ]
    )
    for chat_id in chat_ids:
        body = json.dumps({"chat_id": chat_id, "text": text}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20):
                pass
        except Exception:
            pass


def mirror_worker_feed(status: dict[str, Any]) -> None:
    worker_url = os.environ.get("KASPI_CLOUD_MIRROR_WORKER_URL", "").strip().rstrip("/")
    admin_token = os.environ.get("KASPI_CLOUD_MIRROR_WORKER_TOKEN", "").strip()
    if not worker_url or not admin_token:
        return
    feed = read_feed().decode("utf-8", errors="replace")
    body = json.dumps({"feed": feed, "status": status}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{worker_url}/mirror",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-Dos-Seller-Token": admin_token,
            "User-Agent": "Mozilla/5.0 dos-seller-google-vm",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120):
            pass
    except urllib.error.HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise KaspiCloudAgentError(f"Cloudflare mirror HTTP {exc.code}: {message}") from exc
    except urllib.error.URLError as exc:
        raise KaspiCloudAgentError(f"Cloudflare mirror request failed: {exc.reason}") from exc


def now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
