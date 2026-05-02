from __future__ import annotations

import json
import os
from typing import Any
import urllib.error
import urllib.request


TRUTHY_VALUES = {"1", "true", "yes", "on", "y", "да"}
DEFAULT_CLOUDFLARE_FEED_URL = "https://dos-seller-kaspi-demping.dos-seller-madi.workers.dev/feed.xml"


class KaspiPricingCloudFeedError(RuntimeError):
    """Raised when cloud XML feed mirroring cannot continue."""


def is_kaspi_pricing_cloud_feed_mode_enabled() -> bool:
    return str(os.environ.get("KASPI_PRICING_CLOUD_FEED_MODE") or "").strip().lower() in TRUTHY_VALUES


def get_kaspi_pricing_cloud_feed_url() -> str:
    configured_url = str(os.environ.get("KASPI_PRICING_CLOUD_FEED_URL") or "").strip()
    if configured_url:
        return configured_url
    worker_url = str(os.environ.get("KASPI_CLOUD_MIRROR_WORKER_URL") or "").strip().rstrip("/")
    if worker_url:
        return f"{worker_url}/feed.xml"
    return DEFAULT_CLOUDFLARE_FEED_URL


def mirror_kaspi_pricing_feed(feed_text: str, status: dict[str, Any]) -> dict[str, Any]:
    worker_url = str(os.environ.get("KASPI_CLOUD_MIRROR_WORKER_URL") or "").strip().rstrip("/")
    admin_token = str(os.environ.get("KASPI_CLOUD_MIRROR_WORKER_TOKEN") or "").strip()
    if not worker_url or not admin_token:
        raise KaspiPricingCloudFeedError(
            "Не настроено зеркало Cloudflare: KASPI_CLOUD_MIRROR_WORKER_URL/TOKEN."
        )
    normalized_feed = str(feed_text or "")
    if "<kaspi_catalog" not in normalized_feed and ":kaspi_catalog" not in normalized_feed:
        raise KaspiPricingCloudFeedError("XML feed Kaspi пустой или некорректный.")

    body = json.dumps(
        {"feed": normalized_feed, "status": status},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{worker_url}/mirror",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-Dos-Seller-Token": admin_token,
            "User-Agent": "Mozilla/5.0 dos-seller-cloud-feed",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise KaspiPricingCloudFeedError(f"Cloudflare mirror HTTP {exc.code}: {body_text}") from exc
    except urllib.error.URLError as exc:
        raise KaspiPricingCloudFeedError(f"Cloudflare mirror request failed: {exc.reason}") from exc

    try:
        decoded = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise KaspiPricingCloudFeedError("Cloudflare mirror вернул невалидный JSON.") from exc
    if not isinstance(decoded, dict) or decoded.get("ok") is False:
        raise KaspiPricingCloudFeedError(f"Cloudflare mirror rejected feed: {payload}")
    return {
        **decoded,
        "feedUrl": get_kaspi_pricing_cloud_feed_url(),
    }
