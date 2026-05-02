import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from urllib.parse import quote
from unittest.mock import patch

from backend.server import AppHandler


class ServerRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def post_json(self, path: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            body = json.loads(response.read().decode("utf-8"))
            return response.status, body

    def post_binary(self, path: str, payload: dict[str, object]) -> tuple[int, bytes, str, str]:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return (
                response.status,
                response.read(),
                response.headers.get("Content-Type", ""),
                response.headers.get("Content-Disposition", ""),
            )

    def get_json(self, path: str) -> tuple[int, dict[str, object]]:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            body = json.loads(response.read().decode("utf-8"))
            return response.status, body

    def get_binary(self, path: str) -> tuple[int, bytes, str]:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return (
                response.status,
                response.read(),
                response.headers.get("Content-Type", ""),
            )

    @patch("backend.server.publish_draft_to_wb")
    def test_publish_route_exists(self, mocked_publish_draft_to_wb) -> None:
        mocked_publish_draft_to_wb.return_value = {
            "publish": {
                "status": "blocked",
                "message": "Черновик еще не готов к публикации в WB.",
            }
        }

        status, payload = self.post_json(
            "/api/wb/publish",
            {
                "url": "https://global.wildberries.ru/catalog/221973010/detail.aspx",
                "generatedText": {
                    "title": "Новый заголовок",
                    "description": "Новое описание",
                },
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["publish"]["status"], "blocked")
        mocked_publish_draft_to_wb.assert_called_once_with(
            "https://global.wildberries.ru/catalog/221973010/detail.aspx",
            overrides_payload=None,
            characteristics_text="",
            design_brief="",
            generated_image_payload=None,
            generated_text_payload={
                "title": "Новый заголовок",
                "description": "Новое описание",
            },
        )

    @patch("backend.server.start_auto_queue")
    def test_auto_queue_start_route_exists(self, mocked_start_auto_queue) -> None:
        mocked_start_auto_queue.return_value = {
            "jobId": "auto-1",
            "status": "queued",
            "totalCount": 2,
            "items": [],
        }

        status, payload = self.post_json(
            "/api/workflow/auto-queue/start",
            {
                "urls": [
                    "https://global.wildberries.ru/catalog/221973010/detail.aspx",
                    "https://global.wildberries.ru/catalog/311133623/detail.aspx",
                ],
                "designBrief": "new brief",
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["jobId"], "auto-1")
        mocked_start_auto_queue.assert_called_once_with(
            [
                "https://global.wildberries.ru/catalog/221973010/detail.aspx",
                "https://global.wildberries.ru/catalog/311133623/detail.aspx",
            ],
            design_brief="new brief",
        )

    @patch("backend.server.generate_design_collage")
    def test_design_collage_generate_route_exists(self, mocked_generate_design_collage) -> None:
        mocked_generate_design_collage.return_value = {
            "status": "generated",
            "imageUrl": "/api/design-collage/file/collage.png",
            "sourceFiles": [{"name": "photo.png"}],
        }
        source_files = [{"name": "photo.png", "mimeType": "image/png", "data": "ZmFrZQ=="}]

        status, payload = self.post_json(
            "/api/design-collage/generate",
            {
                "productName": "BMX",
                "designBrief": "светлый стиль",
                "files": source_files,
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "generated")
        mocked_generate_design_collage.assert_called_once_with(
            source_files,
            product_name="BMX",
            design_brief="светлый стиль",
        )

    @patch("backend.server.get_design_collage_file")
    def test_design_collage_file_route_exists(self, mocked_get_design_collage_file) -> None:
        mocked_get_design_collage_file.return_value = (b"png", "image/png", "collage.png")

        request = urllib.request.Request(
            f"{self.base_url}/api/design-collage/file/collage.png?download=1",
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            status = response.status
            payload = response.read()
            content_type = response.headers.get("Content-Type", "")
            content_disposition = response.headers.get("Content-Disposition", "")

        self.assertEqual(status, 200)
        self.assertEqual(payload, b"png")
        self.assertEqual(content_type, "image/png")
        self.assertEqual(content_disposition, 'attachment; filename="collage.png"')
        mocked_get_design_collage_file.assert_called_once_with("collage.png")

    @patch("backend.server.get_auto_queue_job")
    def test_auto_queue_status_route_exists(self, mocked_get_auto_queue_job) -> None:
        mocked_get_auto_queue_job.return_value = {
            "jobId": "auto-1",
            "status": "running",
            "items": [],
        }

        status, payload = self.post_json(
            "/api/workflow/auto-queue/status",
            {"jobId": "auto-1"},
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "running")
        mocked_get_auto_queue_job.assert_called_once_with("auto-1")

    @patch("backend.server.start_auto_discovery_queue")
    def test_auto_discovery_start_route_exists(self, mocked_start_auto_discovery_queue) -> None:
        mocked_start_auto_discovery_queue.return_value = {
            "jobId": "auto-2",
            "status": "running",
            "discovery": {"count": 3, "urls": []},
        }

        status, payload = self.post_json(
            "/api/workflow/auto-discovery/start",
            {
                "category": "headphones",
                "limit": 3,
                "designBrief": "brief",
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["jobId"], "auto-2")
        mocked_start_auto_discovery_queue.assert_called_once_with(
            category="headphones",
            limit=3,
            design_brief="brief",
        )

    @patch("backend.server.list_kaspi_waybill_orders")
    def test_kaspi_waybill_orders_route_exists(self, mocked_list_orders) -> None:
        mocked_list_orders.return_value = {
            "stage": "packaging",
            "stageLabel": "Упаковка",
            "cityQuery": "Алматы",
            "orderQuery": "1001",
            "productQuery": "браслет",
            "counts": {"packaging": 2, "transfer": 1, "delivered": 0},
            "items": [{"orderId": "order-1"}],
        }

        status, payload = self.post_json(
            "/api/kaspi/waybills/orders",
            {
                "stage": "packaging",
                "cityQuery": "Алматы",
                "orderQuery": "1001",
                "productQuery": "браслет",
                "includeProducts": False,
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["stage"], "packaging")
        self.assertEqual(payload["items"][0]["orderId"], "order-1")
        mocked_list_orders.assert_called_once_with(
            stage="packaging",
            city_query="Алматы",
            order_query="1001",
            product_query="браслет",
            include_products=False,
        )

    @patch("backend.server.form_kaspi_waybills")
    def test_kaspi_waybill_form_route_exists(self, mocked_form_waybills) -> None:
        mocked_form_waybills.return_value = {
            "requestedCount": 1,
            "assembledCount": 1,
            "results": [{"orderId": "order-1", "status": "assembled"}],
        }

        status, payload = self.post_json(
            "/api/kaspi/waybills/form",
            {
                "orderUpdates": [{"orderId": "order-1", "numberOfSpace": 2}],
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["assembledCount"], 1)
        mocked_form_waybills.assert_called_once_with(
            [{"orderId": "order-1", "numberOfSpace": 2}]
        )

    @patch("backend.server.download_kaspi_waybill_pdf")
    def test_kaspi_waybill_file_route_exists(self, mocked_download_waybill) -> None:
        mocked_download_waybill.return_value = (b"%PDF-1.4", "waybill.pdf")
        encoded_url = quote("https://kaspi.kz/waybill/test.pdf", safe="")

        status, payload, content_type = self.get_binary(
            f"/api/kaspi/waybills/file?url={encoded_url}"
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload, b"%PDF-1.4")
        self.assertEqual(content_type, "application/pdf")
        mocked_download_waybill.assert_called_once_with(
            "https://kaspi.kz/waybill/test.pdf"
        )

    @patch("backend.server.merge_kaspi_waybill_pdfs")
    def test_kaspi_waybill_merge_route_returns_pdf(self, mocked_merge_waybills) -> None:
        mocked_merge_waybills.return_value = (b"%PDF-merged", "kaspi-waybills.pdf")

        status, payload, content_type, content_disposition = self.post_binary(
            "/api/kaspi/waybills/merge",
            {"waybillUrls": ["https://kaspi.kz/waybill/test.pdf"]},
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload, b"%PDF-merged")
        self.assertEqual(content_type, "application/pdf")
        self.assertEqual(content_disposition, 'inline; filename="kaspi-waybills.pdf"')
        mocked_merge_waybills.assert_called_once_with(["https://kaspi.kz/waybill/test.pdf"])

    @patch("backend.server.list_kaspi_pricing_products")
    def test_kaspi_pricing_state_route_exists(self, mocked_list_products) -> None:
        mocked_list_products.return_value = {
            "counts": {"total": 1, "visible": 1, "enabled": 1, "withCardUrl": 1, "groups": 1},
            "items": [{"sku": "sku-1"}],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/state",
            {
                "groupQuery": "велосипеды",
                "searchQuery": "sku-1",
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["sku"], "sku-1")
        mocked_list_products.assert_called_once_with(
            group_query="велосипеды",
            search_query="sku-1",
        )

    @patch("backend.server.import_kaspi_pricing_catalog")
    def test_kaspi_pricing_import_route_exists(self, mocked_import_catalog) -> None:
        mocked_import_catalog.return_value = {
            "counts": {"total": 2, "visible": 2, "enabled": 0, "withCardUrl": 0, "groups": 0},
            "items": [{"sku": "sku-1"}, {"sku": "sku-2"}],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/import",
            {"xmlText": "<kaspi_catalog></kaspi_catalog>"},
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["counts"]["total"], 2)
        mocked_import_catalog.assert_called_once_with("<kaspi_catalog></kaspi_catalog>")

    @patch("backend.server.save_kaspi_pricing_products")
    def test_kaspi_pricing_save_route_exists(self, mocked_save_products) -> None:
        mocked_save_products.return_value = {
            "savedCount": 1,
            "items": [{"sku": "sku-1", "group": "велосипеды"}],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/save",
            {
                "items": [
                    {
                        "sku": "sku-1",
                        "group": "велосипеды",
                        "enabled": True,
                        "minPrice": 1000,
                        "maxPrice": 2000,
                        "step": 100,
                        "publicCardUrl": "https://kaspi.kz/shop/p/test-1/",
                    }
                ],
                "groupQuery": "велосипеды",
                "searchQuery": "sku-1",
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["savedCount"], 1)
        mocked_save_products.assert_called_once_with(
            [
                {
                    "sku": "sku-1",
                    "group": "велосипеды",
                    "enabled": True,
                    "minPrice": 1000,
                    "maxPrice": 2000,
                    "step": 100,
                    "publicCardUrl": "https://kaspi.kz/shop/p/test-1/",
                }
            ],
            group_query="велосипеды",
            search_query="sku-1",
        )

    @patch("backend.server.assign_kaspi_pricing_group")
    def test_kaspi_pricing_group_assign_route_exists(self, mocked_assign_group) -> None:
        mocked_assign_group.return_value = {
            "assignedCount": 2,
            "missingSkus": ["sku-x"],
            "items": [{"sku": "sku-1", "group": "новая группа"}],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/group-assign",
            {
                "groupName": "новая группа",
                "skuText": "sku-1\nsku-2\nsku-x",
                "groupQuery": "новая группа",
                "searchQuery": "",
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["assignedCount"], 2)
        mocked_assign_group.assert_called_once_with(
            "новая группа",
            "sku-1\nsku-2\nsku-x",
            group_query="новая группа",
            search_query="",
        )

    @patch("backend.server.apply_kaspi_pricing_bulk_rules")
    def test_kaspi_pricing_bulk_rules_route_exists(self, mocked_bulk_rules) -> None:
        mocked_bulk_rules.return_value = {
            "updatedCount": 3,
            "items": [{"sku": "sku-1", "enabled": True, "step": 1}],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/bulk-rules",
            {
                "groupQuery": "вело1",
                "searchQuery": "",
                "enabled": True,
                "minPrice": 1000,
                "maxPrice": 2000,
                "step": 1,
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["updatedCount"], 3)
        mocked_bulk_rules.assert_called_once_with(
            group_query="вело1",
            search_query="",
            enabled=True,
            min_price=1000,
            max_price=2000,
            step=1,
        )

    @patch("backend.server.refresh_kaspi_pricing_market_snapshot")
    def test_kaspi_pricing_reprice_route_exists(self, mocked_reprice) -> None:
        mocked_reprice.return_value = {
            "checkedCount": 1,
            "changedCount": 1,
            "items": [{"sku": "sku-1", "suggestedPrice": 1500}],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/reprice",
            {
                "groupQuery": "велосипеды",
                "searchQuery": "sku-1",
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["changedCount"], 1)
        mocked_reprice.assert_called_once_with(
            group_query="велосипеды",
            search_query="sku-1",
        )

    @patch("backend.server.build_kaspi_pricing_feed")
    def test_kaspi_pricing_feed_build_route_exists(self, mocked_build_feed) -> None:
        mocked_build_feed.return_value = {
            "generatedAt": "2026-04-20T10:00:00+00:00",
            "itemCount": 10,
            "feedUrl": "/api/kaspi/pricing/feed.xml",
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/feed/build",
            {},
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["itemCount"], 10)
        mocked_build_feed.assert_called_once_with()

    @patch("backend.server.get_kaspi_pricing_feed_bytes")
    def test_kaspi_pricing_feed_route_exists(self, mocked_feed_bytes) -> None:
        mocked_feed_bytes.return_value = b"<?xml version='1.0'?>"

        status, payload, content_type = self.get_binary("/api/kaspi/pricing/feed.xml")

        self.assertEqual(status, 200)
        self.assertEqual(payload, b"<?xml version='1.0'?>")
        self.assertEqual(content_type, "application/xml; charset=utf-8")
        mocked_feed_bytes.assert_called_once_with()

    @patch("backend.server.get_kaspi_pricing_auto_status")
    def test_kaspi_pricing_auto_status_route_exists(self, mocked_auto_status) -> None:
        mocked_auto_status.return_value = {
            "enabled": True,
            "status": "waiting",
            "groupQuery": "велосипеды",
            "intervalMinutes": 15,
        }

        status, payload = self.post_json("/api/kaspi/pricing/auto/status", {})

        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "waiting")
        mocked_auto_status.assert_called_once_with()

    @patch("backend.server.start_kaspi_pricing_auto_cycle")
    def test_kaspi_pricing_auto_start_route_exists(self, mocked_auto_start) -> None:
        mocked_auto_start.return_value = {
            "enabled": True,
            "status": "waiting",
            "groupQuery": "велосипеды",
            "intervalMinutes": 15,
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/auto/start",
            {"groupQuery": "велосипеды", "intervalMinutes": 15},
        )

        self.assertEqual(status, 200)
        self.assertTrue(payload["enabled"])
        mocked_auto_start.assert_called_once_with(
            group_query="велосипеды",
            interval_minutes=15,
        )

    @patch("backend.server.delete_kaspi_pricing_group")
    def test_kaspi_pricing_group_delete_route_exists(self, mocked_group_delete) -> None:
        mocked_group_delete.return_value = {
            "deletedGroup": "велосипеды",
            "deletedCount": 2,
            "groups": [],
            "items": [],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/group-delete",
            {"groupName": "велосипеды", "includeItems": False},
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["deletedCount"], 2)
        mocked_group_delete.assert_called_once_with("велосипеды", include_items=False)

    @patch("backend.server.remove_kaspi_pricing_group_items")
    def test_kaspi_pricing_group_remove_items_route_exists(self, mocked_remove_items) -> None:
        mocked_remove_items.return_value = {
            "groupName": "велосипеды",
            "removedCount": 1,
            "removedSkus": ["sku-1"],
            "missingSkus": [],
            "items": [],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/group-remove-items",
            {"groupName": "велосипеды", "skus": ["sku-1"], "includeItems": False},
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["removedCount"], 1)
        mocked_remove_items.assert_called_once_with(
            "велосипеды",
            ["sku-1"],
            include_items=False,
        )

    @patch("backend.server.stop_kaspi_pricing_auto_cycle")
    def test_kaspi_pricing_auto_stop_route_exists(self, mocked_auto_stop) -> None:
        mocked_auto_stop.return_value = {
            "enabled": False,
            "status": "stopped",
        }

        status, payload = self.post_json("/api/kaspi/pricing/auto/stop", {})

        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "stopped")
        mocked_auto_stop.assert_called_once_with()

    @patch("backend.server.run_kaspi_pricing_auto_cycle_now")
    def test_kaspi_pricing_auto_run_now_route_exists(self, mocked_run_now) -> None:
        mocked_run_now.return_value = {
            "enabled": False,
            "status": "stopped",
            "groupQuery": "велосипеды",
            "lastCheckedCount": 2,
            "lastChangedCount": 1,
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/auto/run-now",
            {"groupQuery": "велосипеды"},
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["lastChangedCount"], 1)
        mocked_run_now.assert_called_once_with(group_query="велосипеды")

    @patch("backend.server.get_kaspi_pricing_cabinet_status")
    def test_kaspi_pricing_cabinet_status_route_exists(self, mocked_cabinet_status) -> None:
        mocked_cabinet_status.return_value = {
            "status": "authorized",
            "merchantUid": "30413341",
            "cityId": "750000000",
            "storeId": "store-1",
            "runInProgress": False,
        }

        status, payload = self.post_json("/api/kaspi/pricing/cabinet/status", {})

        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "authorized")
        self.assertEqual(payload["merchantUid"], "30413341")
        mocked_cabinet_status.assert_called_once_with()

    @patch("backend.server.start_kaspi_pricing_cabinet_authorization")
    def test_kaspi_pricing_cabinet_auth_start_route_exists(self, mocked_auth_start) -> None:
        mocked_auth_start.return_value = {
            "status": "waiting_for_auth",
            "sellerUrl": "https://kaspi.kz/mc/#/products",
            "runInProgress": True,
        }

        status, payload = self.post_json("/api/kaspi/pricing/cabinet/auth-start", {})

        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "waiting_for_auth")
        mocked_auth_start.assert_called_once_with()

    @patch("backend.server.get_kaspi_pricing_push_status")
    def test_kaspi_pricing_push_status_route_exists(self, mocked_push_status) -> None:
        mocked_push_status.return_value = {
            "status": "completed",
            "plannedCount": 1,
            "pushedCount": 1,
            "items": [{"sku": "sku-1"}],
        }

        status, payload = self.post_json("/api/kaspi/pricing/push/status", {})

        self.assertEqual(status, 200)
        self.assertEqual(payload["pushedCount"], 1)
        mocked_push_status.assert_called_once_with()

    @patch("backend.server.preview_kaspi_pricing_push")
    def test_kaspi_pricing_push_preview_route_exists(self, mocked_preview_push) -> None:
        mocked_preview_push.return_value = {
            "status": "dry_run",
            "plannedCount": 1,
            "items": [{"sku": "sku-1", "suggestedPrice": 6200}],
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/push/preview",
            {"groupQuery": "велосипеды", "searchQuery": "sku", "maxItems": 100},
        )

        self.assertEqual(status, 200)
        self.assertEqual(payload["plannedCount"], 1)
        mocked_preview_push.assert_called_once_with(
            group_query="велосипеды",
            search_query="sku",
            max_items=100,
        )

    @patch("backend.server.start_kaspi_pricing_push")
    def test_kaspi_pricing_push_start_route_exists(self, mocked_start_push) -> None:
        mocked_start_push.return_value = {
            "status": "running",
            "plannedCount": 1,
            "runInProgress": True,
        }

        status, payload = self.post_json(
            "/api/kaspi/pricing/push/start",
            {
                "groupQuery": "велосипеды",
                "searchQuery": "",
                "maxItems": 100,
                "confirm": True,
            },
        )

        self.assertEqual(status, 200)
        self.assertTrue(payload["runInProgress"])
        mocked_start_push.assert_called_once_with(
            group_query="велосипеды",
            search_query="",
            max_items=100,
            confirm=True,
        )


if __name__ == "__main__":
    unittest.main()
