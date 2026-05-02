from __future__ import annotations

import copy
import base64
from datetime import datetime, timezone
import json
import re
import time
from typing import Any

from backend.ai_clients import (
    AIRequestError,
    generate_image_variant,
    generate_product_copy,
    generate_product_copy_with_provider,
)
from backend.ai_prompts import IMAGE_PROMPT_VERSION
from backend.config import ConfigError, load_config
from backend.draft_builder import (
    build_description_limit_warning,
    build_draft,
    build_draft_from_bundle,
    build_update_payload,
    fit_description_to_wb_limit,
    generate_local_description,
    remove_phrase,
    sanitize_title,
)
from backend.wb_api import (
    WBRequestError,
    fetch_wb_status,
    find_product_card_by_vendor_code,
    find_product_errors_by_vendor_code,
    update_product_cards,
    upload_card_media_file,
    upload_product_cards,
)
from backend.wb_source import (
    apply_characteristics_override,
    fetch_source_photo_asset,
    fetch_source_photo_asset_from_source,
    resolve_source_bundle,
)
from backend.workflow_logger import (
    WORKFLOW_LOG_PATH,
    append_workflow_history,
    append_workflow_log,
    find_recent_published_nm_id,
)

MIN_WB_MEDIA_COUNT = 4
AI_CACHE_TTL_SECONDS = 900
CARD_CREATION_LOOKUP_ATTEMPTS = 30
CARD_CREATION_LOOKUP_DELAY_SECONDS = 3.0
TEXT_RESULT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
IMAGE_BATCH_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
IMAGE_SINGLE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
TECHNICAL_TEXT_WHITELIST = {
    "abs",
    "bluetooth",
    "type-c",
    "typec",
    "lightning",
    "tws",
    "ipx4",
}
RISKY_CYRILLIC_TERMS = {
    "айфон",
    "айфона",
    "айфоне",
    "аирподс",
    "аирпод",
    "эрпоц",
    "эрподс",
    "аподс",
    "апод",
}
LOCAL_COMPATIBILITY_REPLACEMENTS = (
    (r"\biphone\b", "смартфон"),
    (r"\bайфон(?:[а-яё]*)\b", "смартфон"),
    (r"\bapple\b", ""),
)
LOCAL_PRODUCT_ALIAS_PATTERNS = (
    r"\bairpods?(?:\s*pro)?\b",
    r"\bapods?(?:\s*\d+)?(?:\s*lux)?\b",
    r"\bаирподс(?:[а-яё]*)\b",
    r"\bаирпод(?:[а-яё]*)\b",
    r"\bэрпоц(?:[а-яё]*)\b",
    r"\bэрподс(?:[а-яё]*)\b",
    r"\bаподс(?:[а-яё]*)\b",
    r"\bапод(?:[а-яё]*)\b",
)


def classify_ai_error(message: str) -> str:
    lowered = message.lower()
    if any(
        marker in lowered
        for marker in (
            "quota exceeded",
            "resource_exhausted",
            "insufficient_quota",
            "too many requests",
            "rate limit",
        )
    ):
        return "quota_exceeded"
    return "request_failed"


def _read_ttl_cache(
    cache: dict[str, tuple[float, dict[str, Any]]],
    key: str,
) -> dict[str, Any] | None:
    cached = cache.get(key)
    if not cached:
        return None
    cached_at, payload = cached
    if time.time() - cached_at > AI_CACHE_TTL_SECONDS:
        cache.pop(key, None)
        return None
    cached_copy = copy.deepcopy(payload)
    cached_copy["cacheHit"] = True
    return cached_copy


