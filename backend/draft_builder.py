from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from backend.barcode_cache import reserve_barcodes
from backend.wb_source import apply_characteristics_override, resolve_source_bundle


TITLE_LIMIT = 60
DEFAULT_DESCRIPTION_LIMIT = 2000
REWRITE_BRAND = "без бренда"
REWRITE_SELLER = "MiraCYL"
MARKETPLACE_TERMS = ("wildberries", "wb", "вайлдберриз")

PACK_DIMENSION_NAMES = {
    "length": (
        "длина упаковки",
        "длина товара в упаковке",
        "длина коробки",
    ),
    "width": (
        "ширина упаковки",
        "ширина товара в упаковке",
        "ширина коробки",
    ),
    "height": (
        "высота упаковки",
        "высота товара в упаковке",
        "высота коробки",
    ),
    "weightBrutto": (
        "вес товара с упаковкой (г)",
        "вес товара с упаковкой (кг)",
        "вес с упаковкой (г)",
        "вес с упаковкой (кг)",
        "вес товара с упаковкой",
        "вес с упаковкой",
        "вес брутто",
    ),
}

PRIORITY_DESCRIPTION_FIELDS = (
    "материал изделия",
    "назначение",
    "назначение амуниции для животных",
    "вид товара для животных",
    "вид поводка",
    "размер животного",
    "весовая группа животного",
    "особенности товара для животных",
    "страна производства",
    "комплектация",
    "цвет",
)
DIMENSION_SOURCE_ALIASES = {
    alias
    for aliases in PACK_DIMENSION_NAMES.values()
    for alias in aliases
}


@dataclass(frozen=True)
class DraftOverrides:
    price: int | None = None
    length: Decimal | None = None
    width: Decimal | None = None
    height: Decimal | None = None
    weight_brutto: Decimal | None = None


def build_draft(
    raw_value: str,
    overrides_payload: dict[str, Any] | None = None,
    characteristics_text: str = "",
) -> dict[str, Any]:
    bundle = resolve_source_bundle(raw_value)
    return build_draft_from_bundle(bundle, overrides_payload, characteristics_text)


def build_draft_from_bundle(
    bundle: dict[str, Any],
    overrides_payload: dict[str, Any] | None = None,
    characteristics_text: str = "",
) -> dict[str, Any]:
    bundle = apply_characteristics_override(bundle, characteristics_text)
    overrides = parse_overrides(overrides_payload or {})
    source = bundle["source"]
    template = bundle["template"]
    effective_price = overrides.price if overrides.price is not None else source.get("price")

    sanitized_title = sanitize_title(
        source.get("title", ""),
        source.get("brand", ""),
        source.get("supplier", ""),
        source.get("subjectName", ""),
    )
    generated_description = generate_local_description(source, sanitized_title)
    generated_description, description_trimmed, description_limit = fit_description_to_wb_limit(
        generated_description,
        source.get("subjectId"),
    )
    mapped_characteristics = build_characteristic_mappings(
        source.get("characteristics", []),
        template.get("items", []),
    )
    characteristics_summary = build_characteristics_summary(
        source.get("characteristics", []),
        mapped_characteristics,
    )
    sizes_draft = build_sizes_draft(source, effective_price)
    dimensions = infer_dimensions(source.get("characteristics", []), overrides)
    readiness = build_readiness(template, mapped_characteristics, sizes_draft, dimensions)
    if description_trimmed:
        readiness["warnings"] = deduplicate(
            [
                *list(readiness.get("warnings") or []),
                build_description_limit_warning(
                    description_limit,
                    str(source.get("subjectName", "")).strip(),
                ),
            ]
        )
    upload_payload = build_upload_payload(
        source["subjectId"],
        sanitized_title,
        generated_description,
        mapped_characteristics,
        sizes_draft,
        dimensions,
        readiness["ready"],
        source["nmId"],
    )

    bundle["draft"] = {
        "vendorCode": build_vendor_code(source["nmId"]),
        "sellerName": REWRITE_SELLER,
        "brand": REWRITE_BRAND,
        "title": sanitized_title,
        "description": generated_description,
        "descriptionLimit": description_limit,
        "descriptionTrimmed": description_trimmed,
        "price": effective_price,
        "priceSource": (
            "manual"
            if overrides.price is not None
            else "source-card"
            if source.get("price") is not None
            else "missing"
        ),
        "dimensions": dimensions,
        "sizes": sizes_draft,
        "characteristics": mapped_characteristics,
        "characteristicsSummary": characteristics_summary,
    }
    bundle["uploadReadiness"] = readiness
    bundle["uploadPayloadCandidate"] = upload_payload
    bundle["characteristicsSummary"] = characteristics_summary
    bundle["stages"] = [
        *bundle["stages"][:5],
        {
            "code": "draft_generation",
            "title": "Черновик новой карточки собран",
            "status": "done" if readiness["ready"] else "next",
            "note": (
                "Черновик собран и готов к следующему шагу."
                if readiness["ready"]
                else "Черновик собран, но перед загрузкой нужно закрыть blockers."
            ),
        },
        {
            "code": "wb_upload",
            "title": "Загрузка в WB",
            "status": "next" if readiness["ready"] else "blocked",
            "note": (
                "Payload можно отправлять в seller API."
                if readiness["ready"]
                else "До загрузки нужно заполнить обязательные недостающие поля."
            ),
        },
    ]
    return bundle


