from __future__ import annotations

import base64
import http.client
import json
import ssl
import time
from typing import Any
import urllib.error
import urllib.request

from backend.ai_prompts import (
    build_collage_design_prompt,
    build_image_edit_prompt,
    build_text_input,
    build_text_instructions,
)
from backend.config import ConfigError, ensure_key, load_config


class AIRequestError(RuntimeError):
    """Raised when an upstream AI request fails."""


TEXT_RESPONSE_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {
            "type": "string",
            "description": "Новое название товара без бренда, магазина и чужих марок.",
        },
        "description": {
            "type": "string",
            "description": "Нейтральное описание товара только по фактам из характеристик.",
        },
        "notes": {
            "type": "array",
            "description": "Короткие замечания о пропущенных или сомнительных данных.",
            "items": {"type": "string"},
        },
    },
    "required": ["title", "description", "notes"],
    "additionalProperties": False,
}


def _http_post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: int = 60,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    attempts = 2
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise AIRequestError(_format_api_error(exc.code, exc.reason, body)) from exc
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            ConnectionError,
            ssl.SSLError,
            OSError,
        ) as exc:
            last_exc = exc
            if attempt < attempts and _is_retryable_transport_error(exc):
                time.sleep(0.4 * attempt)
                continue
            raise AIRequestError(_format_transport_error(exc)) from exc

    raise AIRequestError(_format_transport_error(last_exc or RuntimeError("unknown transport error")))


def _format_api_error(status_code: int, reason: str, body: str) -> str:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return f"{status_code} {reason}: {body}"

    error = payload.get("error", {})
    message = error.get("message")
    code = error.get("code") or error.get("status")
    if message and code:
        return f"{status_code} {reason}: {code} - {message}"
    if message:
        return f"{status_code} {reason}: {message}"
    return f"{status_code} {reason}: {body}"


def _is_retryable_transport_error(exc: Exception) -> bool:
    message = str(exc).lower()
    if isinstance(exc, http.client.RemoteDisconnected):
        return True
    if isinstance(exc, (TimeoutError, ssl.SSLError, ConnectionError)):
        return True
    if isinstance(exc, urllib.error.URLError):
        return True
    if isinstance(exc, OSError) and any(
        token in message for token in ("timed out", "connection reset", "temporarily unavailable")
    ):
        return True
    return False


def _format_transport_error(exc: Exception) -> str:
    if isinstance(exc, http.client.RemoteDisconnected):
        return "Gemini закрыл соединение без ответа. Это временный сетевой сбой upstream API."
    if isinstance(exc, urllib.error.URLError):
        return f"Не удалось подключиться к API: {exc.reason}"
    return f"Сбой сетевого запроса к AI API: {exc}"


def _extract_openai_output_text(response_payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for item in response_payload.get("output", []):
        for content in item.get("content", []):
            if content.get("type") == "output_text" and content.get("text"):
                chunks.append(content["text"])
    text = "\n".join(chunk.strip() for chunk in chunks if chunk.strip()).strip()
    if text:
        return text
    raise AIRequestError("OpenAI вернул ответ без текстового содержимого.")


def _extract_gemini_output_text(response_payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for candidate in response_payload.get("candidates", []):
        content = candidate.get("content", {})
        for part in content.get("parts", []):
            text = part.get("text")
            if text:
                chunks.append(str(text).strip())
    combined = "\n".join(chunk for chunk in chunks if chunk).strip()
    if combined:
        return combined
    raise AIRequestError("Gemini вернул ответ без текстового содержимого.")


def _extract_json_object(text: str, provider_label: str) -> dict[str, Any]:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise AIRequestError(f"{provider_label} вернул текст, но не JSON.")
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise AIRequestError(f"Не удалось разобрать JSON из ответа {provider_label}.") from exc


def _normalize_generated_copy(parsed: dict[str, Any], model_name: str) -> dict[str, Any]:
    title = str(parsed.get("title", "")).strip()
    description = str(parsed.get("description", "")).strip()
    raw_notes = parsed.get("notes")

    notes: list[str] = []
    if isinstance(raw_notes, list):
        notes = [str(item).strip() for item in raw_notes if str(item).strip()]
    elif raw_notes:
        note = str(raw_notes).strip()
        if note:
            notes = [note]

    if not title or not description:
        raise AIRequestError(
            f"Модель {model_name} вернула неполный JSON: нужны поля title и description."
        )

    return {
        "title": title,
        "description": description,
        "notes": notes,
        "model": model_name,
    }


def build_gemini_text_payload(
    source_title: str,
    characteristics_text: str,
    source_description: str = "",
) -> dict[str, Any]:
    return {
        "system_instruction": {
            "parts": [{"text": build_text_instructions()}],
        },
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": build_text_input(
                            source_title,
                            characteristics_text,
                            source_description,
                        ),
                    }
                ],
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": TEXT_RESPONSE_JSON_SCHEMA,
        },
    }


