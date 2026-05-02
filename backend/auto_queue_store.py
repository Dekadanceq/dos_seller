from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from backend.workflow_logger import OUTPUT_DIR


AUTO_QUEUE_STATE_PATH = OUTPUT_DIR / "auto_queue_state.json"


def save_auto_queue_jobs(jobs: dict[str, dict[str, Any]]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "savedAt": datetime.now(tz=timezone.utc).isoformat(),
        "jobs": jobs,
    }
    AUTO_QUEUE_STATE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_auto_queue_jobs() -> dict[str, dict[str, Any]]:
    if not AUTO_QUEUE_STATE_PATH.exists():
        return {}
    try:
        payload = json.loads(AUTO_QUEUE_STATE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    jobs = payload.get("jobs") or {}
    if not isinstance(jobs, dict):
        return {}
    return {
        str(job_id): job
        for job_id, job in jobs.items()
        if isinstance(job_id, str) and isinstance(job, dict)
    }