def parse_overrides(payload: dict[str, Any]) -> DraftOverrides:
    return DraftOverrides(
        price=parse_int(payload.get("price")),
        length=parse_decimal(payload.get("length")),
        width=parse_decimal(payload.get("width")),
        height=parse_decimal(payload.get("height")),
        weight_brutto=parse_decimal(payload.get("weightBrutto")),
    )


def parse_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def parse_decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        return None


def sanitize_title(title: str, brand: str, supplier: str, subject_name: str) -> str:
    working = title.strip()
    for phrase in filter(None, (brand, supplier)):
        working = remove_phrase(working, phrase)
    for term in MARKETPLACE_TERMS:
        working = remove_phrase(working, term)

    working = normalize_spaces(working).strip(" -,:;")
    if not working:
        working = subject_name.strip() or "Товар"

    if len(working) > TITLE_LIMIT:
        truncated = working[:TITLE_LIMIT].rstrip()
        if " " in truncated:
            truncated = truncated.rsplit(" ", 1)[0].rstrip()
        working = truncated or working[:TITLE_LIMIT]
    return working


def remove_phrase(text: str, phrase: str) -> str:
    escaped = re.escape(phrase.strip())
    if not escaped:
        return text
    cleaned = re.sub(escaped, " ", text, flags=re.IGNORECASE)
    return normalize_spaces(cleaned)


def normalize_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def get_description_limit(subject_id: Any | None = None) -> int:
    return DEFAULT_DESCRIPTION_LIMIT


def fit_description_to_wb_limit(
    description: str,
    subject_id: Any | None = None,
) -> tuple[str, bool, int]:
    cleaned = normalize_spaces(description)
    limit = get_description_limit(subject_id)
    if len(cleaned) <= limit:
        return cleaned, False, limit

    truncated = cleaned[:limit].rstrip()
    sentence_boundary = max(
        truncated.rfind(". "),
        truncated.rfind("! "),
        truncated.rfind("? "),
        truncated.rfind("; "),
        truncated.rfind(": "),
    )
    if sentence_boundary >= int(limit * 0.6):
        truncated = truncated[: sentence_boundary + 1].rstrip()
    else:
        word_boundary = truncated.rfind(" ")
        if word_boundary >= int(limit * 0.6):
            truncated = truncated[:word_boundary].rstrip(" ,;:")

    if len(truncated) > limit:
        truncated = truncated[:limit].rstrip()
    return truncated, True, limit


def build_description_limit_warning(limit: int, subject_name: str = "") -> str:
    if subject_name.strip():
        return f"Описание сокращено до {limit} символов по лимиту WB для предмета «{subject_name.strip()}»."
    return f"Описание сокращено до {limit} символов по лимиту WB."