def _generate_product_copy_with_openai(
    source_title: str,
    characteristics_text: str,
    source_description: str = "",
) -> dict[str, Any]:
    config = load_config()
    api_key = ensure_key(config.openai_api_key, "OPENAI_API_KEY")

    payload = {
        "model": config.openai_text_model,
        "reasoning": {"effort": "low"},
        "instructions": build_text_instructions(),
        "input": build_text_input(source_title, characteristics_text, source_description),
    }

    response_payload = _http_post_json(
        "https://api.openai.com/v1/responses",
        {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        payload,
    )

    raw_text = _extract_openai_output_text(response_payload)
    parsed = _extract_json_object(raw_text, "OpenAI")
    normalized = _normalize_generated_copy(parsed, config.openai_text_model)
    normalized["rawText"] = raw_text
    return normalized


def _generate_product_copy_with_gemini(
    source_title: str,
    characteristics_text: str,
    source_description: str = "",
) -> dict[str, Any]:
    config = load_config()
    api_key = ensure_key(config.gemini_api_key, "GEMINI_API_KEY")

    response_payload = _http_post_json(
        (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{config.gemini_text_model}:generateContent"
        ),
        {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        build_gemini_text_payload(source_title, characteristics_text, source_description),
    )

    raw_text = _extract_gemini_output_text(response_payload)
    parsed = _extract_json_object(raw_text, "Gemini")
    normalized = _normalize_generated_copy(parsed, config.gemini_text_model)
    normalized["rawText"] = raw_text
    return normalized


def generate_product_copy_with_provider(
    provider: str,
    source_title: str,
    characteristics_text: str,
    source_description: str = "",
) -> dict[str, Any]:
    normalized_provider = provider.strip().lower()
    if normalized_provider == "gemini":
        return _generate_product_copy_with_gemini(
            source_title,
            characteristics_text,
            source_description,
        )
    if normalized_provider == "openai":
        return _generate_product_copy_with_openai(
            source_title,
            characteristics_text,
            source_description,
        )
    raise ConfigError("TEXT_PROVIDER должен быть 'gemini' или 'openai'.")


def generate_product_copy(
    source_title: str,
    characteristics_text: str,
    source_description: str = "",
) -> dict[str, Any]:
    config = load_config()
    return generate_product_copy_with_provider(
        config.text_provider,
        source_title,
        characteristics_text,
        source_description,
    )


def generate_image_variant(
    image_base64: str,
    mime_type: str,
    design_brief: str,
    photo_index: int = 1,
) -> dict[str, Any]:
    config = load_config()
    api_key = ensure_key(config.gemini_api_key, "GEMINI_API_KEY")

    payload = build_gemini_image_payload(image_base64, mime_type, design_brief, photo_index)

    response_payload = _http_post_json(
        (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{config.gemini_image_model}:generateContent"
        ),
        {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        payload,
        timeout=120,
    )

    image = _extract_gemini_image(response_payload)
    image["model"] = config.gemini_image_model
    image["usedPrompt"] = build_image_edit_prompt(design_brief, photo_index=photo_index)
    return image


def generate_design_collage_with_gemini(
    source_files: list[dict[str, str]],
    product_name: str = "",
    design_brief: str = "",
) -> dict[str, Any]:
    config = load_config()
    api_key = ensure_key(config.gemini_api_key, "GEMINI_API_KEY")
    payload = build_gemini_collage_payload(source_files, product_name, design_brief)

    response_payload = _http_post_json(
        (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{config.gemini_image_model}:generateContent"
        ),
        {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        payload,
        timeout=180,
    )

    image = _extract_gemini_image(response_payload)
    image["model"] = config.gemini_image_model
    image["usedPrompt"] = build_collage_design_prompt(
        product_name,
        design_brief,
        len(source_files),
    )
    return image


def build_gemini_image_payload(
    image_base64: str,
    mime_type: str,
    design_brief: str,
    photo_index: int = 1,
) -> dict[str, Any]:
    return {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": image_base64,
                        }
                    },
                    {"text": build_image_edit_prompt(design_brief, photo_index=photo_index)},
                ],
            }
        ]
    }


def build_gemini_collage_payload(
    source_files: list[dict[str, str]],
    product_name: str = "",
    design_brief: str = "",
) -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    for source_file in source_files:
        parts.append(
            {
                "inline_data": {
                    "mime_type": str(source_file.get("mimeType", "")).strip(),
                    "data": str(source_file.get("data", "")).strip(),
                }
            }
        )
    parts.append(
        {
            "text": build_collage_design_prompt(
                product_name,
                design_brief,
                len(source_files),
            )
        }
    )
    return {
        "contents": [
            {
                "role": "user",
                "parts": parts,
            }
        ]
    }


def _extract_gemini_image(response_payload: dict[str, Any]) -> dict[str, Any]:
    for candidate in response_payload.get("candidates", []):
        content = candidate.get("content", {})
        for part in content.get("parts", []):
            blob = part.get("inlineData") or part.get("inline_data")
            if blob and blob.get("data"):
                return {
                    "mimeType": blob.get("mimeType") or blob.get("mime_type") or "image/png",
                    "data": blob["data"],
                }
    raise AIRequestError("Gemini вернул ответ без изображения.")


def build_test_png_base64() -> tuple[str, str]:
    png_base64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
        "/x8AAwMCAO6p6N8AAAAASUVORK5CYII="
    )
    # Validate at startup-time for test usage only.
    base64.b64decode(png_base64)
    return "image/png", png_base64
