from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request


ROOT_DIR = Path(__file__).resolve().parent.parent
LOCAL_STATE_PATH = ROOT_DIR / "output" / "kaspi_pricing_state.json"
CLOUDFLARE_CONFIG_PATH = ROOT_DIR / "output" / "cloudflare_kaspi_worker.json"
DEFAULT_CITY_ID = "750000000"
DEFAULT_OWN_MERCHANT_NAME = "MiraCYL"
PRODUCT_CODE_URL_PATTERN = re.compile(r"-(\d{6,})/?$")
PRODUCT_CODE_SKU_PATTERN = re.compile(r"^(\d{6,})_")
UTC = timezone.utc


class KaspiCloudflareSyncError(RuntimeError):
    pass


def main() -> int:
    worker_config = load_worker_config()
    state = json.loads(LOCAL_STATE_PATH.read_text(encoding="utf-8"))
    payload = build_worker_config_from_state(state)
    try:
        response = post_worker_json(
            worker_config["workerUrl"],
            worker_config["adminToken"],
            "/sync",
            payload,
        )
    except KaspiCloudflareSyncError as exc:
        api_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
        if not api_token:
            raise
        put_cloudflare_kv_config(worker_config, api_token, payload)
        response = {
            "ok": True,
            "status": "synced_via_kv_api",
            "message": str(exc),
            "productCount": len(payload.get("products") or []),
        }
    run_response = post_worker_json(
        worker_config["workerUrl"],
        worker_config["adminToken"],
        "/run",
        {},
    )
    print(
        json.dumps(
            {
                "sync": response,
                "run": run_response,
                "workerUrl": worker_config["workerUrl"],
                "feedUrl": f"{worker_config['workerUrl'].rstrip('/')}/feed.xml",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def load_worker_config() -> dict[str, str]:
    if not CLOUDFLARE_CONFIG_PATH.exists():
        raise KaspiCloudflareSyncError(
            f"Cloudflare config not found: {CLOUDFLARE_CONFIG_PATH}. Run deploy first."
        )
    payload = json.loads(CLOUDFLARE_CONFIG_PATH.read_text(encoding="utf-8"))
    worker_url = str(payload.get("workerUrl") or "").strip()
    admin_token = str(payload.get("adminToken") or "").strip()
    if not worker_url or not admin_token:
        raise KaspiCloudflareSyncError("Cloudflare config is missing workerUrl/adminToken.")
    return {
        "workerUrl": worker_url.rstrip("/"),
        "adminToken": admin_token,
        "accountId": str(payload.get("accountId") or "").strip(),
        "kvNamespaceId": str(payload.get("kvNamespaceId") or "").strip(),
    }


def build_worker_config_from_state(
    state: dict[str, object],
    *,
    group_query: str = "",
    city_id: str = DEFAULT_CITY_ID,
    own_merchant_name: str = DEFAULT_OWN_MERCHANT_NAME,
) -> dict[str, object]:
    auto_cycle = state.get("autoCycle") if isinstance(state.get("autoCycle"), dict) else {}
    resolved_group = str(group_query or auto_cycle.get("groupQuery") or "").strip()
    products = state.get("products") if isinstance(state.get("products"), list) else []
    return {
        "company": str(state.get("company") or state.get("merchantId") or "").strip(),
        "merchantId": str(state.get("merchantId") or state.get("company") or "").strip(),
        "groupQuery": resolved_group,
        "cityId": city_id,
        "ownMerchantName": own_merchant_name,
        "syncedAt": datetime.now(tz=UTC).isoformat(),
        "products": [build_worker_product(item) for item in products if isinstance(item, dict)],
    }


def build_worker_product(item: dict[str, object]) -> dict[str, object]:
    public_url = str(item.get("publicCardUrl") or "").strip()
    sku = str(item.get("sku") or "").strip()
    return {
        "sku": sku,
        "model": str(item.get("model") or "").strip(),
        "brand": str(item.get("brand") or "").strip(),
        "currentPrice": item.get("currentPrice"),
        "suggestedPrice": item.get("suggestedPrice"),
        "minPrice": item.get("minPrice"),
        "maxPrice": item.get("maxPrice"),
        "step": item.get("step"),
        "group": str(item.get("group") or "").strip(),
        "enabled": item.get("enabled") is True,
        "publicCardUrl": public_url,
        "productCode": str(item.get("productCode") or extract_product_code(public_url) or extract_product_code_from_sku(sku) or "").strip(),
        "availabilities": item.get("availabilities") if isinstance(item.get("availabilities"), list) else [],
        "marketPrice": item.get("marketPrice"),
        "marketSeller": item.get("marketSeller"),
        "competitorPrice": item.get("competitorPrice"),
        "competitorSeller": item.get("competitorSeller"),
        "ownOfferPrice": item.get("ownOfferPrice"),
        "ownOfferPosition": item.get("ownOfferPosition"),
        "monitorError": item.get("monitorError"),
        "lastCheckAt": item.get("lastCheckAt"),
    }


def post_worker_json(worker_url: str, admin_token: str, path: str, payload: object) -> dict[str, object]:
    request = urllib.request.Request(
        f"{worker_url.rstrip('/')}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Dos-Seller-Token": admin_token,
            "User-Agent": "Mozilla/5.0 dos-seller-sync",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise KaspiCloudflareSyncError(f"Worker HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise KaspiCloudflareSyncError(f"Worker request failed: {exc.reason}") from exc
    return json.loads(body)


def put_cloudflare_kv_config(
    worker_config: dict[str, str],
    api_token: str,
    payload: dict[str, object],
) -> None:
    account_id = worker_config.get("accountId", "")
    namespace_id = worker_config.get("kvNamespaceId", "")
    if not account_id or not namespace_id:
        raise KaspiCloudflareSyncError("Cloudflare config is missing accountId/kvNamespaceId.")
    url = (
        "https://api.cloudflare.com/client/v4/accounts/"
        f"{account_id}/storage/kv/namespaces/{namespace_id}/values/config"
    )
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="PUT",
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise KaspiCloudflareSyncError(f"Cloudflare KV HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise KaspiCloudflareSyncError(f"Cloudflare KV request failed: {exc.reason}") from exc
    decoded = json.loads(body)
    if not decoded.get("success"):
        raise KaspiCloudflareSyncError(f"Cloudflare KV rejected config write: {body}")


def extract_product_code(value: str) -> str:
    match = PRODUCT_CODE_URL_PATTERN.search(str(value or "").strip())
    return match.group(1) if match else ""


def extract_product_code_from_sku(value: str) -> str:
    match = PRODUCT_CODE_SKU_PATTERN.search(str(value or "").strip())
    return match.group(1) if match else ""


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KaspiCloudflareSyncError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
