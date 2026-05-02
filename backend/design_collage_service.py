from __future__ import annotations

import base64
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any
import uuid

from backend.ai_clients import generate_design_collage_with_gemini
from backend.config import ROOT_DIR


COLLAGE_OUTPUT_DIR = ROOT_DIR / "output" / "design_collages"
MAX_COLLAGE_SOURCE_FILES = 12
MAX_COLLAGE_SOURCE_FILE_BYTES = 16 * 1024 * 1024
MAX_COLLAGE_TOTAL_BYTES = 32 * 1024 * 1024
MAX_COLLAGE_PDF_PAGES = 4
PDF_RENDER_ZOOM = 1.35
ALLOWED_COLLAGE_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "application/pdf",
}
COLLAGE_RESULT_MIME_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


class DesignCollageError(ValueError):
    """Raised when collage generation input is invalid."""


def generate_design_collage(
    source_files: list[dict[str, Any]],
    product_name: str = "",
    design_brief: str = "",
) -> dict[str, Any]:
    normalized_files = normalize_collage_source_files(source_files)
    gemini_files = prepare_collage_gemini_files(normalized_files)
    generated = generate_design_collage_with_gemini(
        gemini_files,
        product_name=product_name,
        design_brief=design_brief,
    )

    mime_type = str(generated.get("mimeType") or "image/png").strip() or "image/png"
    if mime_type not in COLLAGE_RESULT_MIME_EXTENSIONS:
        mime_type = "image/png"
    try:
        image_bytes = base64.b64decode(str(generated.get("data") or ""), validate=True)
    except (ValueError, TypeError) as exc:
        raise DesignCollageError("Gemini вернул некорректные бинарные данные изображения.") from exc
    if not image_bytes:
        raise DesignCollageError("Gemini вернул пустое изображение.")

    COLLAGE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    suffix = COLLAGE_RESULT_MIME_EXTENSIONS[mime_type]
    filename = f"collage_{datetime.now(tz=timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:10]}{suffix}"
    output_path = COLLAGE_OUTPUT_DIR / filename
    output_path.write_bytes(image_bytes)

    return {
        "status": "generated",
        "createdAt": datetime.now(tz=timezone.utc).isoformat(),
        "imageUrl": f"/api/design-collage/file/{filename}",
        "downloadUrl": f"/api/design-collage/file/{filename}?download=1",
        "filename": filename,
        "mimeType": mime_type,
        "fileSizeBytes": len(image_bytes),
        "model": generated.get("model"),
        "usedPrompt": generated.get("usedPrompt"),
        "preparedFileCount": len(gemini_files),
        "sourceFiles": [
            {
                "name": item["name"],
                "mimeType": item["mimeType"],
                "sizeBytes": item["sizeBytes"],
            }
            for item in normalized_files
        ],
    }


def normalize_collage_source_files(source_files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(source_files, list) or not source_files:
        raise DesignCollageError("Добавьте хотя бы одно фото или PDF.")
    if len(source_files) > MAX_COLLAGE_SOURCE_FILES:
        raise DesignCollageError(f"Можно передать не больше {MAX_COLLAGE_SOURCE_FILES} файлов за один запрос.")

    normalized: list[dict[str, Any]] = []
    total_size = 0
    for index, source_file in enumerate(source_files, start=1):
        if not isinstance(source_file, dict):
            raise DesignCollageError(f"Файл #{index} передан в неверном формате.")
        mime_type = str(source_file.get("mimeType") or "").strip().lower()
        if mime_type not in ALLOWED_COLLAGE_MIME_TYPES:
            raise DesignCollageError(
                f"Файл #{index}: поддерживаются только JPG, PNG, WEBP и PDF."
            )
        data = _strip_data_url_prefix(str(source_file.get("data") or "").strip())
        if not data:
            raise DesignCollageError(f"Файл #{index}: нет base64-данных.")
        try:
            decoded = base64.b64decode(data, validate=True)
        except (ValueError, TypeError) as exc:
            raise DesignCollageError(f"Файл #{index}: некорректный base64.") from exc
        size = len(decoded)
        if size <= 0:
            raise DesignCollageError(f"Файл #{index}: файл пустой.")
        if size > MAX_COLLAGE_SOURCE_FILE_BYTES:
            raise DesignCollageError(
                f"Файл #{index}: размер больше {MAX_COLLAGE_SOURCE_FILE_BYTES // (1024 * 1024)} МБ."
            )
        total_size += size
        if total_size > MAX_COLLAGE_TOTAL_BYTES:
            raise DesignCollageError(
                f"Общий размер файлов больше {MAX_COLLAGE_TOTAL_BYTES // (1024 * 1024)} МБ."
            )
        normalized.append(
            {
                "name": _safe_source_name(str(source_file.get("name") or f"source-{index}")),
                "mimeType": mime_type,
                "data": data,
                "sizeBytes": size,
            }
        )
    return normalized


def prepare_collage_gemini_files(source_files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for source_file in source_files:
        if len(prepared) >= MAX_COLLAGE_SOURCE_FILES:
            break
        if source_file.get("mimeType") == "application/pdf":
            prepared.extend(_render_pdf_source_file(source_file))
        else:
            prepared.append(source_file)
    return prepared[:MAX_COLLAGE_SOURCE_FILES] or source_files


def get_design_collage_file(filename: str) -> tuple[bytes, str, str]:
    safe_name = Path(filename).name
    if not safe_name or safe_name != filename:
        raise DesignCollageError("Некорректное имя файла.")
    path = COLLAGE_OUTPUT_DIR / safe_name
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(safe_name)
    mime_type = _guess_result_mime_type(path.suffix.lower())
    return path.read_bytes(), mime_type, safe_name


def _strip_data_url_prefix(value: str) -> str:
    if "," in value and value.lower().startswith("data:"):
        return value.split(",", 1)[1].strip()
    return value


def _safe_source_name(value: str) -> str:
    name = Path(value).name.strip() or "source"
    return re.sub(r"[\r\n\t]+", " ", name)[:120]


def _render_pdf_source_file(source_file: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        import fitz  # type: ignore
    except ImportError:
        return [source_file]

    try:
        pdf_bytes = base64.b64decode(str(source_file.get("data") or ""), validate=True)
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return [source_file]

    rendered: list[dict[str, Any]] = []
    try:
        matrix = fitz.Matrix(PDF_RENDER_ZOOM, PDF_RENDER_ZOOM)
        page_count = min(len(document), MAX_COLLAGE_PDF_PAGES)
        for page_index in range(page_count):
            page = document.load_page(page_index)
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            image_bytes = pixmap.tobytes("png")
            if not image_bytes or len(image_bytes) > MAX_COLLAGE_SOURCE_FILE_BYTES:
                continue
            rendered.append(
                {
                    "name": f"{source_file.get('name') or 'source.pdf'} page {page_index + 1}.png",
                    "mimeType": "image/png",
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                    "sizeBytes": len(image_bytes),
                }
            )
    finally:
        document.close()

    return rendered or [source_file]


def _guess_result_mime_type(suffix: str) -> str:
    for mime_type, extension in COLLAGE_RESULT_MIME_EXTENSIONS.items():
        if suffix == extension:
            return mime_type
    return "application/octet-stream"
