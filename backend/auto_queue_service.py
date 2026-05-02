from __future__ import annotations

import copy
from datetime import datetime, timezone
import threading
from typing import Any
from uuid import uuid4

from backend.ai_clients import AIRequestError
from backend.auto_discovery_service import discover_generic_catalog_urls
from backend.auto_queue_store import load_auto_queue_jobs, save_auto_queue_jobs
from backend.config import ConfigError
from backend.draft_builder import build_draft_from_bundle
from backend.wb_pipeline import PipelineValidationError, extract_nm_id
from backend.workflow_logger import append_workflow_history, append_workflow_log
from backend.workflow_service import (
    generate_image_set_with_fallback,
    generate_text_from_source_bundle,
    publish_prepared_draft_to_wb,
)
from backend.wb_api import WBRequestError
from backend.wb_source import WBSourceError, resolve_source_bundle


AUTO_QUEUE_MAX_ITEMS = 10
AUTO_QUEUE_FIXED_PRICE = 5000
AUTO_QUEUE_JOBS: dict[str, dict[str, Any]] = {}
AUTO_QUEUE_LOCK = threading.Lock()
AUTO_DISCOVERY_DEFAULT_CATEGORY = "both"
AUTO_QUEUE_STATE_LOADED = False


def start_auto_queue(
    urls: list[str],
    design_brief: str = "",
) -> dict[str, Any]:
    _ensure_auto_queue_state_loaded()
    normalized_urls = normalize_auto_queue_urls(urls)
    job = _build_auto_queue_job(normalized_urls, design_brief)
    with AUTO_QUEUE_LOCK:
        AUTO_QUEUE_JOBS[job["jobId"]] = job
        _persist_auto_queue_jobs_locked()

    worker = threading.Thread(
        target=_run_auto_queue_job,
        args=(job["jobId"],),
        daemon=True,
        name=f"auto-queue-{job['jobId']}",
    )
    worker.start()
    return get_auto_queue_job(job["jobId"]) or {}


def start_auto_discovery_queue(
    category: str = AUTO_DISCOVERY_DEFAULT_CATEGORY,
    limit: int = AUTO_QUEUE_MAX_ITEMS,
    design_brief: str = "",
) -> dict[str, Any]:
    _ensure_auto_queue_state_loaded()
    discovery = discover_generic_catalog_urls(
        category=category,
        limit=limit,
        excluded_nm_ids=collect_active_auto_queue_nm_ids(),
    )
    job = start_auto_queue(discovery["urls"], design_brief=design_brief)
    with AUTO_QUEUE_LOCK:
        if job.get("jobId") in AUTO_QUEUE_JOBS:
            AUTO_QUEUE_JOBS[job["jobId"]]["discovery"] = discovery
            _persist_auto_queue_jobs_locked()
    return get_auto_queue_job(job["jobId"]) or {}


def get_auto_queue_job(job_id: str) -> dict[str, Any] | None:
    _ensure_auto_queue_state_loaded()
    normalized_job_id = str(job_id).strip()
    if not normalized_job_id:
        return None
    with AUTO_QUEUE_LOCK:
        job = AUTO_QUEUE_JOBS.get(normalized_job_id)
        if not job:
            return None
        return copy.deepcopy(job)


def normalize_auto_queue_urls(urls: list[str]) -> list[str]:
    normalized = [str(item).strip() for item in urls if str(item).strip()]
    if not normalized:
        raise ValueError("Добавьте хотя бы одну ссылку WB для auto режима.")
    if len(normalized) > AUTO_QUEUE_MAX_ITEMS:
        raise ValueError(f"Auto режим принимает максимум {AUTO_QUEUE_MAX_ITEMS} ссылок за один запуск.")
    return normalized


def _build_auto_queue_job(urls: list[str], design_brief: str) -> dict[str, Any]:
    created_at = datetime.now(tz=timezone.utc).isoformat()
    job_id = f"auto-{datetime.now(tz=timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:8]}"
    return {
        "jobId": job_id,
        "mode": "auto",
        "status": "queued",
        "fixedPrice": AUTO_QUEUE_FIXED_PRICE,
        "designBrief": design_brief.strip(),
        "createdAt": created_at,
        "startedAt": None,
        "finishedAt": None,
        "totalCount": len(urls),
        "completedCount": 0,
        "successCount": 0,
        "failedCount": 0,
        "items": [
            {
                "index": index + 1,
                "url": url,
                "status": "queued",
                "stage": "queued",
                "message": "Ожидает обработки.",
                "vendorCode": None,
                "sourceNmId": None,
                "publishedNmId": None,
                "publishStatus": None,
                "textStatus": None,
                "imageStatus": None,
                "generatedMediaCount": 0,
                "fallbackMediaCount": 0,
                "startedAt": None,
                "finishedAt": None,
                "warnings": [],
                "errors": [],
            }
            for index, url in enumerate(urls)
        ],
    }


