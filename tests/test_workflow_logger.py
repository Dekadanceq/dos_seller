from pathlib import Path
import tempfile
import unittest

from backend import workflow_logger


class WorkflowLoggerTests(unittest.TestCase):
    def test_history_list_is_compact_but_detail_is_preserved(self) -> None:
        original_output_dir = workflow_logger.OUTPUT_DIR
        original_log_path = workflow_logger.WORKFLOW_LOG_PATH
        original_history_path = workflow_logger.WORKFLOW_HISTORY_PATH

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_root = Path(tmp_dir)
            workflow_logger.OUTPUT_DIR = temp_root
            workflow_logger.WORKFLOW_LOG_PATH = temp_root / "workflow_runs.jsonl"
            workflow_logger.WORKFLOW_HISTORY_PATH = temp_root / "workflow_history.jsonl"
            try:
                workflow_logger.append_workflow_history(
                    {
                        "workflow": "autorun",
                        "input": "https://example.com/item",
                        "nmId": 123,
                        "normalizedUrl": "https://example.com/item",
                        "resolver": "catalog-path",
                        "sellerName": "MiraCYL",
                        "brand": "без бренда",
                        "characteristicsText": "Цвет: черный",
                        "designBrief": "dark layout",
                        "photoIndex": 1,
                        "summary": "Готово",
                        "readyForUpload": False,
                        "textStatus": "generated",
                        "textModel": "gemini-2.5-flash",
                        "imageStatus": "generated",
                        "imageModel": "gemini-image",
                        "data": {
                            "generatedText": {"status": "generated", "model": "gemini-2.5-flash"},
                            "generatedImage": {"status": "generated", "model": "gemini-image", "data": "abc"},
                        },
                    }
                )

                compact_items = workflow_logger.read_recent_workflow_history()
                full_items = workflow_logger.read_recent_workflow_history(include_data=True)
                self.assertEqual(len(compact_items), 1)
                self.assertEqual(compact_items[0]["textStatus"], "generated")
                self.assertNotIn("data", compact_items[0])

                saved_at = full_items[0]["savedAt"]
                detailed_item = workflow_logger.read_workflow_history_item(saved_at)
                self.assertIsNotNone(detailed_item)
                self.assertEqual(detailed_item["data"]["generatedImage"]["data"], "abc")
            finally:
                workflow_logger.OUTPUT_DIR = original_output_dir
                workflow_logger.WORKFLOW_LOG_PATH = original_log_path
                workflow_logger.WORKFLOW_HISTORY_PATH = original_history_path

    def test_find_recent_published_nm_id_reads_latest_publish_log(self) -> None:
        original_output_dir = workflow_logger.OUTPUT_DIR
        original_log_path = workflow_logger.WORKFLOW_LOG_PATH
        original_history_path = workflow_logger.WORKFLOW_HISTORY_PATH

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_root = Path(tmp_dir)
            workflow_logger.OUTPUT_DIR = temp_root
            workflow_logger.WORKFLOW_LOG_PATH = temp_root / "workflow_runs.jsonl"
            workflow_logger.WORKFLOW_HISTORY_PATH = temp_root / "workflow_history.jsonl"
            try:
                workflow_logger.append_workflow_log(
                    {
                        "workflow": "wb_publish",
                        "vendorCode": "IZB-WB-1",
                        "publishedNmId": 111,
                    }
                )
                workflow_logger.append_workflow_log(
                    {
                        "workflow": "wb_publish",
                        "vendorCode": "IZB-WB-1",
                        "publishedNmId": 222,
                    }
                )

                self.assertEqual(workflow_logger.find_recent_published_nm_id("IZB-WB-1"), 222)
            finally:
                workflow_logger.OUTPUT_DIR = original_output_dir
                workflow_logger.WORKFLOW_LOG_PATH = original_log_path
                workflow_logger.WORKFLOW_HISTORY_PATH = original_history_path

    def test_collect_seen_catalog_nm_ids_reads_logs_and_history(self) -> None:
        original_output_dir = workflow_logger.OUTPUT_DIR
        original_log_path = workflow_logger.WORKFLOW_LOG_PATH
        original_history_path = workflow_logger.WORKFLOW_HISTORY_PATH

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_root = Path(tmp_dir)
            workflow_logger.OUTPUT_DIR = temp_root
            workflow_logger.WORKFLOW_LOG_PATH = temp_root / "workflow_runs.jsonl"
            workflow_logger.WORKFLOW_HISTORY_PATH = temp_root / "workflow_history.jsonl"
            try:
                workflow_logger.append_workflow_log(
                    {
                        "workflow": "wb_publish",
                        "input": "https://global.wildberries.ru/catalog/221973010/detail.aspx",
                        "nmId": 221973010,
                    }
                )
                workflow_logger.append_workflow_history(
                    {
                        "workflow": "auto_queue",
                        "input": "https://global.wildberries.ru/catalog/311133623/detail.aspx",
                        "data": {
                            "items": [
                                {
                                    "url": "https://global.wildberries.ru/catalog/744340797/detail.aspx",
                                    "sourceNmId": 744340797,
                                }
                            ]
                        },
                    }
                )

                seen = workflow_logger.collect_seen_catalog_nm_ids()
                self.assertEqual(seen, {221973010, 311133623, 744340797})
            finally:
                workflow_logger.OUTPUT_DIR = original_output_dir
                workflow_logger.WORKFLOW_LOG_PATH = original_log_path
                workflow_logger.WORKFLOW_HISTORY_PATH = original_history_path


if __name__ == "__main__":
    unittest.main()
