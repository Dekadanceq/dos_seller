from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from backend.kaspi_attach_rules import KaspiFilterRules, build_kaspi_filter_signature
from backend.workflow_logger import OUTPUT_DIR


KASPI_ATTACH_LOG_PATH = OUTPUT_DIR / "kaspi_attach_runs.jsonl"
KASPI_ATTACH_REPORT_DIR = OUTPUT_DIR / "kaspi_attach_reports"
CURRENT_KASPI_FILTER_EVALUATION_VERSION = "seller-search-v2"
REPROCESSABLE_STALE_FILTER_REASONS = {
    "gold_color_not_allowed",
    "proof_not_585",
}
PROCESSED_KASPI_ATTACH_STATUSES = {
    "attached",
    "error",
    "filtered_out",
    "skipped_restricted",
}


def append_kaspi_attach_log(entry: dict[str, Any]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"loggedAt": datetime.now(tz=timezone.utc).isoformat(), **entry}
    with KASPI_ATTACH_LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def write_kaspi_attach_skip_report(
    started_at: datetime,
    report_payload: dict[str, Any],
) -> str:
    KASPI_ATTACH_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"kaspi_attach_skip_report_{started_at.strftime('%Y%m%d_%H%M%S')}.json"
    report_path = KASPI_ATTACH_REPORT_DIR / filename
    report_path.write_text(
        json.dumps(report_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(report_path)


def collect_processed_master_skus(rules: KaspiFilterRules | None = None) -> set[str]:
    processed: set[str] = set()
    filter_signature = build_kaspi_filter_signature(rules) if rules is not None else None
    if not KASPI_ATTACH_LOG_PATH.exists():
        return processed

    for line in KASPI_ATTACH_LOG_PATH.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        _collect_processed_master_skus_from_record(record, processed, filter_signature)
    return processed


def _collect_processed_master_skus_from_record(
    record: dict[str, Any],
    target: set[str],
    filter_signature: str | None,
) -> None:
    if record.get("workflow") != "kaspi_attach":
        return

    _collect_processed_master_sku(record, target, filter_signature)
    results = record.get("results") or []
    if isinstance(results, list):
        for item in results:
            if not isinstance(item, dict):
                continue
            _collect_processed_master_sku(item, target, filter_signature)


def _collect_processed_master_sku(
    record: dict[str, Any],
    target: set[str],
    filter_signature: str | None,
) -> None:
    status = str(record.get("status") or "").strip().lower()
    if status not in PROCESSED_KASPI_ATTACH_STATUSES:
        return
    if _is_stale_reprocessable_filtered_out(record):
        return
    if not _is_authoritative_processed_record(record, filter_signature):
        return

    master_sku = str(record.get("masterSku") or "").strip()
    if master_sku:
        target.add(master_sku)


def _is_authoritative_processed_record(record: dict[str, Any], filter_signature: str | None) -> bool:
    status = str(record.get("status") or "").strip().lower()
    if status in {"attached", "error", "skipped_restricted"}:
        return True
    if status != "filtered_out":
        return False
    if filter_signature is None:
        return True
    return str(record.get("filterSignature") or "").strip() == filter_signature


def _is_stale_reprocessable_filtered_out(record: dict[str, Any]) -> bool:
    status = str(record.get("status") or "").strip().lower()
    if status != "filtered_out":
        return False

    evaluation_version = str(record.get("evaluationVersion") or "").strip()
    if evaluation_version:
        return False

    reasons = record.get("reasons") or []
    if not isinstance(reasons, list) or not reasons:
        return False
    normalized_reasons = {str(reason or "").strip() for reason in reasons if str(reason or "").strip()}
    if not normalized_reasons:
        return False
    return normalized_reasons.issubset(REPROCESSABLE_STALE_FILTER_REASONS)