def _run_auto_queue_job(job_id: str) -> None:
    _update_job(
        job_id,
        lambda job: job.update(
            {
                "status": "running",
                "startedAt": datetime.now(tz=timezone.utc).isoformat(),
            }
        ),
    )
    append_workflow_log(
        {
            "workflow": "auto_queue",
            "jobId": job_id,
            "status": "running",
        }
    )

    job = get_auto_queue_job(job_id)
    if not job:
        return

    for item in job["items"]:
        _process_auto_queue_item(job_id, int(item["index"]))

    final_job = _finalize_auto_queue_job(job_id)
    append_workflow_log(
        {
            "workflow": "auto_queue",
            "jobId": job_id,
            "status": final_job.get("status"),
            "totalCount": final_job.get("totalCount"),
            "successCount": final_job.get("successCount"),
            "failedCount": final_job.get("failedCount"),
        }
    )
    append_workflow_history(
        {
            "workflow": "auto_queue",
            "jobId": final_job.get("jobId"),
            "input": ", ".join(item.get("url", "") for item in final_job.get("items", [])),
            "summary": (
                f"Auto очередь завершена: успешно {final_job.get('successCount', 0)} "
                f"из {final_job.get('totalCount', 0)}."
            ),
            "readyForUpload": False,
            "data": final_job,
        }
    )


def _process_auto_queue_item(job_id: str, item_index: int) -> None:
    item_position = item_index - 1
    item = _get_job_item(job_id, item_position)
    if not item:
        return

    raw_url = str(item.get("url", "")).strip()
    job_snapshot = get_auto_queue_job(job_id) or {}
    design_brief = str(job_snapshot.get("designBrief", "")).strip()
    _update_job_item(
        job_id,
        item_position,
        {
            "status": "running",
            "stage": "source",
            "message": "Читаю публичную карточку WB.",
            "startedAt": datetime.now(tz=timezone.utc).isoformat(),
        },
    )

    try:
        source_bundle = resolve_source_bundle(raw_url)
        draft_bundle = build_draft_from_bundle(
            source_bundle,
            {"price": AUTO_QUEUE_FIXED_PRICE},
        )
        _update_job_item(
            job_id,
            item_position,
            {
                "stage": "text",
                "message": "Генерирую название и описание.",
                "sourceNmId": source_bundle.get("nmId"),
                "vendorCode": ((draft_bundle.get("draft") or {}).get("vendorCode")),
            },
        )

        text_result = generate_text_from_source_bundle(source_bundle, fallback_to_local=True)
        _update_job_item(
            job_id,
            item_position,
            {
                "stage": "images",
                "message": "Генерирую 4 фото.",
                "textStatus": text_result.get("status"),
            },
        )

        image_result = generate_image_set_with_fallback(
            raw_url,
            design_brief,
            source_bundle["source"],
            fallback_to_source=True,
        )
        _update_job_item(
            job_id,
            item_position,
            {
                "stage": "publish",
                "message": "Отправляю карточку в WB.",
                "imageStatus": image_result.get("status"),
                "generatedMediaCount": int(image_result.get("generatedCount") or 0),
                "fallbackMediaCount": int(image_result.get("fallbackCount") or 0),
            },
        )

        result = publish_prepared_draft_to_wb(
            raw_url,
            draft_bundle,
            design_brief=design_brief,
            generated_image_payload=image_result,
            generated_text_payload=text_result,
        )
        publish = result.get("publish") or {}
        card = publish.get("card") or {}
        publish_status = str(publish.get("status", "failed")).strip() or "failed"
        final_status = publish_status if publish_status in {"published", "updated"} else "failed"
        _update_job_item(
            job_id,
            item_position,
            {
                "status": final_status,
                "stage": "done" if final_status in {"published", "updated"} else "failed",
                "message": publish.get("message") or "Auto обработка завершена.",
                "vendorCode": publish.get("vendorCode"),
                "publishedNmId": card.get("nmId"),
                "publishStatus": publish_status,
                "warnings": list(publish.get("warnings") or []),
                "errors": list(publish.get("blockers") or []) + list(publish.get("publishErrors") or []),
                "finishedAt": datetime.now(tz=timezone.utc).isoformat(),
            },
        )
    except (ValueError, WBSourceError, WBRequestError, ConfigError, AIRequestError) as exc:
        _update_job_item(
            job_id,
            item_position,
            {
                "status": "failed",
                "stage": "failed",
                "message": str(exc),
                "errors": [str(exc)],
                "finishedAt": datetime.now(tz=timezone.utc).isoformat(),
            },
        )


