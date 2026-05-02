from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from backend.kaspi_attach_rules import KaspiFilterRules
from backend.workflow_logger import OUTPUT_DIR


KASPI_ATTACH_STATE_PATH = OUTPUT_DIR / "kaspi_attach_state.json"


def build_kaspi_attach_state_key(rules: KaspiFilterRules) -> str:
    payload = {
        "query": rules.search_query,
        "minWeightGrams": rules.min_weight_grams,
        "requiredProof": rules.required_proof,
        "pricePerGram": rules.price_per_gram,
        "stockCount": rules.stock_count,
        "allowedGoldColors": list(rules.allowed_gold_colors),
        "requiredProductTerms": list(rules.required_product_terms),
        "allowedInsertMarkers": list(rules.allowed_insert_markers),
        "useMarketplaceFilters": rules.use_marketplace_filters,
        "usePublicSearchDiscovery": rules.use_public_search_discovery,
        "publicPriceFacets": list(rules.public_price_facets),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def load_kaspi_attach_state(rules: KaspiFilterRules) -> dict[str, Any] | None:
    state_payload = _read_state_payload()
    return state_payload.get(build_kaspi_attach_state_key(rules))


def save_kaspi_attach_state(
    rules: KaspiFilterRules,
    *,
    next_page: int,
    status: str,
    stop_reason: str | None = None,
) -> str:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    state_payload = _read_state_payload()
    state_key = build_kaspi_attach_state_key(rules)
    state_payload[state_key] = {
        "query": rules.search_query,
        "nextPage": max(0, int(next_page)),
        "status": status,
        "stopReason": (stop_reason or "").strip() or None,
        "updatedAt": datetime.now(tz=timezone.utc).isoformat(),
    }
    KASPI_ATTACH_STATE_PATH.write_text(
        json.dumps(state_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(KASPI_ATTACH_STATE_PATH)


def _read_state_payload() -> dict[str, Any]:
    if not KASPI_ATTACH_STATE_PATH.exists():
        return {}
    try:
        payload = json.loads(KASPI_ATTACH_STATE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}
