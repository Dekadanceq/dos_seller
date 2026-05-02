from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from backend.wb_pipeline import PipelineValidationError, extract_nm_id


ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT_DIR / "output"
WORKFLOW_LOG_PATH = OUTPUT_DIR / "workflow_runs.jsonl"
WORKFLOW_HISTORY_PATH = OUTPUT_DIR / "workflow_history.jsonl"


def append_workflow_log(entry: dict[str, Any]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    record = {"loggedAt": datetime.now(tz=timezone.utc).isoformat(), **entry}
    with WORKFLOW_LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_recent_workflow_logs(limit: int = 8) -> list[dict[str, Any]]:
    return _read_recent_records(WORKFLOW_LOG_PATH, limit)


def find_recent_published_nm_id(vendor_code: str) -> int | None:
    normalized_vendor_code = vendor_code.strip().lower()
    if not normalized_vendor_code or not WORKFLOW_LOG_PATH.exists():
        return None

    for line in reversed(WORKFLOW_LOG_PATH.read_text(encoding="utf-8").splitlines()):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("workflow") != "wb_publish":
            continue
        if str(record.get("vendorCode", "")).strip().lower() != normalized_vendor_code:
            continue
        published_nm_id = record.get("publishedNmId")
        try:
            return int(published_nm_id)
        except (TypeError, ValueError):
            continue
    return None


def append_workflow_history(entry: dict[str, Any]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    record = {"savedAt": datetime.now(tz=timezone.utc).isoformat(), **entry}
    with WORKFLOW_HISTORY_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_recent_workflow_history(
    limit: int = 12,
    include_data: bool = False,
) -> list[dict[str, Any]]:
    items = _read_recent_records(WORKFLOW_HISTORY_PATH, limit)
    if include_data:
        return items
    return [_summarize_history_record(item) for item in items]


def read_workflow_history_item(saved_at: str) -> dict[str, Any] | None:
    if not WORKFLOW_HISTORY_PATH.exists():
        return None

    for line in reversed(WORKFLOW_HISTORY_PATH.read_text(encoding="utf-8").splitlines()):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("savedAt") == saved_at:
            return record
    return None


def collect_seen_catalog_nm_ids() -> set[int]:
    seen: set[int] = set()
    _collect_seen_nm_ids_from_file(WORKFLOW_LOG_PATH, seen)
    _collect_seen_nm_ids_from_file(WORKFLOW_HISTORY_PATH, seen)
    return seen


def _read_recent_records(path: Path, limit: int) -> list[dict[str, Any]]:
    if not path.exists():
        return []

    items: list[dict[str, Any]] = []
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        if len(items) >= limit:
            break
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return items


def _collect_seen_nm_ids_from_file(path: Path, target: set[int]) -> None:
    if not path.exists():
        return

    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        _collect_seen_nm_ids_from_record(record, target)


def _collect_seen_nm_ids_from_record(record: dict[str, Any], target: set[int]) -> None:
    _add_int_if_present(target, record.get("nmId"))
    _add_nm_id_from_raw_input(target, record.get("input"))

    data = record.get("data") or {}
    if isinstance(data, dict):
        _add_int_if_present(target, data.get("nmId"))
        _add_nm_id_from_raw_input(target, data.get("input"))
        items = data.get("items") or []
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                _add_int_if_present(target, item.get("sourceNmId"))
                _add_int_if_present(target, item.get("publishedNmId"))
                _add_nm_id_from_raw_input(target, item.get("url"))


def _add_int_if_present(target: set[int], value: Any) -> None:
    try:
        if value is not None:
            target.add(int(value))
    except (TypeError, ValueError):
        return


def _add_nm_id_from_raw_input(target: set[int], value: Any) -> None:
    raw_value = str(value or "").strip()
    if not raw_value:
        return
    for chunk in raw_value.split(","):
        candidate = chunk.strip()
        if not candidate:
            continue
        try:
            nm_id, _normalized_url, _resolver = extract_nm_id(candidate)
        except (PipelineValidationError, ValueError):
            continue
        target.add(int(nm_id))


def _summarize_history_record(record: dict[str, Any]) -> dict[str, Any]:
    data = record.get("data") or {}
    generated_text = data.get("generatedText") or {}
    generated_image = data.get("generatedImage") or {}
    return {
        "savedAt": record.get("savedAt"),
        "workflow": record.get("workflow"),
        "input": record.get("input"),
        "nmId": record.get("nmId"),
        "normalizedUrl": record.get("normalizedUrl"),
        "resolver": record.get("resolver"),
        "sellerName": record.get("sellerName"),
        "brand": record.get("brand"),
        "characteristicsText": record.get("characteristicsText"),
        "designBrief": record.get("designBrief"),
        "photoIndex": record.get("photoIndex"),
        "summary": record.get("summary"),
        "readyForUpload": record.get("readyForUpload"),
        "textStatus": record.get("textStatus") or generated_text.get("status"),
        "textModel": record.get("textModel") or generated_text.get("model"),
        "imageStatus": record.get("imageStatus") or generated_image.get("status"),
        "imageModel": record.get("imageModel") or generated_image.get("model"),
    }
