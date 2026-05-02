from __future__ import annotations

import base64
import json
import socket
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from backend.kaspi_waybill_service import (
    KaspiWaybillError,
    _build_order_preview,
    _build_stage_counts,
    _build_order_product_lines,
    _env_int,
    _iter_order_creation_ranges,
    _kaspi_get_json,
    _resolve_order_customer,
    download_kaspi_waybill_pdf,
    form_kaspi_waybills,
    list_kaspi_waybill_orders,
    merge_kaspi_waybill_pdfs,
)

try:
    import fitz
except ImportError:
    fitz = None


def _build_test_pdf() -> bytes:
    document = fitz.open()
    try:
        document.new_page(width=100, height=100)
        return document.tobytes()
    finally:
        document.close()


class KaspiWaybillServiceTests(unittest.TestCase):
    def test_env_int_uses_default_and_clamps_value(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(_env_int("KASPI_TEST_INT", 20, minimum=5, maximum=50), 20)

        with patch.dict("os.environ", {"KASPI_TEST_INT": "200"}):
            self.assertEqual(_env_int("KASPI_TEST_INT", 20, minimum=5, maximum=50), 50)

        with patch.dict("os.environ", {"KASPI_TEST_INT": "bad"}):
            self.assertEqual(_env_int("KASPI_TEST_INT", 20, minimum=5, maximum=50), 20)

    def test_iter_order_creation_ranges_respects_14_day_api_window(self) -> None:
        ranges = _iter_order_creation_ranges()

        self.assertGreaterEqual(len(ranges), 1)
        for created_ge_ms, created_le_ms in ranges:
            self.assertLessEqual(created_ge_ms, created_le_ms)
            self.assertLessEqual(created_le_ms - created_ge_ms, 14 * 24 * 60 * 60 * 1000)

    @patch("backend.kaspi_waybill_service._kaspi_get_json")
    @patch("backend.kaspi_waybill_service._fetch_order_entries")
    @patch("backend.kaspi_waybill_service._fetch_candidate_orders")
    def test_list_orders_filters_by_stage_city_order_and_product_query(
        self,
        mocked_fetch_candidate_orders,
        mocked_fetch_order_entries,
        mocked_kaspi_get_json,
    ) -> None:
        mocked_fetch_candidate_orders.return_value = [
            {
                "order": {
                    "id": "order-1",
                    "attributes": {
                        "code": "1001",
                        "totalPrice": 15000,
                        "deliveryMode": "DELIVERY_REGIONAL_TODOOR",
                        "deliveryAddress": {"town": "Алматы"},
                        "waybill": "",
                    },
                },
                "customer": {"firstName": "Иван", "lastName": "Тестов", "cellPhone": "+77070000001"},
            },
            {
                "order": {
                    "id": "order-2",
                    "attributes": {
                        "code": "1002",
                        "totalPrice": 25000,
                        "deliveryMode": "DELIVERY_REGIONAL_TODOOR",
                        "deliveryAddress": {"town": "Астана"},
                        "waybill": "https://kaspi.kz/waybill-1002.pdf",
                    },
                },
                "customer": {"firstName": "Айгерим", "lastName": "Тестова", "cellPhone": "+77070000002"},
            },
        ]
        mocked_fetch_order_entries.side_effect = [
            [{"id": "entry-1", "attributes": {"quantity": 2, "totalPrice": 15000, "basePrice": 7500}}],
            [{"id": "entry-2", "attributes": {"quantity": 1, "totalPrice": 25000, "basePrice": 25000}}],
        ]
        mocked_kaspi_get_json.side_effect = [
            {"data": {"attributes": {"title": "Браслет золото 585", "brand": "Brand A"}}},
            {"data": {"attributes": {"title": "Кольцо золото 585", "brand": "Brand B"}}},
        ]

        result = list_kaspi_waybill_orders(
            "packaging",
            city_query="алматы",
            order_query="1001",
            product_query="браслет",
        )

        self.assertEqual(result["stage"], "packaging")
        self.assertEqual(result["cityQuery"], "алматы")
        self.assertEqual(result["orderQuery"], "1001")
        self.assertEqual(result["counts"]["packaging"], 1)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["orderCode"], "1001")
        self.assertIn("Браслет золото 585", result["items"][0]["productSummary"])

    @patch("backend.kaspi_waybill_service._kaspi_get_json")
    @patch("backend.kaspi_waybill_service._fetch_order_entries")
    @patch("backend.kaspi_waybill_service._fetch_candidate_orders")
    def test_list_orders_skips_entry_fetch_for_orders_filtered_out_before_products(
        self,
        mocked_fetch_candidate_orders,
        mocked_fetch_order_entries,
        mocked_kaspi_get_json,
    ) -> None:
        mocked_fetch_candidate_orders.return_value = [
            {
                "order": {
                    "id": "order-1",
                    "attributes": {
                        "code": "1001",
                        "totalPrice": 15000,
                        "deliveryMode": "DELIVERY_REGIONAL_TODOOR",
                        "deliveryAddress": {"town": "Алматы"},
                        "waybill": "",
                    },
                },
                "customer": {"cellPhone": "+77070000001"},
            },
            {
                "order": {
                    "id": "order-2",
                    "attributes": {
                        "code": "1002",
                        "totalPrice": 25000,
                        "deliveryMode": "DELIVERY_REGIONAL_TODOOR",
                        "deliveryAddress": {"town": "Астана"},
                        "waybill": "https://kaspi.kz/waybill-1002.pdf",
                    },
                },
                "customer": {"cellPhone": "+77070000002"},
            },
        ]
        mocked_fetch_order_entries.return_value = [
            {"id": "entry-1", "attributes": {"quantity": 1, "totalPrice": 15000, "basePrice": 15000}}
        ]
        mocked_kaspi_get_json.return_value = {
            "data": {"attributes": {"title": "Браслет золото 585", "brand": "Brand A"}}
        }

        result = list_kaspi_waybill_orders("packaging", city_query="Алматы")

        self.assertEqual(len(result["items"]), 1)
        mocked_fetch_order_entries.assert_called_once_with("order-1")

    @patch("backend.kaspi_waybill_service._fetch_order_entries")
    @patch("backend.kaspi_waybill_service._fetch_candidate_orders")
    def test_list_orders_can_skip_product_enrichment_for_fast_listing(
        self,
        mocked_fetch_candidate_orders,
        mocked_fetch_order_entries,
    ) -> None:
        mocked_fetch_candidate_orders.return_value = [
            {
                "order": {
                    "id": "order-1",
                    "attributes": {
                        "code": "1001",
                        "totalPrice": 15000,
                        "deliveryMode": "DELIVERY_REGIONAL_TODOOR",
                        "deliveryAddress": {"town": "Алматы"},
                        "waybill": "",
                    },
                },
                "customer": {"cellPhone": "+77070000001"},
            }
        ]

        result = list_kaspi_waybill_orders("packaging", include_products=False)

        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["productSummary"], "-")
        mocked_fetch_order_entries.assert_not_called()

    @patch("backend.kaspi_waybill_service._kaspi_get_json")
    @patch("backend.kaspi_waybill_service._fetch_order_entries")
    @patch("backend.kaspi_waybill_service._fetch_candidate_orders")
    def test_list_orders_enriches_products_when_product_query_is_used(
        self,
        mocked_fetch_candidate_orders,
        mocked_fetch_order_entries,
        mocked_kaspi_get_json,
    ) -> None:
        mocked_fetch_candidate_orders.return_value = [
            {
                "order": {
                    "id": "order-1",
                    "attributes": {
                        "code": "1001",
                        "totalPrice": 15000,
                        "deliveryMode": "DELIVERY_REGIONAL_TODOOR",
                        "deliveryAddress": {"town": "Алматы"},
                        "waybill": "",
                    },
                },
                "customer": {"cellPhone": "+77070000001"},
            }
        ]
        mocked_fetch_order_entries.return_value = [
            {"id": "entry-1", "attributes": {"quantity": 1, "offer": {"name": "Браслет"}}}
        ]

        result = list_kaspi_waybill_orders(
            "packaging",
            product_query="браслет",
            include_products=False,
        )

        self.assertEqual(len(result["items"]), 1)
        self.assertIn("Браслет", result["items"][0]["productSummary"])
        mocked_fetch_order_entries.assert_called_once_with("order-1")
        mocked_kaspi_get_json.assert_not_called()

    @patch("backend.kaspi_waybill_service._fetch_order_entries")
    @patch("backend.kaspi_waybill_service._fetch_candidate_orders")
    def test_list_orders_keeps_order_when_entry_loading_fails(
        self,
        mocked_fetch_candidate_orders,
        mocked_fetch_order_entries,
    ) -> None:
        mocked_fetch_candidate_orders.return_value = [
            {
                "order": {
                    "id": "order-1",
                    "attributes": {
                        "code": "1001",
                        "totalPrice": 15000,
                        "deliveryMode": "DELIVERY_REGIONAL_TODOOR",
                        "deliveryAddress": {"town": "Алматы"},
                        "waybill": "",
                    },
                },
                "customer": {"cellPhone": "+77070000001"},
            }
        ]
        mocked_fetch_order_entries.side_effect = KaspiWaybillError("boom")

        result = list_kaspi_waybill_orders("packaging")

        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["orderCode"], "1001")
        self.assertIn("Не удалось загрузить товары", result["items"][0]["productSummary"])
        self.assertEqual(result["items"][0]["loadError"], "boom")

    @patch("backend.kaspi_waybill_service._kaspi_post_json")
    def test_form_waybills_posts_assemble_status(self, mocked_post_json) -> None:
        mocked_post_json.return_value = {"data": {"id": "order-1"}}

        result = form_kaspi_waybills([{"orderId": "order-1", "numberOfSpace": 3}])

        self.assertEqual(result["assembledCount"], 1)
        mocked_post_json.assert_called_once()
        call_url, call_payload = mocked_post_json.call_args.args
        self.assertIn("/orders", call_url)
        self.assertEqual(call_payload["data"]["attributes"]["status"], "ASSEMBLE")
        self.assertEqual(call_payload["data"]["attributes"]["numberOfSpace"], 3)

    def test_download_kaspi_waybill_pdf_rejects_non_kaspi_url(self) -> None:
        with self.assertRaises(KaspiWaybillError):
            download_kaspi_waybill_pdf("https://example.com/test.pdf")

    @patch("backend.kaspi_waybill_service.ensure_key", return_value="token")
    @patch("backend.kaspi_waybill_service.load_config")
    @patch("backend.kaspi_waybill_service.shutil.which", return_value="pwsh")
    @patch("backend.kaspi_waybill_service.subprocess.run")
    def test_download_kaspi_waybill_pdf_uses_powershell_binary_response(
        self,
        mocked_run,
        _mocked_which,
        mocked_load_config,
        _mocked_ensure_key,
    ) -> None:
        mocked_load_config.return_value = SimpleNamespace(kaspi_api_token="token")
        mocked_run.return_value = subprocess.CompletedProcess(
            args=["pwsh"],
            returncode=0,
            stdout=json.dumps(
                {
                    "status": 200,
                    "reason": "OK",
                    "contentType": "application/pdf",
                    "contentDisposition": 'attachment; filename="waybill.pdf"',
                    "body": base64.b64encode(b"%PDF-test").decode("ascii"),
                }
            ),
            stderr="",
        )

        payload, filename = download_kaspi_waybill_pdf("https://kaspi.kz/waybill/test.pdf")

        self.assertEqual(payload, b"%PDF-test")
        self.assertEqual(filename, "waybill.pdf")
        mocked_run.assert_called_once()

    @unittest.skipIf(fitz is None, "PyMuPDF is not available")
    @patch("backend.kaspi_waybill_service.download_kaspi_waybill_pdf")
    def test_merge_kaspi_waybill_pdfs_combines_pages(self, mocked_download_pdf) -> None:
        mocked_download_pdf.side_effect = [
            (_build_test_pdf(), "first.pdf"),
            (_build_test_pdf(), "second.pdf"),
        ]

        payload, filename = merge_kaspi_waybill_pdfs(
            ["https://kaspi.kz/waybill/first.pdf", "https://kaspi.kz/waybill/second.pdf"]
        )

        self.assertEqual(filename, "kaspi-waybills.pdf")
        self.assertTrue(payload.startswith(b"%PDF"))
        document = fitz.open(stream=payload, filetype="pdf")
        try:
            self.assertEqual(document.page_count, 2)
        finally:
            document.close()
        mocked_download_pdf.assert_any_call("https://kaspi.kz/waybill/first.pdf")
        mocked_download_pdf.assert_any_call("https://kaspi.kz/waybill/second.pdf")

    def test_merge_kaspi_waybill_pdfs_rejects_empty_list(self) -> None:
        with self.assertRaises(KaspiWaybillError):
            merge_kaspi_waybill_pdfs([])

    def test_build_order_preview_uses_nested_kaspi_delivery_fields(self) -> None:
        preview = _build_order_preview(
            {
                "order": {
                    "id": "order-1",
                    "attributes": {
                        "code": "1001",
                        "totalPrice": 15000,
                        "deliveryMode": "DELIVERY_PICKUP",
                        "deliveryAddress": {"town": "Алматы"},
                        "customer": {"firstName": "Айгерим", "cellPhone": "+0(000)-000-00-00"},
                        "kaspiDelivery": {
                            "waybill": "https://kaspi.kz/shop/api/waybill/test.pdf",
                            "waybillNumber": "WB-1",
                            "courierTransmissionDate": 123,
                        },
                    },
                },
                "customer": {},
            }
        )

        self.assertEqual(preview["stage"], "delivered")
        self.assertEqual(preview["waybillUrl"], "https://kaspi.kz/shop/api/waybill/test.pdf")
        self.assertEqual(preview["waybillNumber"], "WB-1")
        self.assertEqual(preview["phone"], "")

    def test_build_stage_counts_excludes_cancelling_orders(self) -> None:
        counts = _build_stage_counts(
            [
                {
                    "order": {
                        "attributes": {
                            "status": "ACCEPTED_BY_MERCHANT",
                            "kaspiDelivery": {},
                        }
                    }
                },
                {
                    "order": {
                        "attributes": {
                            "status": "ACCEPTED_BY_MERCHANT",
                            "kaspiDelivery": {"waybill": "https://kaspi.kz/shop/api/waybill/test.pdf"},
                        }
                    }
                },
                {
                    "order": {
                        "attributes": {
                            "status": "ACCEPTED_BY_MERCHANT",
                            "kaspiDelivery": {"courierTransmissionDate": 123},
                        }
                    }
                },
                {
                    "order": {
                        "attributes": {
                            "status": "CANCELLING",
                            "kaspiDelivery": {"courierTransmissionDate": 123},
                        }
                    }
                },
            ]
        )

        self.assertEqual(counts["packaging"], 1)
        self.assertEqual(counts["transfer"], 1)
        self.assertEqual(counts["delivered"], 1)

    def test_resolve_order_customer_prefers_inline_order_customer(self) -> None:
        customer = _resolve_order_customer(
            {
                "attributes": {
                    "customer": {
                        "firstName": "Жанна",
                        "lastName": "М",
                        "cellPhone": "+7 707 000 00 00",
                    }
                },
                "relationships": {
                    "user": {"data": {"id": "masked-id"}}
                },
            },
            {
                "masked-id": {
                    "firstName": "Чужой",
                    "lastName": "Покупатель",
                    "cellPhone": "+0(000)-000-00-01",
                }
            },
        )

        self.assertEqual(customer["firstName"], "Жанна")
        self.assertEqual(customer["cellPhone"], "+7 707 000 00 00")

    def test_resolve_order_customer_uses_related_phone_when_inline_phone_is_masked(self) -> None:
        customer = _resolve_order_customer(
            {
                "attributes": {
                    "customer": {
                        "firstName": "Жанна",
                        "lastName": "М",
                        "cellPhone": "+0(000)-000-00-00",
                    }
                },
                "relationships": {
                    "user": {"data": {"id": "customer-id"}}
                },
            },
            {
                "customer-id": {
                    "firstName": "Жанна",
                    "lastName": "М",
                    "cellPhone": "+7 707 000 00 01",
                }
            },
        )

        self.assertEqual(customer["firstName"], "Жанна")
        self.assertEqual(customer["cellPhone"], "+7 707 000 00 01")

    def test_build_order_preview_hides_masked_phone_alias(self) -> None:
        preview = _build_order_preview(
            {
                "order": {
                    "id": "order-1",
                    "attributes": {
                        "code": "1001",
                        "totalPrice": 15000,
                        "deliveryMode": "DELIVERY_PICKUP",
                        "phoneAlias": "+0(000)-000-00-00",
                    },
                },
                "customer": {},
            }
        )

        self.assertEqual(preview["phone"], "")

    def test_build_order_preview_extracts_phone_from_phone_alias(self) -> None:
        preview = _build_order_preview(
            {
                "order": {
                    "id": "order-1",
                    "attributes": {
                        "code": "1001",
                        "totalPrice": 15000,
                        "deliveryMode": "DELIVERY_LOCAL",
                        "phoneAlias": "+ 7 (705) 943-05-21,1111111111",
                    },
                },
                "customer": {},
            }
        )

        self.assertEqual(preview["phone"], "+7 705 943 05 21")

    @patch("backend.kaspi_waybill_service._kaspi_get_json")
    def test_build_order_product_lines_uses_offer_name_without_product_lookup(
        self,
        mocked_kaspi_get_json,
    ) -> None:
        lines = _build_order_product_lines(
            [
                {
                    "id": "entry-1",
                    "attributes": {
                        "quantity": 2,
                        "totalPrice": 15000,
                        "basePrice": 7500,
                        "offer": {"name": "Кольцо золото 585"},
                    },
                }
            ]
        )

        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["title"], "Кольцо золото 585")
        mocked_kaspi_get_json.assert_not_called()

    @patch("backend.kaspi_waybill_service._open_json_request_via_powershell")
    @patch("backend.kaspi_waybill_service.shutil.which", return_value="pwsh")
    @patch("backend.kaspi_waybill_service.urllib.request.urlopen")
    def test_open_json_request_prefers_powershell_for_get_requests(
        self,
        mocked_urlopen,
        _mocked_which,
        mocked_powershell_request,
    ) -> None:
        mocked_powershell_request.return_value = {"data": [], "meta": {"pageCount": 0}}

        payload = _kaspi_get_json(
            "https://kaspi.kz/shop/api/v2/orders",
            {
                "page[number]": 0,
                "page[size]": 5,
                "filter[orders][state]": "KASPI_DELIVERY",
                "filter[orders][creationDate][$ge]": 1,
                "filter[orders][creationDate][$le]": 2,
                "filter[orders][status]": "ACCEPTED_BY_MERCHANT",
                "include[orders]": "user",
            },
        )

        self.assertEqual(payload["meta"]["pageCount"], 0)
        mocked_powershell_request.assert_called_once()
        mocked_urlopen.assert_not_called()

    @patch("backend.kaspi_waybill_service.load_config")
    @patch("backend.kaspi_waybill_service.urllib.request.urlopen")
    def test_kaspi_get_json_uses_configured_proxy(
        self,
        mocked_urlopen: Mock,
        mocked_load_config: Mock,
    ) -> None:
        mocked_load_config.return_value = SimpleNamespace(kaspi_api_token="kaspi-token")
        response = MagicMock()
        response.read.return_value = (
            b'{"ok":true,"status":200,'
            b'"content":"{\\"data\\":[] , \\"meta\\":{\\"pageCount\\":0}}"}'
        )
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response

        with (
            patch("backend.kaspi_waybill_service.KASPI_API_PROXY_URL", "https://worker.example/kaspi-api"),
            patch("backend.kaspi_waybill_service.KASPI_API_PROXY_TOKEN", "worker-token"),
        ):
            payload = _kaspi_get_json(
                "https://kaspi.kz/shop/api/v2/orders",
                {
                    "page[number]": 0,
                    "page[size]": 5,
                },
            )

        self.assertEqual(payload["meta"]["pageCount"], 0)
        proxy_request = mocked_urlopen.call_args.args[0]
        self.assertEqual(proxy_request.full_url, "https://worker.example/kaspi-api")
        proxy_payload = json.loads(proxy_request.data.decode("utf-8"))
        self.assertEqual(proxy_payload["method"], "GET")
        self.assertIn("https://kaspi.kz/shop/api/v2/orders?", proxy_payload["url"])
        self.assertEqual(proxy_payload["headers"]["X-auth-token"], "kaspi-token")

    @patch("backend.kaspi_waybill_service.shutil.which", return_value="pwsh")
    @patch("backend.kaspi_waybill_service.subprocess.run")
    @patch("backend.kaspi_waybill_service.urllib.request.urlopen")
    def test_open_json_request_wraps_timeout(
        self,
        mocked_urlopen,
        mocked_run,
        _mocked_which,
    ) -> None:
        mocked_urlopen.side_effect = socket.timeout("timed out")
        mocked_run.side_effect = subprocess.TimeoutExpired(cmd=["pwsh"], timeout=30)

        with self.assertRaisesRegex(
            KaspiWaybillError,
            "Kaspi API не ответил вовремя",
        ):
            list_kaspi_waybill_orders("packaging")

    @patch("backend.kaspi_waybill_service.subprocess.run")
    @patch("backend.kaspi_waybill_service.urllib.request.urlopen")
    def test_kaspi_get_json_falls_back_to_powershell_after_timeout(
        self,
        mocked_urlopen: Mock,
        mocked_run: Mock,
    ) -> None:
        mocked_urlopen.side_effect = socket.timeout("timed out")
        mocked_run.return_value = subprocess.CompletedProcess(
            args=["pwsh"],
            returncode=0,
            stdout='{"status":200,"content":"{\\"data\\":[] , \\"meta\\":{\\"pageCount\\":0}}"}',
            stderr="",
        )

        payload = _kaspi_get_json(
            "https://kaspi.kz/shop/api/v2/orders",
            {
                "page[number]": 0,
                "page[size]": 5,
                "filter[orders][state]": "KASPI_DELIVERY",
                "filter[orders][creationDate][$ge]": 1,
                "filter[orders][creationDate][$le]": 2,
                "filter[orders][status]": "ACCEPTED_BY_MERCHANT",
                "include[orders]": "user",
            },
        )

        self.assertEqual(payload["meta"]["pageCount"], 0)
        mocked_run.assert_called_once()
        invoked_script = mocked_run.call_args.args[0][3]
        self.assertIn("$headers = @{}", invoked_script)
        self.assertIn("$payload.headers.PSObject.Properties", invoked_script)


if __name__ == "__main__":
    unittest.main()
