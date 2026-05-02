from __future__ import annotations

from datetime import datetime, timezone
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.kaspi_attach_log import collect_processed_master_skus, write_kaspi_attach_skip_report
from backend.kaspi_attach_rules import KaspiFilterRules, build_kaspi_filter_signature


class KaspiAttachLogTests(unittest.TestCase):
    def test_collect_processed_master_skus_reads_terminal_statuses(self) -> None:
        records = [
            {"workflow": "kaspi_attach", "status": "attached", "masterSku": "1001"},
            {"workflow": "kaspi_attach", "status": "filtered_out", "masterSku": "1002"},
            {"workflow": "kaspi_attach", "status": "error", "masterSku": "1003"},
            {
                "workflow": "kaspi_attach",
                "results": [
                    {"status": "skipped_restricted", "masterSku": "1004"},
                    {"status": "eligible", "masterSku": "1005"},
                ],
            },
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "kaspi_attach_runs.jsonl"
            log_path.write_text(
                "\n".join(json.dumps(record, ensure_ascii=False) for record in records),
                encoding="utf-8",
            )
            with patch("backend.kaspi_attach_log.KASPI_ATTACH_LOG_PATH", log_path):
                self.assertEqual(
                    collect_processed_master_skus(),
                    {"1001", "1002", "1003", "1004"},
                )

    def test_collect_processed_master_skus_ignores_stale_filter_color_and_proof_false_negatives(self) -> None:
        records = [
            {
                "workflow": "kaspi_attach",
                "status": "filtered_out",
                "masterSku": "2001",
                "reasons": ["gold_color_not_allowed"],
            },
            {
                "workflow": "kaspi_attach",
                "status": "filtered_out",
                "masterSku": "2002",
                "reasons": ["proof_not_585"],
            },
            {
                "workflow": "kaspi_attach",
                "status": "filtered_out",
                "masterSku": "2003",
                "reasons": ["gold_color_not_allowed"],
                "evaluationVersion": "seller-search-v2",
            },
            {
                "workflow": "kaspi_attach",
                "status": "filtered_out",
                "masterSku": "2004",
                "reasons": ["weight_below_min"],
            },
            {
                "workflow": "kaspi_attach",
                "status": "filtered_out",
                "masterSku": "2005",
                "reasons": ["gold_color_not_allowed", "weight_below_min"],
            },
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "kaspi_attach_runs.jsonl"
            log_path.write_text(
                "\n".join(json.dumps(record, ensure_ascii=False) for record in records),
                encoding="utf-8",
            )
            with patch("backend.kaspi_attach_log.KASPI_ATTACH_LOG_PATH", log_path):
                self.assertEqual(
                    collect_processed_master_skus(),
                    {"2003", "2004", "2005"},
                )

    def test_collect_processed_master_skus_scopes_filtered_out_by_current_rules(self) -> None:
        bracelet_rules = KaspiFilterRules()
        chain_rules = KaspiFilterRules(
            search_query="цепь золотая",
            min_weight_grams=3.0,
            required_product_terms=("цеп",),
            allowed_insert_markers=(),
        )
        records = [
            {
                "workflow": "kaspi_attach",
                "status": "filtered_out",
                "masterSku": "3001",
                "filterSignature": build_kaspi_filter_signature(chain_rules),
                "evaluationVersion": "seller-search-v2",
                "reasons": ["weight_below_min"],
            },
            {
                "workflow": "kaspi_attach",
                "status": "filtered_out",
                "masterSku": "3002",
                "filterSignature": build_kaspi_filter_signature(bracelet_rules),
                "evaluationVersion": "seller-search-v2",
                "reasons": ["weight_below_min"],
            },
            {
                "workflow": "kaspi_attach",
                "status": "skipped_processed",
                "masterSku": "3003",
            },
            {
                "workflow": "kaspi_attach",
                "status": "attached",
                "masterSku": "3004",
            },
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "kaspi_attach_runs.jsonl"
            log_path.write_text(
                "\n".join(json.dumps(record, ensure_ascii=False) for record in records),
                encoding="utf-8",
            )
            with patch("backend.kaspi_attach_log.KASPI_ATTACH_LOG_PATH", log_path):
                self.assertEqual(
                    collect_processed_master_skus(bracelet_rules),
                    {"3002", "3004"},
                )

    def test_write_kaspi_attach_skip_report_creates_json_file(self) -> None:
        payload = {"counts": {"filteredOut": 1}, "items": {"filteredOut": [{"masterSku": "1002"}]}}
        started_at = datetime(2026, 4, 13, 21, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp_dir:
            report_dir = Path(temp_dir) / "kaspi_attach_reports"
            with patch("backend.kaspi_attach_log.KASPI_ATTACH_REPORT_DIR", report_dir):
                report_path = write_kaspi_attach_skip_report(started_at, payload)

            saved_payload = json.loads(Path(report_path).read_text(encoding="utf-8"))
            self.assertEqual(saved_payload, payload)
            self.assertIn("kaspi_attach_skip_report_20260413_210000.json", report_path)


if __name__ == "__main__":
    unittest.main()
