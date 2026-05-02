from __future__ import annotations

from dataclasses import dataclass
from html import unescape
import json
import re
from typing import Any


PRODUCT_CODE_PATTERN = re.compile(r"Код товара\s*:?\s*(\d{6,})", re.IGNORECASE)
PRODUCT_URL_CODE_PATTERN = re.compile(r"/shop/p/[^/?#]*-(\d{6,})(?:/|\?|$)", re.IGNORECASE)
MERCHANT_UID_PATTERN = re.compile(r"\bID\s*-\s*(\d{5,})\b", re.IGNORECASE)
WEIGHT_PATTERN = re.compile(
    r"(?:вес(?:\s+товара)?|масса)\s*([0-9]+(?:[.,][0-9]+)?)\s*г\b",
    re.IGNORECASE,
)
PROOF_PATTERN = re.compile(r"\b585\b")
LD_JSON_PATTERN = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class KaspiFilterRules:
    search_query: str = "колье золотое"
    min_weight_grams: float = 2.0
    required_proof: str = "585"
    price_per_gram: int = 80000
    stock_count: int = 10
    allowed_gold_colors: tuple[str, ...] = ("желтое золото", "красное золото")
    required_product_terms: tuple[str, ...] = ("колье",)
    allowed_insert_markers: tuple[str, ...] = ("фианит", "без вставки", "без вставок")
    use_marketplace_filters: bool = False
    use_public_search_discovery: bool = False
    public_price_facets: tuple[str, ...] = ()


@dataclass(frozen=True)
class KaspiCandidateEvaluation:
    eligible: bool
    master_sku: str | None
    title: str
    brand: str
    category: str
    description: str
    weight_grams: float | None
    price: int | None
    detected_gold_colors: tuple[str, ...]
    reasons: tuple[str, ...]
    source_url: str


def normalize_text(value: str) -> str:
    return " ".join(unescape(value or "").replace("\xa0", " ").split())


def extract_product_code(value: str) -> str | None:
    match = PRODUCT_CODE_PATTERN.search(value or "")
    if not match:
        return None
    return match.group(1)


def extract_product_code_from_url(value: str) -> str | None:
    match = PRODUCT_URL_CODE_PATTERN.search(value or "")
    if not match:
        return None
    return match.group(1)


def extract_merchant_uid(value: str) -> str | None:
    match = MERCHANT_UID_PATTERN.search(value or "")
    if not match:
        return None
    return match.group(1)


def parse_weight_grams(value: str) -> float | None:
    match = WEIGHT_PATTERN.search(normalize_text(value))
    if not match:
        return None
    return float(match.group(1).replace(",", "."))


def calculate_price(weight_grams: float | None, price_per_gram: int) -> int | None:
    if weight_grams is None:
        return None
    return int(round(weight_grams * price_per_gram))


def detect_gold_colors(value: str, allowed_colors: tuple[str, ...]) -> tuple[str, ...]:
    haystack = normalize_text(value).lower()
    found = [color for color in allowed_colors if color.lower() in haystack]
    return tuple(found)


def detect_allowed_markers(value: str, allowed_markers: tuple[str, ...]) -> tuple[str, ...]:
    haystack = normalize_text(value).lower()
    found = [marker for marker in allowed_markers if marker.lower() in haystack]
    return tuple(found)