def generate_local_description(source: dict[str, Any], title: str) -> str:
    char_map = {
        item["name"].strip().lower(): item["value"].strip()
        for item in source.get("characteristics", [])
        if item.get("name") and item.get("value")
    }
    sentences: list[str] = []
    intro = title.rstrip(".")
    if intro:
        sentences.append(f"{intro}.")

    for field in PRIORITY_DESCRIPTION_FIELDS:
        value = char_map.get(field)
        if not value:
            continue
        label = prettify_field_name(field)
        sentences.append(f"{label}: {value}.")
        if len(sentences) >= 5:
            break

    if not sentences:
        subject = source.get("subjectName") or "товар"
        sentences.append(f"{subject} с нейтральным описанием на основе доступных характеристик.")

    return " ".join(sentences)


def prettify_field_name(field: str) -> str:
    mapping = {
        "материал изделия": "Материал",
        "назначение": "Назначение",
        "назначение амуниции для животных": "Назначение",
        "вид товара для животных": "Вид",
        "вид поводка": "Вид",
        "размер животного": "Размер животного",
        "весовая группа животного": "Весовая группа",
        "особенности товара для животных": "Особенности",
        "страна производства": "Страна производства",
        "комплектация": "Комплектация",
        "цвет": "Цвет",
    }
    return mapping.get(field, field.capitalize())


