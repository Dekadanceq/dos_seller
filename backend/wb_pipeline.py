from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any
from urllib.parse import urlparse


SUPPORTED_HOSTS = {
    "wildberries.ru",
    "www.wildberries.ru",
    "m.wildberries.ru",
    "global.wildberries.ru",
    "www.global.wildberries.ru",
}

CATALOG_ID_PATTERN = re.compile(r"/catalog/(?P<nm_id>\d+)(?:/|$)", re.IGNORECASE)
RAW_ID_PATTERN = re.compile(r"^\d{5,12}$")


class PipelineValidationError(ValueError):
    """Raised when the incoming value cannot be resolved into a WB card link."""


@dataclass(frozen=True)
class PipelineStage:
    code: str
    title: str
    status: str
    note: str


def extract_nm_id(raw_value: str) -> tuple[int, str, str]:
    """Return (nm_id, normalized_url, resolver_code)."""
    value = (raw_value or "").strip()
    if not value:
        raise PipelineValidationError("Пустая ссылка. Вставьте ссылку на карточку WB или сам nmId.")

    if RAW_ID_PATTERN.fullmatch(value):
        nm_id = int(value)
        return nm_id, f"https://www.wildberries.ru/catalog/{nm_id}/detail.aspx", "raw-id"

    normalized = value if "://" in value else f"https://{value}"
    parsed = urlparse(normalized)

    if parsed.scheme not in {"http", "https"}:
        raise PipelineValidationError("Поддерживаются только http и https ссылки.")

    host = (parsed.netloc or "").lower()
    if host not in SUPPORTED_HOSTS:
        raise PipelineValidationError(
            "Сейчас поддерживаются ссылки на wildberries.ru и global.wildberries.ru."
        )

    match = CATALOG_ID_PATTERN.search(parsed.path)
    if not match:
        raise PipelineValidationError("Не удалось извлечь nmId из ссылки WB.")

    nm_id = int(match.group("nm_id"))
    normalized_url = f"https://{host}/catalog/{nm_id}/detail.aspx"
    return nm_id, normalized_url, "catalog-path"


def build_pipeline_preview(raw_value: str) -> dict[str, Any]:
    nm_id, normalized_url, resolver_code = extract_nm_id(raw_value)

    stages = [
        PipelineStage(
            code="link_received",
            title="Ссылка принята",
            status="done",
            note="Входное значение прошло базовую валидацию.",
        ),
        PipelineStage(
            code="nm_id_resolved",
            title="nmId определен",
            status="done",
            note=f"Из ссылки получен артикул WB: {nm_id}.",
        ),
        PipelineStage(
            code="source_card_fetch",
            title="Поиск исходной карточки",
            status="next",
            note=(
                "Следующий шаг - попытаться получить структуру карточки безопасным "
                "для нашего пайплайна способом. В этой первой версии источник еще не подключен."
            ),
        ),
        PipelineStage(
            code="subject_template_selection",
            title="Выбор шаблона по subjectID",
            status="blocked",
            note="Шаблон должен выбираться по subjectID, а он появится только после чтения исходной карточки.",
        ),
        PipelineStage(
            code="characteristics_normalization",
            title="Нормализация характеристик",
            status="blocked",
            note="Нужны сырые характеристики товара, чтобы переписать их в наш внутренний формат.",
        ),
        PipelineStage(
            code="draft_generation",
            title="Черновик новой карточки",
            status="blocked",
            note="Описание и наименование можно генерировать только после структурирования характеристик.",
        ),
        PipelineStage(
            code="wb_upload",
            title="Загрузка в WB",
            status="blocked",
            note="Для загрузки понадобится полный payload карточки и seller token категории Content.",
        ),
    ]

    return {
        "input": raw_value.strip(),
        "normalizedUrl": normalized_url,
        "nmId": nm_id,
        "resolver": resolver_code,
        "rewritePolicy": {
            "sellerName": "MiraCYL",
            "brand": "без бренда",
            "descriptionStrategy": "generate-from-characteristics",
        },
        "template": {
            "selectionBasis": "subjectID",
            "templateKey": None,
            "status": "waiting-for-source-card",
        },
        "missingEvidence": [
            "Источник данных для произвольной публичной карточки еще не подключен.",
            "subjectID еще неизвестен, поэтому шаблон категории пока не выбран.",
            "Для загрузки в seller API позже понадобится токен WB Content API.",
        ],
        "nextActions": [
            "Подключить источник исходной карточки и получить subjectID.",
            "Собрать реальные характеристики товара в нормализованный вид.",
            "Сгенерировать описание и подготовить полный payload для WB.",
        ],
        "stages": [asdict(stage) for stage in stages],
    }