def _finalize_auto_queue_job(job_id: str) -> dict[str, Any]:
    def finalize(job: dict[str, Any]) -> None:
        items = list(job.get("items") or [])
        completed_count = sum(1 for item in items if item.get("status") in {"published", "updated", "failed"})
        success_count = sum(1 for item in items if item.get("status") in {"published", "updated"})
        failed_count = sum(1 for item in items if item.get("status") == "failed")
        if failed_count and success_count:
            status = "completed_with_errors"
        elif failed_count:
            status = "failed"
        else:
            status = "completed"
        job.update(
            {
                "status": status,
                "completedCount": completed_count,
                "successCount": success_count,
                "failedCount": failed_count,
                "finishedAt": datetime.now(tz=timezone.utc).isoformat(),
            }
        )

    _update_job(job_id, finalize)
    return get_auto_queue_job(job_id) or {}


def _get_job_item(job_id: str, item_position: int) -> dict[str, Any] | None:
    job = get_auto_queue_job(job_id)
    if not job:
        return None
    items = list(job.get("items") or [])
    if item_position < 0 or item_position >= len(items):
        return None
    return items[item_position]


def _update_job_item(job_id: str, item_position: int, patch: dict[str, Any]) -> None:
    def update(job: dict[str, Any]) -> None:
        items = list(job.get("items") or [])
        if item_position < 0 or item_position >= len(items):
            return
        items[item_position].update(patch)
        job["completedCount"] = sum(1 for item in items if item.get("status") in {"published", "updated", "failed"})
        job["successCount"] = sum(1 for item in items if item.get("status") in {"published", "updated"})
        job["failedCount"] = sum(1 for item in items if item.get("status") == "failed")

    _update_job(job_id, update)


def _update_job(job_id: str, mutator: Any) -> None:
    _ensure_auto_queue_state_loaded()
    with AUTO_QUEUE_LOCK:
        job = AUTO_QUEUE_JOBS.get(job_id)
        if not job:
            return
        mutator(job)
        _persist_auto_queue_jobs_locked()


def collect_active_auto_queue_nm_ids() -> set[int]:
    _ensure_auto_queue_state_loaded()
    seen: set[int] = set()
    with AUTO_QUEUE_LOCK:
        jobs = list(AUTO_QUEUE_JOBS.values())
    for job in jobs:
        for item in list(job.get("items") or []):
            _add_item_nm_id(seen, item)
    return seen


def _add_item_nm_id(target: set[int], item: dict[str, Any]) -> None:
    try:
        if item.get("sourceNmId") is not None:
            target.add(int(item.get("sourceNmId")))
            return
    except (TypeError, ValueError):
        pass

    raw_url = str(item.get("url", "")).strip()
    if not raw_url:
        return
    try:
        nm_id, _normalized_url, _resolver = extract_nm_id(raw_url)
    except (PipelineValidationError, ValueError):
        return
    target.add(int(nm_id))


def _ensure_auto_queue_state_loaded() -> None:
    global AUTO_QUEUE_STATE_LOADED
    if AUTO_QUEUE_STATE_LOADED:
        return
    with AUTO_QUEUE_LOCK:
        if AUTO_QUEUE_STATE_LOADED:
            return
        loaded_jobs = load_auto_queue_jobs()
        AUTO_QUEUE_JOBS.clear()
        AUTO_QUEUE_JOBS.update(_normalize_loaded_jobs(loaded_jobs))
        AUTO_QUEUE_STATE_LOADED = True


def _normalize_loaded_jobs(jobs: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    normalized: dict[str, dict[str, Any]] = {}
    now = datetime.now(tz=timezone.utc).isoformat()
    for job_id, job in jobs.items():
        restored = copy.deepcopy(job)
        if restored.get("status") in {"queued", "running"}:
            restored["status"] = "interrupted"
            restored["finishedAt"] = restored.get("finishedAt") or now
        items = list(restored.get("items") or [])
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("status") in {"queued", "running"}:
                item["status"] = "interrupted"
                item["stage"] = "interrupted"
                item["message"] = "Сервер был перезапущен. Элемент очереди остановлен и сохранен."
                item["finishedAt"] = item.get("finishedAt") or now
        restored["completedCount"] = sum(
            1 for item in items if item.get("status") in {"published", "updated", "failed", "interrupted"}
        )
        restored["successCount"] = sum(1 for item in items if item.get("status") in {"published", "updated"})
        restored["failedCount"] = sum(1 for item in items if item.get("status") in {"failed", "interrupted"})
        normalized[job_id] = restored
    return normalized


def _persist_auto_queue_jobs_locked() -> None:
    save_auto_queue_jobs(copy.deepcopy(AUTO_QUEUE_JOBS))