def build_characteristic_mappings(
    source_characteristics: list[dict[str, Any]],
    template_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    template_by_name = {str(item.get("name", "")).strip(): item for item in template_items}
    mappings: list[dict[str, Any]] = []
    for source_item in source_characteristics:
        name = source_item["name"]
        template = template_by_name.get(name)
        mapped = {
            "name": name,
            "group": source_item.get("group"),
            "sourceValue": source_item.get("value"),
            "status": "mapped" if template else "unmatched",
            "templateId": template.get("id") if template else None,
            "required": bool(template.get("required")) if template else False,
            "charcType": template.get("charcType") if template else None,
            "uploadValue": None,
        }
        if template:
            mapped["uploadValue"] = build_upload_value(source_item["value"], template)
            if mapped["uploadValue"] is None:
                mapped["status"] = "needs_review"
        mappings.append(mapped)
    return mappings


def build_upload_value(raw_value: str, template_item: dict[str, Any]) -> Any:
    charc_type = template_item.get("charcType")
    max_count = template_item.get("maxCount") or 1
    if charc_type == 1:
        values = split_multi_value(raw_value, max_count)
        return values
    if charc_type == 4:
        numeric = extract_first_decimal(raw_value)
        if numeric is None:
            return None
        return decimal_to_number(numeric)
    numeric = maybe_parse_number(raw_value)
    if numeric is not None:
        return numeric
    values = split_multi_value(raw_value, max_count)
    return values if len(values) > 1 else raw_value.strip()


def split_multi_value(raw_value: str, max_count: int) -> list[str]:
    parts = [part.strip() for part in raw_value.split(";") if part.strip()]
    if not parts:
        return [raw_value.strip()]
    return parts[:max_count]


def maybe_parse_number(raw_value: str) -> int | float | None:
    cleaned = raw_value.strip().replace(",", ".")
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", cleaned):
        return None
    if "." in cleaned:
        return float(cleaned)
    return int(cleaned)


def build_sizes_draft(source: dict[str, Any], price: int | None) -> list[dict[str, Any]]:
    public_sizes = source.get("sizesSummary", [])
    if not public_sizes:
        return [{"status": "blocked", "reason": "В source-карточке нет блока sizes.", "skus": []}]

    is_sizeless = is_size_less(public_sizes)
    generated_skus = reserve_barcodes(build_barcode_cache_key(source, public_sizes), len(public_sizes))
    sizes_draft = []
    for index, size in enumerate(public_sizes):
        tech_size = str(size.get("techSize", "")).strip()
        wb_size = str(size.get("wbSize", "")).strip()
        entry = {
            "techSize": "" if is_sizeless or tech_size == "0" else tech_size,
            "wbSize": "" if is_sizeless else wb_size,
            "price": price,
            "skus": [generated_skus[index]] if index < len(generated_skus) else [],
            "status": "ready" if index < len(generated_skus) else "needs_sku",
        }
        if price is None:
            entry["status"] = "needs_price" if entry["skus"] else "needs_price_and_sku"
        sizes_draft.append(entry)
    return sizes_draft


def is_size_less(public_sizes: list[dict[str, Any]]) -> bool:
    for size in public_sizes:
        tech_size = str(size.get("techSize", "")).strip()
        wb_size = str(size.get("wbSize", "")).strip()
        if tech_size not in {"", "0"} or wb_size not in {"", "0"}:
            return False
    return True


def infer_dimensions(
    source_characteristics: list[dict[str, Any]],
    overrides: DraftOverrides,
) -> dict[str, Any]:
    values = {
        "length": overrides.length,
        "width": overrides.width,
        "height": overrides.height,
        "weightBrutto": overrides.weight_brutto,
    }
    sources = {
        key: "manual" if value is not None else None
        for key, value in values.items()
    }

    lowered = {
        item["name"].strip().lower(): item["value"].strip()
        for item in source_characteristics
        if item.get("name") and item.get("value")
    }
    for key, aliases in PACK_DIMENSION_NAMES.items():
        if values[key] is not None:
            continue
        for alias in aliases:
            raw = lowered.get(alias)
            if not raw:
                continue
            numeric = extract_first_decimal(raw)
            if numeric is None:
                continue
            if key == "weightBrutto" and is_weight_value_in_grams(raw):
                numeric = numeric / Decimal("1000")
            values[key] = numeric
            sources[key] = alias
            break

    return {
        "length": decimal_to_number(values["length"]),
        "width": decimal_to_number(values["width"]),
        "height": decimal_to_number(values["height"]),
        "weightBrutto": decimal_to_number(values["weightBrutto"]),
        "sources": sources,
    }


def is_weight_value_in_grams(raw: str) -> bool:
    lowered = raw.lower()
    if "кг" in lowered or re.search(r"\bkg\b", lowered):
        return False
    return bool(re.search(r"\bг\b|\bгр\b|грам", lowered))


def extract_first_decimal(raw: str) -> Decimal | None:
    match = re.search(r"-?\d+(?:[.,]\d+)?", raw)
    if not match:
        return None
    try:
        return Decimal(match.group(0).replace(",", "."))
    except InvalidOperation:
        return None


def decimal_to_number(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def build_readiness(
    template: dict[str, Any],
    mapped_characteristics: list[dict[str, Any]],
    sizes_draft: list[dict[str, Any]],
    dimensions: dict[str, Any],
) -> dict[str, Any]:
    blockers: list[str] = []
    warnings: list[str] = []

    matched_required_ids = {
        item["templateId"]
        for item in mapped_characteristics
        if item["status"] == "mapped" and item["required"]
    }
    for template_item in template.get("items", []):
        if template_item.get("required") and template_item.get("id") not in matched_required_ids:
            blockers.append(f"Не заполнена обязательная характеристика: {template_item['name']}.")

    for field in ("length", "width", "height", "weightBrutto"):
        if dimensions.get(field) in (None, "", 0):
            blockers.append(f"Не хватает значения dimensions.{field}.")

    for size in sizes_draft:
        if not size.get("skus"):
            warnings.append(
                "Баркоды/sku не заданы. По документации WB они могут быть сгенерированы автоматически при создании карточки."
            )
            break

    for size in sizes_draft:
        if size.get("price") is None:
            blockers.append("Не задана цена для размеров.")
            break

    unmatched = [
        item["name"]
        for item in mapped_characteristics
        if item["status"] not in {"mapped", "needs_review"}
        and item["name"].strip().lower() not in DIMENSION_SOURCE_ALIASES
    ]
    if unmatched:
        warnings.append(
            "Не все характеристики источника сматчились с seller template: "
            + ", ".join(unmatched[:8])
        )

    needs_review = [
        item["name"]
        for item in mapped_characteristics
        if item["status"] == "needs_review"
    ]
    if needs_review:
        warnings.append(
            "Часть характеристик не удалось безопасно нормализовать для WB: "
            + ", ".join(needs_review[:8])
        )

    return {
        "ready": not blockers,
        "blockers": deduplicate(blockers),
        "warnings": deduplicate(warnings),
    }


def deduplicate(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def build_barcode_cache_key(source: dict[str, Any], public_sizes: list[dict[str, Any]]) -> str:
    size_signature = "|".join(
        f"{str(item.get('techSize', '')).strip()}::{str(item.get('wbSize', '')).strip()}"
        for item in public_sizes
    )
    return f"{source['nmId']}::{source['subjectId']}::{size_signature}"


def build_upload_payload(
    subject_id: int,
    title: str,
    description: str,
    mapped_characteristics: list[dict[str, Any]],
    sizes_draft: list[dict[str, Any]],
    dimensions: dict[str, Any],
    ready: bool,
    nm_id: int,
) -> list[dict[str, Any]] | None:
    if not ready:
        return None

    payload_characteristics = build_payload_characteristics(mapped_characteristics)
    payload_sizes = []
    for size in sizes_draft:
        size_payload = {"price": size["price"]}
        if size.get("skus"):
            size_payload["skus"] = size["skus"]
        if size.get("techSize"):
            size_payload["techSize"] = size["techSize"]
        if size.get("wbSize"):
            size_payload["wbSize"] = size["wbSize"]
        payload_sizes.append(size_payload)

    return [
        {
            "subjectID": subject_id,
            "variants": [
                {
                    "vendorCode": build_vendor_code(nm_id),
                    "brand": REWRITE_BRAND,
                    "title": title,
                    "description": description,
                    "dimensions": {
                        "length": dimensions["length"],
                        "width": dimensions["width"],
                        "height": dimensions["height"],
                        "weightBrutto": dimensions["weightBrutto"],
                    },
                    "characteristics": payload_characteristics,
                    "sizes": payload_sizes,
                }
            ],
        }
    ]


def build_payload_characteristics(
    mapped_characteristics: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "id": item["templateId"],
            "value": item["uploadValue"],
        }
        for item in mapped_characteristics
        if item["status"] == "mapped" and item["templateId"] is not None and item["uploadValue"] is not None
    ]


def build_characteristics_summary(
    source_characteristics: list[dict[str, Any]],
    mapped_characteristics: list[dict[str, Any]],
) -> dict[str, int]:
    return {
        "sourceCount": len(source_characteristics),
        "mappedCount": len(build_payload_characteristics(mapped_characteristics)),
    }


def build_update_payload(
    existing_card: dict[str, Any],
    draft_bundle: dict[str, Any],
) -> list[dict[str, Any]]:
    draft = draft_bundle.get("draft") or {}
    dimensions = draft.get("dimensions") or {}
    mapped_characteristics = draft.get("characteristics") or []
    existing_sizes = list(existing_card.get("sizes") or [])
    draft_sizes = list(draft.get("sizes") or [])

    payload_sizes: list[dict[str, Any]] = []
    for index, size in enumerate(existing_sizes):
        size_payload = {"chrtID": size.get("chrtID")}
        tech_size = str(size.get("techSize", "")).strip()
        wb_size = str(size.get("wbSize", "")).strip()
        skus = list(size.get("skus") or [])
        if tech_size:
            size_payload["techSize"] = tech_size
        elif index < len(draft_sizes) and draft_sizes[index].get("techSize"):
            size_payload["techSize"] = draft_sizes[index]["techSize"]
        if wb_size:
            size_payload["wbSize"] = wb_size
        elif index < len(draft_sizes) and draft_sizes[index].get("wbSize"):
            size_payload["wbSize"] = draft_sizes[index]["wbSize"]
        if skus:
            size_payload["skus"] = skus
        payload_sizes.append(size_payload)

    return [
        {
            "nmID": existing_card.get("nmID"),
            "vendorCode": draft.get("vendorCode"),
            "kizMarked": bool(existing_card.get("kizMarked")),
            "brand": draft.get("brand"),
            "title": draft.get("title"),
            "description": draft.get("description"),
            "dimensions": {
                "length": dimensions.get("length"),
                "width": dimensions.get("width"),
                "height": dimensions.get("height"),
                "weightBrutto": dimensions.get("weightBrutto"),
            },
            "characteristics": build_payload_characteristics(mapped_characteristics),
            "sizes": payload_sizes,
        }
    ]


def build_vendor_code(nm_id: int) -> str:
    return f"IZB-WB-{nm_id}"
