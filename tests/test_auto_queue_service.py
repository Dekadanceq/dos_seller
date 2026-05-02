import unittest
from unittest.mock import patch

import backend.auto_queue_service as auto_queue_service
from backend.auto_queue_service import (
    AUTO_QUEUE_FIXED_PRICE,
    AUTO_QUEUE_JOBS,
    normalize_auto_queue_urls,
    _build_auto_queue_job,
    _run_auto_queue_job,
    start_auto_discovery_queue,
)


class AutoQueueServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        AUTO_QUEUE_JOBS.clear()
        auto_queue_service.AUTO_QUEUE_STATE_LOADED = True

    def test_normalize_auto_queue_urls_requires_non_empty_input(self) -> None:
        with self.assertRaisesRegex(ValueError, "хотя бы одну ссылку"):
            normalize_auto_queue_urls([])

    def test_normalize_auto_queue_urls_limits_queue_to_ten_items(self) -> None:
        with self.assertRaisesRegex(ValueError, "максимум 10 ссылок"):
            normalize_auto_queue_urls([f"https://example.com/{index}" for index in range(11)])

    @patch("backend.auto_queue_service.load_auto_queue_jobs")
    def test_get_auto_queue_job_restores_interrupted_state_from_store(self, mocked_load_auto_queue_jobs) -> None:
        AUTO_QUEUE_JOBS.clear()
        auto_queue_service.AUTO_QUEUE_STATE_LOADED = False
        mocked_load_auto_queue_jobs.return_value = {
            "auto-restore": {
                "jobId": "auto-restore",
                "status": "running",
                "items": [
                    {
                        "url": "https://global.wildberries.ru/catalog/221973010/detail.aspx",
                        "status": "running",
                        "stage": "publish",
                    }
                ],
            }
        }

        restored = auto_queue_service.get_auto_queue_job("auto-restore")

        self.assertEqual(restored["status"], "interrupted")
        self.assertEqual(restored["items"][0]["status"], "interrupted")
        self.assertEqual(restored["items"][0]["stage"], "interrupted")

    @patch("backend.auto_queue_service.append_workflow_history")
    @patch("backend.auto_queue_service.append_workflow_log")
    @patch("backend.auto_queue_service.publish_prepared_draft_to_wb")
    @patch("backend.auto_queue_service.generate_image_set_with_fallback")
    @patch("backend.auto_queue_service.generate_text_from_source_bundle")
    @patch("backend.auto_queue_service.build_draft_from_bundle")
    @patch("backend.auto_queue_service.resolve_source_bundle")
    def test_run_auto_queue_job_processes_item_and_uses_fixed_price(
        self,
        mocked_resolve_source_bundle,
        mocked_build_draft,
        mocked_generate_text,
        mocked_generate_images,
        mocked_publish,
        _mocked_log,
        _mocked_history,
    ) -> None:
        mocked_resolve_source_bundle.return_value = {
            "nmId": 221973010,
            "source": {"nmId": 221973010, "photos": [f"https://example.com/{index}.webp" for index in range(1, 5)]},
        }
        mocked_build_draft.return_value = {
            "source": {"nmId": 221973010, "photos": [f"https://example.com/{index}.webp" for index in range(1, 5)]},
            "draft": {"vendorCode": "IZB-WB-221973010"},
        }
        mocked_generate_text.return_value = {
            "status": "generated",
            "model": "gemini-2.5-flash",
            "title": "Заголовок",
            "description": "Описание",
        }
        mocked_generate_images.return_value = {
            "status": "generated",
            "model": "gemini-3.1-flash-image-preview",
            "generatedCount": 4,
            "fallbackCount": 0,
            "items": [],
        }
        mocked_publish.return_value = {
            "publish": {
                "status": "published",
                "message": "Карточка создана.",
                "vendorCode": "IZB-WB-221973010",
                "card": {"nmId": 955750931},
                "warnings": [],
                "blockers": [],
                "publishErrors": [],
            }
        }

        job = _build_auto_queue_job(
            ["https://global.wildberries.ru/catalog/221973010/detail.aspx"],
            "brief",
        )
        AUTO_QUEUE_JOBS[job["jobId"]] = job

        _run_auto_queue_job(job["jobId"])

        saved = AUTO_QUEUE_JOBS[job["jobId"]]
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["successCount"], 1)
        self.assertEqual(saved["failedCount"], 0)
        self.assertEqual(saved["items"][0]["status"], "published")
        self.assertEqual(saved["items"][0]["publishedNmId"], 955750931)
        mocked_build_draft.assert_called_once_with(
            mocked_resolve_source_bundle.return_value,
            {"price": AUTO_QUEUE_FIXED_PRICE},
        )
        mocked_publish.assert_called_once_with(
            "https://global.wildberries.ru/catalog/221973010/detail.aspx",
            mocked_build_draft.return_value,
            design_brief="brief",
            generated_image_payload=mocked_generate_images.return_value,
            generated_text_payload=mocked_generate_text.return_value,
        )

    @patch("backend.auto_queue_service.discover_generic_catalog_urls")
    @patch("backend.auto_queue_service.collect_active_auto_queue_nm_ids")
    @patch("backend.auto_queue_service.start_auto_queue")
    def test_start_auto_discovery_queue_starts_queue_with_discovered_urls(
        self,
        mocked_start_auto_queue,
        mocked_collect_active_auto_queue_nm_ids,
        mocked_discover,
    ) -> None:
        mocked_collect_active_auto_queue_nm_ids.return_value = {99}
        mocked_discover.return_value = {
            "category": "both",
            "count": 2,
            "urls": [
                "https://global.wildberries.ru/catalog/11/detail.aspx",
                "https://global.wildberries.ru/catalog/21/detail.aspx",
            ],
        }
        mocked_start_auto_queue.return_value = {"jobId": "auto-1"}
        AUTO_QUEUE_JOBS["auto-1"] = {"jobId": "auto-1"}

        result = start_auto_discovery_queue(category="both", limit=2, design_brief="brief")

        mocked_discover.assert_called_once_with(category="both", limit=2, excluded_nm_ids={99})
        mocked_start_auto_queue.assert_called_once_with(
            [
                "https://global.wildberries.ru/catalog/11/detail.aspx",
                "https://global.wildberries.ru/catalog/21/detail.aspx",
            ],
            design_brief="brief",
        )
        self.assertIn("discovery", result)


if __name__ == "__main__":
    unittest.main()