def _write_ttl_cache(
    cache: dict[str, tuple[float, dict[str, Any]]],
    key: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    cached_copy = copy.deepcopy(payload)
    cached_copy["cacheHit"] = False
    cache[key] = (time.time(), cached_copy)
    return copy.deepcopy(cached_copy)


def _build_text_cache_key(
    source_bundle: dict[str, Any],
    source_title: str,
    characteristics_text: str,
    source_description: str,
) -> str:
    config = load_config()
    source = source_bundle["source"]
    return json.dumps(
        {
            "type": "text",
            "provider": config.text_provider,
            "openaiModel": config.openai_text_model,
            "geminiModel": config.gemini_text_model,
            "nmId": source_bundle["nmId"],
            "sourceTitle": source_title,
            "sourceDescription": source_description,
            "characteristicsText": characteristics_text,
            "sourcePhotoCount": source.get("photoCount"),
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _build_image_cache_key(
    source: dict[str, Any],
    design_brief: str,
    minimum_count: int,
) -> str:
    config = load_config()
    return json.dumps(
        {
            "type": "image-batch",
            "model": config.gemini_image_model,
            "promptVersion": IMAGE_PROMPT_VERSION,
            "nmId": source.get("nmId"),
            "designBrief": design_brief.strip(),
            "minimumCount": minimum_count,
            "selectedSourcePhotoUrls": select_publish_media_urls(source, minimum_count=minimum_count),
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _build_single_image_cache_key(
    source_photo: dict[str, Any],
    design_brief: str,
) -> str:
    config = load_config()
    source = source_photo.get("source") or {}
    return json.dumps(
        {
            "type": "image-single",
            "model": config.gemini_image_model,
            "promptVersion": IMAGE_PROMPT_VERSION,
            "nmId": source.get("nmId"),
            "photoIndex": source_photo.get("sourcePhotoIndex"),
            "sourcePhotoUrl": source_photo.get("sourcePhotoUrl"),
            "designBrief": design_brief.strip(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _normalize_spaces(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def build_text_facts_block(
    source_bundle: dict[str, Any],
    characteristics_text: str,
) -> str:
    source = source_bundle["source"]
    blocks = [characteristics_text.strip() or source_bundle["characteristicsText"]]
    contents = [str(item).strip() for item in source.get("contents", []) if str(item).strip()]
    if contents:
        blocks.append("[source-card] Комплектация: " + "; ".join(contents))
    return "\n".join(block for block in blocks if block.strip())


def extract_forbidden_text_terms(
    source_bundle: dict[str, Any],
    facts_text: str,
) -> list[str]:
    source = source_bundle["source"]
    candidates: set[str] = set()
    texts = [
        str(source.get("title", "")).strip(),
        str(source.get("brand", "")).strip(),
        str(source.get("supplier", "")).strip(),
        str(source.get("description", "")).strip(),
        facts_text.strip(),
    ]

    for text in texts:
        if not text:
            continue
        normalized = _normalize_spaces(text).lower()
        if len(normalized) >= 4:
            candidates.add(normalized)

        for token in re.findall(r"[a-z][a-z0-9+.-]{2,}", normalized, flags=re.IGNORECASE):
            lowered = token.lower().strip(".- ")
            if lowered in TECHNICAL_TEXT_WHITELIST:
                continue
            candidates.add(lowered)

        for token in re.findall(r"[а-яё][а-яё-]{3,}", normalized, flags=re.IGNORECASE):
            lowered = token.lower().strip(".- ")
            if lowered in RISKY_CYRILLIC_TERMS:
                candidates.add(lowered)

    return sorted(term for term in candidates if len(term) >= 4)


def sentence_contains_forbidden_term(
    sentence: str,
    forbidden_terms: list[str],
) -> bool:
    lowered = sentence.lower()
    return any(term in lowered for term in forbidden_terms)


def strip_forbidden_sentences(
    text: str,
    forbidden_terms: list[str],
) -> tuple[str, list[str]]:
    if not text.strip():
        return "", []

    chunks = [chunk.strip() for chunk in re.split(r"(?<=[.!?])\s+", text.strip()) if chunk.strip()]
    if not chunks:
        return text.strip(), []

    kept: list[str] = []
    removed: list[str] = []
    for chunk in chunks:
        if sentence_contains_forbidden_term(chunk, forbidden_terms):
            removed.append(chunk)
            continue
        kept.append(chunk)

    if not kept:
        return text.strip(), removed
    return " ".join(kept).strip(), removed


def build_contents_sentence(source_bundle: dict[str, Any]) -> str:
    source = source_bundle["source"]
    contents = [str(item).strip() for item in source.get("contents", []) if str(item).strip()]
    if not contents:
        return ""
    return "Комплектация: " + "; ".join(contents) + "."


def append_contents_sentence_if_missing(
    text: str,
    source_bundle: dict[str, Any],
) -> tuple[str, bool]:
    contents_sentence = build_contents_sentence(source_bundle)
    if not contents_sentence:
        return text, False

    lowered = text.lower()
    if "комплектац" in lowered or "в комплект" in lowered:
        return text, False

    base = text.strip()
    if base and not base.endswith((".", "!", "?")):
        base = f"{base}."
    if base:
        return f"{base} {contents_sentence}".strip(), True
    return contents_sentence, True


def build_neutral_subject_label(source_bundle: dict[str, Any]) -> str:
    source = source_bundle["source"]
    subject_name = str(source.get("subjectName", "")).strip()
    if subject_name:
        return subject_name.lower()

    sanitized_title = sanitize_title(
        str(source.get("title", "")).strip(),
        str(source.get("brand", "")).strip(),
        str(source.get("supplier", "")).strip(),
        str(source.get("subjectName", "")).strip(),
    )
    if sanitized_title:
        first_words = sanitized_title.split()[:3]
        if first_words:
            return " ".join(word.lower() for word in first_words)
    return "товар"


def replace_case_insensitive(text: str, pattern: str, replacement: str) -> str:
    return re.sub(pattern, replacement, text, flags=re.IGNORECASE)


def cleanup_sanitized_description(text: str) -> str:
    cleaned = text
    cleaned = replace_case_insensitive(cleaned, r"\bс\s+смартфон\b", "со смартфоном")
    cleaned = replace_case_insensitive(cleaned, r"\bс\s+смартфона\b", "со смартфоном")
    cleaned = replace_case_insensitive(cleaned, r"\bс\s+смартфоны\b", "со смартфонами")
    cleaned = replace_case_insensitive(cleaned, r"\bдля\s+смартфон\b", "для смартфонов")
    cleaned = replace_case_insensitive(cleaned, r"\bпользовател[яей]+\s+смартфон\b", "пользователей смартфонов")
    cleaned = replace_case_insensitive(cleaned, r"\bсовместим([а-яё]*)\s+с\s+смартфон\b", r"совместим\1 со смартфоном")
    cleaned = replace_case_insensitive(
        cleaned,
        r"\bсовместим([а-яё]*)\s+со?\s+смартфон\s+и\s+другими\s+устройствами\b",
        r"совместим\1 со смартфонами и другими устройствами",
    )
    cleaned = re.sub(r"\s+([,.!?;:])", r"\1", cleaned)
    cleaned = re.sub(r"([,.!?;:]){2,}", r"\1", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned.strip(" -,:;")


def sanitize_source_description_locally(
    source_bundle: dict[str, Any],
    description: str,
) -> str:
    source = source_bundle["source"]
    working = description.strip()
    if not working:
        return ""

    for phrase in filter(
        None,
        (
            str(source.get("brand", "")).strip(),
            str(source.get("supplier", "")).strip(),
        ),
    ):
        working = remove_phrase(working, phrase)

    neutral_subject = build_neutral_subject_label(source_bundle)
    for pattern in LOCAL_PRODUCT_ALIAS_PATTERNS:
        working = replace_case_insensitive(working, pattern, neutral_subject)
    for pattern, replacement in LOCAL_COMPATIBILITY_REPLACEMENTS:
        working = replace_case_insensitive(working, pattern, replacement)

    working = cleanup_sanitized_description(working)
    working, _contents_appended = append_contents_sentence_if_missing(working, source_bundle)
    return working


def postprocess_generated_copy(
    source_bundle: dict[str, Any],
    generated: dict[str, Any],
    forbidden_terms: list[str],
) -> dict[str, Any]:
    source = source_bundle["source"]
    updated = copy.deepcopy(generated)

    title = str(updated.get("title", "")).strip()
    for term in forbidden_terms:
        if len(term) < 4:
            continue
        title = re.sub(re.escape(term), " ", title, flags=re.IGNORECASE)
    updated["title"] = sanitize_title(
        title,
        str(source.get("brand", "")).strip(),
        str(source.get("supplier", "")).strip(),
        str(source.get("subjectName", "")).strip(),
    )

    description = str(updated.get("description", "")).strip()
    description, removed_sentences = strip_forbidden_sentences(description, forbidden_terms)
    description, contents_appended = append_contents_sentence_if_missing(description, source_bundle)
    description, description_trimmed, description_limit = fit_description_to_wb_limit(
        description,
        source.get("subjectId"),
    )
    updated["description"] = description

    notes = [str(item).strip() for item in list(updated.get("notes") or []) if str(item).strip()]
    if removed_sentences:
        notes.append("Из итогового текста удалены предложения с брендами, магазинами или совместимостью по брендам.")
    if contents_appended:
        notes.append("В описание добавлена комплектация из source-card, чтобы не терять факты.")
    if description_trimmed:
        notes.append(
            build_description_limit_warning(
                description_limit,
                str(source.get("subjectName", "")).strip(),
            )
        )
    updated["notes"] = notes
    return updated


def generated_copy_retry_reason(
    source_bundle: dict[str, Any],
    generated: dict[str, Any],
    forbidden_terms: list[str],
) -> str | None:
    source_description = str((source_bundle.get("source") or {}).get("description", "")).strip()
    generated_text = " ".join(
        [
            str(generated.get("title", "")).strip(),
            str(generated.get("description", "")).strip(),
        ]
    ).strip()
    if sentence_contains_forbidden_term(generated_text, forbidden_terms):
        return "forbidden_terms"

    if source_description:
        source_length = len(source_description)
        generated_length = len(str(generated.get("description", "")).strip())
        minimum_length = min(source_length, max(420, int(source_length * 0.72)))
        if source_length >= 500 and generated_length < minimum_length:
            return "too_short"
    return None


def apply_generated_text_to_draft_bundle(
    draft_bundle: dict[str, Any],
    generated_text_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(generated_text_payload, dict):
        return draft_bundle

    draft = draft_bundle.get("draft") or {}
    source = draft_bundle.get("source") or {}

    raw_title = str(generated_text_payload.get("title", "")).strip()
    raw_description = str(generated_text_payload.get("description", "")).strip()
    if not raw_title and not raw_description:
        return draft_bundle

    updated_bundle = copy.deepcopy(draft_bundle)
    updated_draft = updated_bundle.get("draft") or {}
    resolved_title = sanitize_title(
        raw_title or str(updated_draft.get("title", "")).strip(),
        str(source.get("brand", "")).strip(),
        str(source.get("supplier", "")).strip(),
        str(source.get("subjectName", "")).strip(),
    )
    resolved_description = raw_description or str(updated_draft.get("description", "")).strip()
    resolved_description, description_trimmed, description_limit = fit_description_to_wb_limit(
        resolved_description,
        source.get("subjectId"),
    )

    updated_draft["title"] = resolved_title
    updated_draft["description"] = resolved_description
    updated_draft["descriptionLimit"] = description_limit
    updated_draft["descriptionTrimmed"] = description_trimmed
    updated_bundle["draft"] = updated_draft

    payload_candidate = updated_bundle.get("uploadPayloadCandidate")
    if isinstance(payload_candidate, list) and payload_candidate:
        variants = payload_candidate[0].get("variants")
        if isinstance(variants, list) and variants:
            variants[0]["title"] = resolved_title
            variants[0]["description"] = resolved_description
    if description_trimmed:
        warning = build_description_limit_warning(
            description_limit,
            str(source.get("subjectName", "")).strip(),
        )
        readiness = updated_bundle.get("uploadReadiness")
        if isinstance(readiness, dict):
            warnings = [str(item).strip() for item in list(readiness.get("warnings") or []) if str(item).strip()]
            if warning not in warnings:
                warnings.append(warning)
            readiness["warnings"] = warnings
    return updated_bundle


def is_vendor_code_conflict(message: str) -> bool:
    lowered = message.lower()
    return "vendor code" in lowered and "used in other cards" in lowered


def build_local_text_fallback(
    source_bundle: dict[str, Any],
    upstream_error: str | None = None,
) -> dict[str, Any]:
    source = source_bundle["source"]
    title = sanitize_title(
        source.get("title", ""),
        source.get("brand", ""),
        source.get("supplier", ""),
        source.get("subjectName", ""),
    )
    source_description = str(source.get("description", "")).strip()
    description = sanitize_source_description_locally(source_bundle, source_description)
    notes: list[str]
    if description:
        notes = [
            "AI недоступен, поэтому сохранено описание из source-card с локальной очисткой бренда и магазина.",
            "Проверьте текст вручную: смысл сохранен, но это fallback без полноценного перефразирования.",
        ]
    else:
        description = generate_local_description(source, title)
        notes = [
            "Использован локальный fallback на основе характеристик source-card.",
            "Бренд и магазин источника исключены из результата.",
        ]
    description, description_trimmed, description_limit = fit_description_to_wb_limit(
        description,
        source.get("subjectId"),
    )
    if description_trimmed:
        notes.append(
            build_description_limit_warning(
                description_limit,
                str(source.get("subjectName", "")).strip(),
            )
        )
    if upstream_error:
        notes.append(f"Причина fallback: {upstream_error}")
    return {
        "status": "fallback",
        "model": "local-fallback",
        "title": title,
        "description": description,
        "notes": notes,
        "sourceUsed": {
            "nmId": source_bundle["nmId"],
            "title": source.get("title"),
        },
    }


def generate_text_from_source_bundle(
    source_bundle: dict[str, Any],
    source_title: str = "",
    characteristics_text: str = "",
    fallback_to_local: bool = True,
) -> dict[str, Any]:
    source = source_bundle["source"]
    resolved_title = source_title.strip() or str(source.get("title", "")).strip()
    resolved_characteristics = build_text_facts_block(source_bundle, characteristics_text)
    resolved_description = str(source.get("description", "")).strip()
    cache_key = _build_text_cache_key(
        source_bundle,
        resolved_title,
        resolved_characteristics,
        resolved_description,
    )
    cached = _read_ttl_cache(TEXT_RESULT_CACHE, cache_key)
    if cached:
        return cached

    config = load_config()
    forbidden_terms = extract_forbidden_text_terms(source_bundle, resolved_characteristics)
    try:
        generated = generate_product_copy(
            resolved_title,
            resolved_characteristics,
            resolved_description,
        )
    except (ConfigError, AIRequestError) as exc:
        provider_errors = [f"{config.text_provider}: {exc}"]
        if config.text_provider == "gemini" and config.openai_api_key:
            try:
                generated = generate_product_copy_with_provider(
                    "openai",
                    resolved_title,
                    resolved_characteristics,
                    resolved_description,
                )
                generated["notes"] = [
                    "Gemini не ответил, поэтому описание было сгенерировано через OpenAI.",
                    *list(generated.get("notes") or []),
                ]
                generated["fallbackProvider"] = "openai"
                generated["status"] = "generated"
                generated["sourceUsed"] = {
                    "nmId": source_bundle["nmId"],
                    "title": source_bundle["source"].get("title"),
                }
                generated = postprocess_generated_copy(source_bundle, generated, forbidden_terms)
                return _write_ttl_cache(TEXT_RESULT_CACHE, cache_key, generated)
            except (ConfigError, AIRequestError) as fallback_exc:
                provider_errors.append(f"openai: {fallback_exc}")
                pass
        if fallback_to_local:
            return _write_ttl_cache(
                TEXT_RESULT_CACHE,
                cache_key,
                build_local_text_fallback(source_bundle, " | ".join(provider_errors)),
            )
        raise

    generated = postprocess_generated_copy(source_bundle, generated, forbidden_terms)
    retry_reason = generated_copy_retry_reason(source_bundle, generated, forbidden_terms)
    if retry_reason and config.text_provider == "gemini" and config.openai_api_key:
        try:
            generated = generate_product_copy_with_provider(
                "openai",
                resolved_title,
                resolved_characteristics,
                resolved_description,
            )
            generated = postprocess_generated_copy(source_bundle, generated, forbidden_terms)
            generated["notes"] = [
                f"Gemini вернул описание с риском ({retry_reason}), поэтому текст был собран через OpenAI.",
                *list(generated.get("notes") or []),
            ]
            generated["fallbackProvider"] = "openai"
        except (ConfigError, AIRequestError):
            pass

    generated["status"] = "generated"
    generated["sourceUsed"] = {
        "nmId": source_bundle["nmId"],
        "title": source_bundle["source"].get("title"),
    }
    return _write_ttl_cache(TEXT_RESULT_CACHE, cache_key, generated)


def summarize_image_batch(items: list[dict[str, Any]]) -> dict[str, Any]:
    total_count = len(items)
    generated_count = sum(1 for item in items if item.get("status") == "generated")
    fallback_count = total_count - generated_count
    if total_count and generated_count == total_count:
        status = "generated"
    elif generated_count == 0:
        status = "fallback"
    else:
        status = "partial"

    primary_model = "-"
    for item in items:
        model_name = str(item.get("model", "")).strip()
        if model_name and model_name != "source-image-fallback":
            primary_model = model_name
            break
        if model_name and primary_model == "-":
            primary_model = model_name

    notes = [
        f"Обработано {total_count} source-фото.",
        f"Успешно сгенерировано: {generated_count}.",
    ]
    if fallback_count:
        notes.append(f"Fallback по source-фото: {fallback_count}.")

    return {
        "status": status,
        "model": primary_model,
        "notes": notes,
        "generatedCount": generated_count,
        "fallbackCount": fallback_count,
        "totalCount": total_count,
        "items": items,
    }


def build_image_fallback_response(
    image_base64: str,
    mime_type: str,
    source_photo: dict[str, Any] | None = None,
    upstream_error: str | None = None,
) -> dict[str, Any]:
    classification = classify_ai_error(upstream_error or "")
    notes = [
        "Показано исходное фото. Редизайн не остановил общий сценарий.",
    ]
    if classification == "quota_exceeded":
        notes.append("Gemini сейчас недоступен из-за лимитов или отсутствующей квоты.")
    elif upstream_error:
        notes.append("Gemini вернул ошибку, поэтому сохранен исходный товарный кадр.")
    if upstream_error:
        notes.append(f"Причина fallback: {upstream_error}")

    response = {
        "status": "fallback",
        "model": "source-image-fallback",
        "notes": notes,
        "fallbackReason": classification,
    }
    if source_photo:
        source = source_photo.get("source") or {}
        response["sourcePhoto"] = {
            "index": source_photo.get("sourcePhotoIndex"),
            "url": source_photo.get("sourcePhotoUrl"),
            "mode": "auto-from-link",
        }
        response["imageUrl"] = source_photo.get("sourcePhotoUrl")
        response["mimeType"] = source_photo.get("mimeType") or mime_type
        response["data"] = image_base64
        response["sourceNmId"] = source.get("nmId")
        response["photoIndex"] = source_photo.get("sourcePhotoIndex")
    else:
        response["mimeType"] = mime_type
        response["data"] = image_base64
    return response


def generate_image_with_fallback(
    raw_value: str,
    design_brief: str,
    photo_index: int = 1,
    image_base64: str = "",
    mime_type: str = "",
    source_photo: dict[str, Any] | None = None,
    fallback_to_source: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    if not image_base64 or not mime_type:
        source_photo = fetch_source_photo_asset(raw_value, photo_index)
        image_base64 = source_photo["data"]
        mime_type = source_photo["mimeType"]

    cache_key = None
    if source_photo and not force_refresh:
        cache_key = _build_single_image_cache_key(source_photo, design_brief)
        cached = _read_ttl_cache(IMAGE_SINGLE_CACHE, cache_key)
        if cached:
            return cached

    retried = False
    last_exc: ConfigError | AIRequestError | None = None
    generated: dict[str, Any] | None = None
    for attempt in range(1, 3):
        try:
            generated = generate_image_variant(
                image_base64,
                mime_type,
                design_brief,
                photo_index=photo_index,
            )
            break
        except (ConfigError, AIRequestError) as exc:
            last_exc = exc
            if attempt == 1 and classify_ai_error(str(exc)) != "quota_exceeded":
                retried = True
                time.sleep(0.6)
                continue
            if fallback_to_source:
                response = build_image_fallback_response(
                    image_base64,
                    mime_type,
                    source_photo=source_photo,
                    upstream_error=str(exc),
                )
                if cache_key:
                    return _write_ttl_cache(IMAGE_SINGLE_CACHE, cache_key, response)
                return response
            raise

    if generated is None:
        if fallback_to_source:
            response = build_image_fallback_response(
                image_base64,
                mime_type,
                source_photo=source_photo,
                upstream_error=str(last_exc or "image generation failed"),
            )
            if cache_key:
                return _write_ttl_cache(IMAGE_SINGLE_CACHE, cache_key, response)
            return response
        raise last_exc if last_exc else AIRequestError("Image generation failed without explicit exception.")

    generated["status"] = "generated"
    generated["notes"] = [
        "Gemini получил правило сохранить товар без изменений и пересобрать дизайн карточки с нуля.",
    ]
    if retried:
        generated["notes"].append("Первый ответ Gemini сорвался, поэтому изображение было собрано со второй попытки.")
    if source_photo:
        source = source_photo.get("source") or {}
        generated["sourcePhoto"] = {
            "index": source_photo.get("sourcePhotoIndex"),
            "url": source_photo.get("sourcePhotoUrl"),
            "mode": "auto-from-link",
        }
        generated["sourceNmId"] = source.get("nmId")
        generated["photoIndex"] = source_photo.get("sourcePhotoIndex")
    elif image_base64 and mime_type:
        generated["sourcePhoto"] = {"index": photo_index, "mode": "uploaded-input"}
        generated["photoIndex"] = photo_index
    if cache_key:
        return _write_ttl_cache(IMAGE_SINGLE_CACHE, cache_key, generated)
    return generated


def generate_image_set_with_fallback(
    raw_value: str,
    design_brief: str,
    source: dict[str, Any],
    minimum_count: int = MIN_WB_MEDIA_COUNT,
    fallback_to_source: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    cache_key = _build_image_cache_key(source, design_brief, minimum_count)
    if not force_refresh:
        cached = _read_ttl_cache(IMAGE_BATCH_CACHE, cache_key)
        if cached:
            return cached

    selected_urls = select_publish_media_urls(source, minimum_count=minimum_count)
    items: list[dict[str, Any]] = []
    for index, _url in enumerate(selected_urls, start=1):
        source_photo = fetch_source_photo_asset_from_source(source, index)
        item = generate_image_with_fallback(
            raw_value,
            design_brief,
            photo_index=index,
            image_base64=source_photo["data"],
            mime_type=source_photo["mimeType"],
            source_photo=source_photo,
            fallback_to_source=fallback_to_source,
        )
        item["photoIndex"] = index
        items.append(item)

    summary = summarize_image_batch(items)
    summary["selectedSourcePhotoUrls"] = selected_urls
    summary["sourceNmId"] = source.get("nmId")
    return _write_ttl_cache(IMAGE_BATCH_CACHE, cache_key, summary)


def run_autorun_workflow(
    raw_value: str,
    overrides_payload: dict[str, Any] | None = None,
    photo_index: int = 1,
    design_brief: str = "",
    characteristics_text: str = "",
) -> dict[str, Any]:
    started_at = datetime.now(tz=timezone.utc).isoformat()
    source_bundle = resolve_source_bundle(raw_value)
    source_bundle = apply_characteristics_override(source_bundle, characteristics_text)
    draft_bundle = build_draft_from_bundle(source_bundle, overrides_payload)
    text_result = generate_text_from_source_bundle(source_bundle, fallback_to_local=True)
    image_result = generate_image_set_with_fallback(
        raw_value,
        design_brief,
        source_bundle["source"],
        fallback_to_source=True,
    )

    wb_status: dict[str, Any] | None = None
    wb_error: str | None = None
    if load_config().wb_api_token:
        try:
            wb_status = fetch_wb_status()
        except (ConfigError, WBRequestError) as exc:
            wb_error = str(exc)

    ready_for_upload = bool(draft_bundle["uploadReadiness"]["ready"])
    workflow_steps = [
        {
            "code": "source_resolve",
            "title": "Source snapshot",
            "status": "done",
            "note": (
                f"Получены карточка, фото и {draft_bundle['source']['characteristicsCount']} "
                f"характеристик по nmId {draft_bundle['nmId']}."
            ),
        },
        {
            "code": "draft_build",
            "title": "Draft builder",
            "status": "done" if ready_for_upload else "blocked",
            "note": (
                "Черновик собран и готов к загрузке в WB."
                if ready_for_upload
                else "Черновик собран, но перед загрузкой остались blockers."
            ),
        },
        {
            "code": "text_generation",
            "title": "Текст карточки",
            "status": "done" if text_result["status"] == "generated" else "fallback",
            "note": (
                f"Текст собран моделью {text_result['model']}."
                if text_result["status"] == "generated"
                else "AI генерация текста не отработала, поэтому использован локальный текстовый fallback."
            ),
        },
        {
            "code": "image_generation",
            "title": "Редизайн фото",
            "status": (
                "done"
                if image_result["status"] == "generated"
                else "warning"
                if image_result["status"] == "partial"
                else "fallback"
            ),
            "note": (
                (
                    f"Первые 4 source-фото обработаны моделью {image_result['model']}."
                    if image_result["status"] == "generated"
                    else f"Часть из 4 source-фото обработана моделью {image_result['model']}, часть оставлена как fallback."
                    if image_result["status"] == "partial"
                    else "Gemini недоступен или без квоты. В результате оставлены исходные фото."
                )
            ),
        },
        {
            "code": "wb_account_check",
            "title": "WB account check",
            "status": "done" if wb_status else "warning",
            "note": (
                "WB токен подтвержден, seller info и лимиты получены."
                if wb_status
                else f"WB статус не подтвержден в рамках автосценария: {wb_error or 'нет данных'}"
            ),
        },
    ]

    result = {
        **draft_bundle,
        "generatedText": text_result,
        "generatedImage": image_result,
        "workflow": {
            "startedAt": started_at,
            "finishedAt": datetime.now(tz=timezone.utc).isoformat(),
            "readyForUpload": ready_for_upload,
            "summary": (
                "Сценарий выполнен: карточка разобрана, draft собран, текст готов, "
                + (
                    "редизайн первых 4 фото выполнен."
                    if image_result["status"] == "generated"
                    else "редизайн 4 фото выполнен частично, часть кадров ушла в fallback."
                    if image_result["status"] == "partial"
                    else "исходные фото сохранены как fallback из-за Gemini."
                )
            ),
            "steps": workflow_steps,
            "logFile": str(WORKFLOW_LOG_PATH),
        },
    }
    if wb_status:
        result["wbStatus"] = wb_status

    append_workflow_log(
        {
            "workflow": "autorun",
            "input": raw_value.strip(),
            "nmId": draft_bundle["nmId"],
            "readyForUpload": ready_for_upload,
            "textModel": text_result.get("model"),
            "textStatus": text_result.get("status"),
            "imageModel": image_result.get("model"),
            "imageStatus": image_result.get("status"),
            "imageFallbackReason": image_result.get("fallbackReason"),
            "priceSource": draft_bundle["draft"].get("priceSource"),
            "hasBlockers": bool(draft_bundle["uploadReadiness"]["blockers"]),
        }
    )
    append_workflow_history(
        build_workflow_history_snapshot(
            result,
            raw_value,
            characteristics_text=source_bundle["characteristicsText"],
            design_brief=design_brief,
            photo_index=photo_index,
        )
    )
    return result


def build_workflow_history_snapshot(
    result: dict[str, Any],
    raw_value: str,
    characteristics_text: str,
    design_brief: str,
    photo_index: int,
) -> dict[str, Any]:
    source = result.get("source") or {}
    draft = result.get("draft") or {}
    generated_text = result.get("generatedText") or {}
    workflow = result.get("workflow") or {}

    return {
        "workflow": "autorun",
        "input": raw_value.strip(),
        "nmId": result.get("nmId"),
        "normalizedUrl": result.get("normalizedUrl"),
        "resolver": result.get("resolver"),
        "sellerName": draft.get("sellerName"),
        "brand": draft.get("brand"),
        "characteristicsText": characteristics_text,
        "designBrief": design_brief,
        "photoIndex": photo_index,
        "textStatus": generated_text.get("status"),
        "textModel": generated_text.get("model"),
        "imageStatus": (result.get("generatedImage") or {}).get("status"),
        "imageModel": (result.get("generatedImage") or {}).get("model"),
        "data": {
            "input": result.get("input"),
            "normalizedUrl": result.get("normalizedUrl"),
            "resolver": result.get("resolver"),
            "nmId": result.get("nmId"),
            "rewritePolicy": result.get("rewritePolicy"),
            "stages": result.get("stages"),
            "source": {
                "nmId": source.get("nmId"),
                "title": source.get("title"),
                "brand": source.get("brand"),
                "supplier": source.get("supplier"),
                "subjectId": source.get("subjectId"),
                "subjectName": source.get("subjectName"),
                "price": source.get("price"),
                "photoCount": source.get("photoCount"),
                "photos": source.get("photos", []),
                "description": source.get("description"),
                "characteristicsCount": source.get("characteristicsCount"),
            },
            "template": result.get("template"),
            "characteristicsText": characteristics_text,
            "draft": draft,
            "uploadReadiness": result.get("uploadReadiness"),
            "uploadPayloadCandidate": result.get("uploadPayloadCandidate"),
            "generatedText": generated_text,
            "generatedImage": result.get("generatedImage") or {},
            "workflow": workflow,
            "wbStatus": result.get("wbStatus"),
        },
        "summary": workflow.get("summary"),
        "readyForUpload": workflow.get("readyForUpload"),
    }


def select_publish_media_urls(
    source: dict[str, Any],
    minimum_count: int = MIN_WB_MEDIA_COUNT,
) -> list[str]:
    photos = [str(url).strip() for url in source.get("photos", []) if str(url).strip()]
    selected = photos[:minimum_count]
    if len(selected) < minimum_count:
        raise WBRequestError(
            f"Для отправки в WB нужно минимум {minimum_count} фото. "
            f"В source-карточке найдено только {len(photos)}."
        )
    return selected


def can_reuse_generated_image_batch(
    image_batch: dict[str, Any] | None,
    source: dict[str, Any],
    minimum_count: int = MIN_WB_MEDIA_COUNT,
) -> bool:
    if not isinstance(image_batch, dict):
        return False
    items = image_batch.get("items") or []
    if not isinstance(items, list) or len(items) < minimum_count:
        return False
    source_nm_id = source.get("nmId")
    payload_source_nm_id = image_batch.get("sourceNmId")
    if source_nm_id is not None and payload_source_nm_id is not None:
        try:
            if int(payload_source_nm_id) != int(source_nm_id):
                return False
        except (TypeError, ValueError):
            return False

    for index, item in enumerate(items[:minimum_count]):
        source_photo = item.get("sourcePhoto") or {}
        status = str(item.get("status") or "").strip().lower()
        model_name = str(item.get("model") or "").strip().lower()
        if status != "generated" or model_name == "source-image-fallback":
            return False
        if not str(source_photo.get("url", "")).strip():
            return False
        if not str(item.get("mimeType", "")).strip():
            return False
        if not str(item.get("data", "")).strip():
            return False
    return True


def get_publishable_image_batch_blockers(
    image_batch: dict[str, Any] | None,
    source: dict[str, Any],
    minimum_count: int = MIN_WB_MEDIA_COUNT,
) -> list[str]:
    blockers: list[str] = []
    if not isinstance(image_batch, dict):
        return ["Перед публикацией нужно подтвердить 4 сгенерированных фото."]

    items = list(image_batch.get("items") or [])[:minimum_count]
    if len(items) < minimum_count:
        return ["Перед публикацией нужно подтвердить 4 подготовленных фото для текущей карточки."]

    source_nm_id = source.get("nmId")
    payload_source_nm_id = image_batch.get("sourceNmId")
    if source_nm_id is not None and payload_source_nm_id is not None:
        try:
            if int(payload_source_nm_id) != int(source_nm_id):
                return ["Перед публикацией нужно подтвердить 4 подготовленных фото для текущей карточки."]
        except (TypeError, ValueError):
            return ["Перед публикацией нужно подтвердить 4 подготовленных фото для текущей карточки."]

    for photo_number, item in enumerate(items, start=1):
        source_photo = item.get("sourcePhoto") or {}
        status = str(item.get("status") or "").strip().lower()
        model_name = str(item.get("model") or "").strip().lower()
        if not str(source_photo.get("url", "")).strip():
            blockers.append(
                f"Слот {photo_number} не привязан к исходному фото текущей карточки."
            )
            continue
        if not str(item.get("mimeType", "")).strip() or not str(item.get("data", "")).strip():
            blockers.append(
                f"Слот {photo_number} не содержит готового бинарного изображения для отправки в WB."
            )
            continue
        if status != "generated" or model_name == "source-image-fallback":
            blockers.append(
                f"Слот {photo_number} не прошел AI-редизайн и сейчас содержит fallback/source-фото."
            )
    return blockers


def normalize_generated_image_batch(
    image_batch: dict[str, Any],
    source: dict[str, Any],
) -> dict[str, Any]:
    normalized = copy.deepcopy(image_batch)
    items = [item for item in list(normalized.get("items") or []) if isinstance(item, dict)]
    summary = summarize_image_batch(items)
    normalized.update(summary)
    normalized["sourceNmId"] = source.get("nmId")
    normalized["selectedSourcePhotoUrls"] = [
        str((item.get("sourcePhoto") or {}).get("url", "")).strip()
        for item in items
        if str((item.get("sourcePhoto") or {}).get("url", "")).strip()
    ]
    return normalized


def prepare_generated_publish_batch(
    raw_value: str,
    source: dict[str, Any],
    design_brief: str,
    generated_image_payload: dict[str, Any] | None = None,
    minimum_count: int = MIN_WB_MEDIA_COUNT,
) -> dict[str, Any]:
    if can_reuse_generated_image_batch(generated_image_payload, source, minimum_count=minimum_count):
        batch = normalize_generated_image_batch(dict(generated_image_payload or {}), source)
        batch["reused"] = True
        return batch

    batch = generate_image_set_with_fallback(
        raw_value,
        design_brief,
        source,
        minimum_count=minimum_count,
        fallback_to_source=True,
    )
    if get_publishable_image_batch_blockers(batch, source, minimum_count=minimum_count):
        refreshed_batch = generate_image_set_with_fallback(
            raw_value,
            design_brief,
            source,
            minimum_count=minimum_count,
            fallback_to_source=True,
            force_refresh=True,
        )
        batch = refreshed_batch
    batch = repair_partial_generated_publish_batch(
        raw_value,
        source,
        design_brief,
        batch,
        minimum_count=minimum_count,
    )
    batch["reused"] = False
    return batch


def repair_partial_generated_publish_batch(
    raw_value: str,
    source: dict[str, Any],
    design_brief: str,
    image_batch: dict[str, Any],
    minimum_count: int = MIN_WB_MEDIA_COUNT,
) -> dict[str, Any]:
    if not get_publishable_image_batch_blockers(image_batch, source, minimum_count=minimum_count):
        return image_batch

    items = list(image_batch.get("items") or [])[:minimum_count]
    repaired_items: list[dict[str, Any]] = []
    for photo_index in range(1, minimum_count + 1):
        existing_item = items[photo_index - 1] if photo_index - 1 < len(items) else {}
        single_batch = {"items": [existing_item], "sourceNmId": source.get("nmId")}
        if not get_publishable_image_batch_blockers(single_batch, source, minimum_count=1):
            repaired_items.append(existing_item)
            continue

        source_photo = fetch_source_photo_asset_from_source(source, photo_index)
        repaired_items.append(
            generate_image_with_fallback(
                raw_value,
                design_brief,
                photo_index=photo_index,
                image_base64=source_photo["data"],
                mime_type=source_photo["mimeType"],
                source_photo=source_photo,
                fallback_to_source=True,
                force_refresh=True,
            )
        )

    repaired_batch = normalize_generated_image_batch(
        {
            "items": repaired_items,
            "sourceNmId": source.get("nmId"),
        },
        source,
    )
    repaired_batch["notes"] = [
        *list(image_batch.get("notes") or []),
        "Частично неудачный batch был дособран одиночной генерацией проблемных слотов.",
    ]
    return repaired_batch


def upload_generated_media_batch(
    nm_id: int,
    image_batch: dict[str, Any],
    minimum_count: int = MIN_WB_MEDIA_COUNT,
) -> dict[str, Any]:
    items = list(image_batch.get("items") or [])[:minimum_count]
    if len(items) < minimum_count:
        raise WBRequestError(f"Для отправки в WB нужно минимум {minimum_count} подготовленных изображений.")

    upload_results: list[dict[str, Any]] = []
    for photo_number, item in enumerate(items, start=1):
        encoded = str(item.get("data", "")).strip()
        mime_type = str(item.get("mimeType", "")).strip() or "image/png"
        if not encoded:
            raise WBRequestError(f"Не найдено бинарное изображение для фото №{photo_number}.")
        file_bytes = base64.b64decode(encoded)
        response = upload_card_media_file(
            nm_id,
            photo_number,
            file_bytes,
            mime_type,
        )
        upload_results.append(
            {
                "photoNumber": photo_number,
                "status": item.get("status"),
                "sourcePhotoUrl": (item.get("sourcePhoto") or {}).get("url"),
                "response": response,
            }
        )
        if photo_number < minimum_count:
            time.sleep(0.7)

    return {
        "status": "uploaded",
        "uploadedCount": len(upload_results),
        "generatedCount": image_batch.get("generatedCount"),
        "fallbackCount": image_batch.get("fallbackCount"),
        "batchStatus": image_batch.get("status"),
        "reusedGeneratedBatch": bool(image_batch.get("reused")),
        "sourcePhotoUrls": list(image_batch.get("selectedSourcePhotoUrls") or []),
        "items": upload_results,
    }


def verify_uploaded_media_presence(
    vendor_code: str,
    expected_minimum: int = 1,
) -> dict[str, Any]:
    card = find_product_card_by_vendor_code(vendor_code, attempts=4, delay_seconds=4.0)
    photos = list((card or {}).get("photos") or [])
    return {
        "verified": len(photos) >= max(1, expected_minimum),
        "photoCount": len(photos),
        "card": card,
    }


def build_characteristics_verification(
    source_characteristics: list[dict[str, Any]],
    mapped_characteristics: list[dict[str, Any]],
    seller_card: dict[str, Any] | None,
) -> dict[str, Any]:
    source_count = len(source_characteristics)
    mapped_count = sum(
        1
        for item in mapped_characteristics
        if item.get("status") == "mapped"
        and item.get("templateId") is not None
        and item.get("uploadValue") is not None
    )
    seller_count = len(list((seller_card or {}).get("characteristics") or []))
    return {
        "sourceCount": source_count,
        "mappedCount": mapped_count,
        "sellerCount": seller_count,
        "verified": mapped_count == 0 or seller_count >= mapped_count,
    }


def append_publish_attempt_log(
    raw_value: str,
    draft_bundle: dict[str, Any],
    publish_result: dict[str, Any],
) -> None:
    characteristics_verification = publish_result.get("characteristicsVerification") or {}
    card = publish_result.get("card") or {}
    append_workflow_log(
        {
            "workflow": "wb_publish",
            "input": raw_value.strip(),
            "nmId": draft_bundle.get("nmId"),
            "vendorCode": publish_result.get("vendorCode"),
            "status": publish_result.get("status"),
            "message": publish_result.get("message"),
            "publishedNmId": card.get("nmId"),
            "selectedMediaCount": publish_result.get("selectedMediaCount"),
            "generatedMediaCount": publish_result.get("generatedMediaCount"),
            "fallbackMediaCount": publish_result.get("fallbackMediaCount"),
            "blockers": list(publish_result.get("blockers") or []),
            "mappedCharacteristicsCount": characteristics_verification.get("mappedCount"),
            "sellerCharacteristicsCount": characteristics_verification.get("sellerCount"),
            "hasWarnings": bool(publish_result.get("warnings")),
            "hasErrors": bool(publish_result.get("publishErrors")),
        }
    )


def wait_for_created_card(vendor_code: str) -> dict[str, Any] | None:
    return find_product_card_by_vendor_code(
        vendor_code,
        attempts=CARD_CREATION_LOOKUP_ATTEMPTS,
        delay_seconds=CARD_CREATION_LOOKUP_DELAY_SECONDS,
    )


def publish_draft_to_wb(
    raw_value: str,
    overrides_payload: dict[str, Any] | None = None,
    characteristics_text: str = "",
    design_brief: str = "",
    generated_image_payload: dict[str, Any] | None = None,
    generated_text_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    draft_bundle = build_draft(raw_value, overrides_payload, characteristics_text)
    return publish_prepared_draft_to_wb(
        raw_value,
        draft_bundle,
        design_brief=design_brief,
        generated_image_payload=generated_image_payload,
        generated_text_payload=generated_text_payload,
    )


def publish_prepared_draft_to_wb(
    raw_value: str,
    draft_bundle: dict[str, Any],
    design_brief: str = "",
    generated_image_payload: dict[str, Any] | None = None,
    generated_text_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    draft_bundle = apply_generated_text_to_draft_bundle(draft_bundle, generated_text_payload)
    draft = draft_bundle.get("draft") or {}
    readiness = draft_bundle.get("uploadReadiness") or {}
    characteristics_summary = draft_bundle.get("characteristicsSummary") or {}
    vendor_code = str(draft.get("vendorCode", "")).strip()
    publish_result = {
        "status": "blocked",
        "vendorCode": vendor_code,
        "message": "",
        "blockers": list(readiness.get("blockers") or []),
        "warnings": list(readiness.get("warnings") or []),
        "selectedMediaUrls": [],
        "selectedMediaCount": 0,
        "selectedSourcePhotoUrls": [],
        "generatedMediaCount": 0,
        "fallbackMediaCount": 0,
        "imageBatchStatus": "idle",
        "mediaUploadMode": "none",
        "card": None,
        "media": None,
        "mediaVerification": None,
        "characteristicsSummary": characteristics_summary,
        "characteristicsVerification": {
            "sourceCount": int(characteristics_summary.get("sourceCount") or 0),
            "mappedCount": int(characteristics_summary.get("mappedCount") or 0),
            "sellerCount": 0,
            "verified": False,
        },
        "createResponse": None,
        "updateResponse": None,
        "publishErrors": [],
    }

    if not readiness.get("ready"):
        publish_result["message"] = "Черновик еще не готов к публикации в WB."
        append_publish_attempt_log(raw_value, draft_bundle, publish_result)
        return {**draft_bundle, "publish": publish_result}

    image_batch = prepare_generated_publish_batch(
        raw_value,
        draft_bundle["source"],
        design_brief,
        generated_image_payload=generated_image_payload,
    )
    selected_source_photo_urls = list(image_batch.get("selectedSourcePhotoUrls") or [])
    publish_result["selectedMediaUrls"] = selected_source_photo_urls
    publish_result["selectedSourcePhotoUrls"] = selected_source_photo_urls
    publish_result["selectedMediaCount"] = len(selected_source_photo_urls)
    publish_result["generatedMediaCount"] = int(image_batch.get("generatedCount") or 0)
    publish_result["fallbackMediaCount"] = int(image_batch.get("fallbackCount") or 0)
    publish_result["imageBatchStatus"] = str(image_batch.get("status") or "idle")
    publish_result["mediaUploadMode"] = "generated-binary-batch"
    image_batch_blockers = get_publishable_image_batch_blockers(
        image_batch,
        draft_bundle["source"],
    )
    if image_batch_blockers:
        publish_result["blockers"].extend(image_batch_blockers)
        publish_result["message"] = (
            "Публикация остановлена: в WB можно отправлять только 4 подтвержденных AI-фото без fallback."
        )
        publish_result["mediaUploadMode"] = "blocked"
        append_publish_attempt_log(raw_value, draft_bundle, publish_result)
        return {**draft_bundle, "publish": publish_result}

    existing_card = find_product_card_by_vendor_code(vendor_code, attempts=1, delay_seconds=0)
    create_response: dict[str, Any] | None = None
    update_response: dict[str, Any] | None = None
    card = existing_card
    recovered_existing_card = False
    if card is None:
        try:
            create_response = upload_product_cards(draft_bundle["uploadPayloadCandidate"])
            card = wait_for_created_card(vendor_code)
        except WBRequestError as exc:
            if not is_vendor_code_conflict(str(exc)):
                raise
            recovered_nm_id = find_recent_published_nm_id(vendor_code)
            recovered_card = wait_for_created_card(vendor_code) or find_product_card_by_vendor_code(
                vendor_code,
                attempts=5,
                delay_seconds=2.0,
            )
            if recovered_card is None:
                if recovered_nm_id is None:
                    raise
                raise WBRequestError(
                    "WB вернул conflict по vendorCode, но seller API не отдает эту карточку. "
                    f"Локальный nmID {recovered_nm_id} для {vendor_code} устарел, поэтому обновление невозможно."
                ) from exc
            card = recovered_card
            recovered_existing_card = True
    publish_result["createResponse"] = create_response

    if card is None:
        publish_result["status"] = "queued"
        publish_result["message"] = (
            "Запрос на создание карточки отправлен, но WB еще не вернул nmID даже после ожидания. "
            "Карточка может появиться позже, поэтому медиа еще не были отправлены."
        )
        append_publish_attempt_log(raw_value, draft_bundle, publish_result)
        return {**draft_bundle, "publish": publish_result}

    if existing_card is not None or recovered_existing_card:
        current_card = card
        if current_card.get("imtID") is None or not list(current_card.get("sizes") or []):
            current_card = wait_for_created_card(vendor_code) or find_product_card_by_vendor_code(
                vendor_code,
                attempts=5,
                delay_seconds=2.0,
            ) or current_card
        update_payload = build_update_payload(current_card, draft_bundle)
        update_response = update_product_cards(update_payload)
        publish_result["updateResponse"] = update_response
        card = find_product_card_by_vendor_code(vendor_code, attempts=5, delay_seconds=2.0) or current_card

    publish_errors = find_product_errors_by_vendor_code(vendor_code)
    publish_result["publishErrors"] = publish_errors
    if publish_errors:
        publish_result["status"] = "error"
        publish_result["message"] = (
            "WB вернул ошибки при обновлении карточки."
            if existing_card is not None or recovered_existing_card
            else "WB вернул ошибки при создании карточки."
        )
        append_publish_attempt_log(raw_value, draft_bundle, publish_result)
        return {**draft_bundle, "publish": publish_result}

    media_response = upload_generated_media_batch(int(card["nmID"]), image_batch)
    publish_result["card"] = {
        "nmId": card.get("nmID"),
        "imtId": card.get("imtID"),
        "subjectId": card.get("subjectID"),
        "subjectName": card.get("subjectName"),
        "vendorCode": card.get("vendorCode"),
        "title": card.get("title"),
        "createdAt": card.get("createdAt"),
        "updatedAt": card.get("updatedAt"),
    }
    publish_result["media"] = {
        **media_response,
        "response": media_response.get("items"),
    }
    media_verification = verify_uploaded_media_presence(vendor_code, expected_minimum=1)
    publish_result["mediaVerification"] = {
        "verified": media_verification["verified"],
        "photoCount": media_verification["photoCount"],
    }
    characteristics_verification = build_characteristics_verification(
        draft_bundle.get("source", {}).get("characteristics", []),
        draft.get("characteristics", []),
        card,
    )
    publish_result["characteristicsVerification"] = characteristics_verification
    publish_result["status"] = "published" if existing_card is None and not recovered_existing_card else "updated"
    publish_result["message"] = (
        "Карточка создана в WB, и в нее отправлены 4 подготовленных изображения."
        if existing_card is None and not recovered_existing_card
        else "Карточка уже существовала в WB, данные и медиа обновлены 4 подготовленными изображениями."
    )
    if not media_verification["verified"]:
        publish_result["warnings"].append(
            "WB принял запрос на медиа, но карточка пока не показывает фото в метаданных. Нужна повторная проверка после синхронизации."
        )
    if publish_result["fallbackMediaCount"]:
        publish_result["warnings"].append(
            f"Часть кадров не была сгенерирована и ушла в WB как source fallback: {publish_result['fallbackMediaCount']}."
        )
    if not characteristics_verification["verified"]:
        publish_result["warnings"].append(
            "После обновления WB вернул меньше характеристик, чем ушло в upload payload. Нужна повторная сверка карточки."
        )

    append_publish_attempt_log(raw_value, draft_bundle, publish_result)
    append_workflow_history(
        {
            "workflow": "wb_publish",
            "input": raw_value.strip(),
            "nmId": draft_bundle.get("nmId"),
            "normalizedUrl": draft_bundle.get("normalizedUrl"),
            "resolver": draft_bundle.get("resolver"),
            "sellerName": draft.get("sellerName"),
            "brand": draft.get("brand"),
            "summary": publish_result["message"],
            "readyForUpload": bool(readiness.get("ready")),
            "textStatus": str((generated_text_payload or {}).get("status") or ""),
            "textModel": str((generated_text_payload or {}).get("model") or ""),
            "imageStatus": str(image_batch.get("status") or ""),
            "imageModel": str(image_batch.get("model") or ""),
            "data": {
                "input": draft_bundle.get("input"),
                "normalizedUrl": draft_bundle.get("normalizedUrl"),
                "resolver": draft_bundle.get("resolver"),
                "nmId": draft_bundle.get("nmId"),
                "source": draft_bundle.get("source"),
                "draft": draft_bundle.get("draft"),
                "uploadReadiness": draft_bundle.get("uploadReadiness"),
                "generatedText": generated_text_payload or {},
                "generatedImage": image_batch,
                "publish": publish_result,
            },
        }
    )
    return {**draft_bundle, "publish": publish_result}