def build_kaspi_filter_signature(rules: KaspiFilterRules) -> str:
    payload = {
        "query": rules.search_query,
        "minWeightGrams": rules.min_weight_grams,
        "requiredProof": rules.required_proof,
        "allowedGoldColors": list(rules.allowed_gold_colors),
        "requiredProductTerms": list(rules.required_product_terms),
        "allowedInsertMarkers": list(rules.allowed_insert_markers),
        "useMarketplaceFilters": rules.use_marketplace_filters,
        "usePublicSearchDiscovery": rules.use_public_search_discovery,
        "publicPriceFacets": list(rules.public_price_facets),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def extract_product_schema(page_source: str) -> dict[str, Any] | None:
    for match in LD_JSON_PATTERN.finditer(page_source or ""):
        raw_payload = match.group(1).strip()
        if not raw_payload:
            continue
        try:
            parsed = json.loads(raw_payload)
        except json.JSONDecodeError:
            continue
        items = parsed if isinstance(parsed, list) else [parsed]
        for item in items:
            if not isinstance(item, dict):
                continue
            if str(item.get("@type", "")).strip().lower() != "product":
                continue
            if item.get("sku") or item.get("productID") or item.get("id"):
                return item
    return None


def build_candidate_evaluation(
    page_text: str,
    page_source: str,
    source_url: str,
    rules: KaspiFilterRules,
) -> KaspiCandidateEvaluation:
    schema = extract_product_schema(page_source) or {}
    title = normalize_text(str(schema.get("name") or ""))
    brand = normalize_text(str(schema.get("brand") or ""))
    category = normalize_text(str(schema.get("category") or ""))
    description = normalize_text(str(schema.get("description") or ""))
    master_sku = (
        extract_product_code(page_text)
        or normalize_text(str(schema.get("sku") or schema.get("productID") or schema.get("id") or ""))
        or None
    )

    combined = normalize_text(" ".join(part for part in (title, category, description, page_text) if part))
    combined_lower = combined.lower()
    detected_gold_colors = detect_gold_colors(combined, rules.allowed_gold_colors)
    detected_insert_markers = detect_allowed_markers(combined, rules.allowed_insert_markers)
    weight_grams = parse_weight_grams(" ".join(part for part in (title, description, page_text) if part))
    price = calculate_price(weight_grams, rules.price_per_gram)

    reasons: list[str] = []
    if not master_sku:
        reasons.append("missing_product_code")
    if (
        not rules.use_marketplace_filters
        and rules.required_product_terms
        and not any(term.lower() in combined_lower for term in rules.required_product_terms)
    ):
        reasons.append("not_target_product")
    if (
        not rules.use_marketplace_filters
        and rules.required_proof
        and not PROOF_PATTERN.search(combined)
    ):
        reasons.append("proof_not_585")
    if weight_grams is None:
        reasons.append("missing_weight")
    elif weight_grams < rules.min_weight_grams:
        reasons.append("weight_below_min")
    if (
        not rules.use_marketplace_filters
        and rules.allowed_gold_colors
        and not detected_gold_colors
    ):
        reasons.append("gold_color_not_allowed")
    if rules.allowed_insert_markers and not detected_insert_markers:
        reasons.append("insert_not_allowed")

    return KaspiCandidateEvaluation(
        eligible=not reasons,
        master_sku=master_sku,
        title=title,
        brand=brand,
        category=category,
        description=description,
        weight_grams=weight_grams,
        price=price,
        detected_gold_colors=detected_gold_colors,
        reasons=tuple(reasons),
        source_url=source_url,
    )


def is_personal_brand_restriction(validation_payload: dict[str, Any]) -> bool:
    return extract_brand_restriction(validation_payload) == "PERSONAL_BRAND"


def extract_brand_restriction(validation_payload: dict[str, Any]) -> str | None:
    for item in validation_payload.get("errorOffers") or []:
        if not isinstance(item, dict):
            continue
        error_type = str(item.get("errorType") or "").strip().upper()
        if error_type in {"PERSONAL_BRAND", "BRAND_RESTRICTED", "BRAND_CLOSED"}:
            return error_type
    return None


def extract_personal_brand_name(validation_payload: dict[str, Any]) -> str | None:
    for item in validation_payload.get("errorOffers") or []:
        if not isinstance(item, dict):
            continue
        error_type = str(item.get("errorType") or "").strip().upper()
        if error_type not in {"PERSONAL_BRAND", "BRAND_RESTRICTED", "BRAND_CLOSED"}:
            continue
        params = item.get("errorParams") or {}
        if isinstance(params, dict):
            brand_name = normalize_text(str(params.get("BRAND_NAME") or ""))
            if brand_name:
                return brand_name
    return None


def pick_active_pickup_point(
    points_payload: list[dict[str, Any]],
    preferred_city_id: str | None = None,
) -> tuple[str, str] | None:
    preferred_city = normalize_text(preferred_city_id or "")
    active_candidates: list[tuple[str, str]] = []

    for city in points_payload:
        if not isinstance(city, dict):
            continue
        city_id = normalize_text(str(city.get("id") or ""))
        pickup_points = city.get("pickupPoints") or []
        if not isinstance(pickup_points, list):
            continue
        for pickup_point in pickup_points:
            if not isinstance(pickup_point, dict):
                continue
            if pickup_point.get("active") is not True:
                continue
            pickup_name = normalize_text(str(pickup_point.get("name") or ""))
            if not city_id or not pickup_name:
                continue
            active_candidates.append((city_id, pickup_name))
            if preferred_city and city_id == preferred_city:
                return city_id, pickup_name

    return active_candidates[0] if active_candidates else None
