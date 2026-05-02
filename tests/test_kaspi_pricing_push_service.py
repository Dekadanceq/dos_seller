from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import backend.kaspi_pricing_service as pricing_service
from backend.kaspi_pricing_push_service import (
    KaspiPricingPushError,
    _build_push_plan,
    _reset_kaspi_pricing_push_state_for_tests,
    _run_kaspi_pricing_push_job,
    get_kaspi_pricing_push_status,
    preview_kaspi_pricing_push,
)
from backend.kaspi_seller_api import KaspiSellerContext


KASPI_XML = """<?xml version="1.0" encoding="utf-8"?>
<kaspi_catalog date="string"
    xmlns="kaspiShopping"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
    xsi:schemaLocation="kaspiShopping http://kaspi.kz/kaspishopping.xsd">
  <company>CompanyName</company>
  <merchantid>CompanyID</merchantid>
  <offers>
    <offer sku="sku-1">
      <model>Товар 1</model>
      <brand>Brand A</brand>
      <availabilities>
        <availability available="yes" storeId="store-1" stockCount="10.0"/>
      </availabilities>
      <price>6418</price>
    </offer>
  </offers>
</kaspi_catalog>
"""


def market_snapshot(price: int) -> dict[str, object]:
    return {
        "marketPrice": price,
        "marketSeller": "Другой продавец",
        "marketMerchantId": "merchant-1",
        "marketMerchantSku": "market-sku",
        "competitorPrice": price,
        "competitorSeller": "Другой продавец",
        "competitorMerchantId": "merchant-1",
        "competitorMerchantSku": "market-sku",
        "ownOfferPrice": None,
        "ownOfferIsLowest": False,
        "ownOfferPosition": None,
        "source": "offers",
    }


class FakeDriver:
    def __init__(self) -> None:
        self.quit_called = False

    def quit(self) -> None:
        self.quit_called = True


class FakeSellerApi:
    def __init__(
        self,
        merchant_uid: str = "30413341",
        city_id: str = "750000000",
        store_id: str = "store-1",
    ) -> None:
        self.context = KaspiSellerContext(
            merchant_uid=merchant_uid,
            city_id=city_id,
            store_id=store_id,
            user_agent="pytest-agent",
            cookies=(),
        )
        self.uploads: list[dict[str, object]] = []
        self.protocol_requests: list[dict[str, object]] = []

    def upload_price_and_stock(
        self,
        sku: str,
        model: str,
        price: int,
        stock_count: int,
        merchant_uid: str = "",
        city_id: str = "",
        store_id: str = "",
    ) -> dict[str, object]:
        self.uploads.append(
            {
                "merchantUid": merchant_uid or self.context.merchant_uid,
                "cityId": city_id or self.context.city_id,
                "storeId": store_id or self.context.store_id,
                "sku": sku,
                "model": model,
                "price": price,
                "stockCount": stock_count,
            }
        )
        return {"accepted": True}

    def fetch_protocol_status(
        self,
        skus: list[str],
        merchant_uid: str = "",
    ) -> list[dict[str, object]]:
        target_merchant_uid = merchant_uid or self.context.merchant_uid
        self.protocol_requests.append({"merchantUid": target_merchant_uid, "skus": skus})
        return [
            {
                "id": f"{target_merchant_uid}_{skus[0]}",
                "sku": skus[0],
                "operationType": "SUCCESS",
            }
        ]


class KaspiPricingPushServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._session_temp_dir = tempfile.TemporaryDirectory()
        self._session_path_patcher = patch(
            "backend.kaspi_pricing_seller_session.KASPI_PRICING_SELLER_SESSION_PATH",
            Path(self._session_temp_dir.name) / "seller_session.json",
        )
        self._session_path_patcher.start()
        _reset_kaspi_pricing_push_state_for_tests()

    def tearDown(self) -> None:
        _reset_kaspi_pricing_push_state_for_tests()
        self._session_path_patcher.stop()
        self._session_temp_dir.cleanup()

    def test_preview_builds_plan_for_changed_group(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                payload = preview_kaspi_pricing_push(group_query="велосипеды")

        self.assertEqual(payload["status"], "dry_run")
        self.assertEqual(payload["plannedCount"], 1)
        self.assertEqual(payload["items"][0]["sku"], "sku-1")
        self.assertEqual(payload["items"][0]["suggestedPrice"], 6200)
        self.assertEqual(payload["items"][0]["stockCount"], 10)

    def test_preview_requires_group(self) -> None:
        with self.assertRaises(KaspiPricingPushError):
            preview_kaspi_pricing_push(group_query="")

    def test_preview_skips_pending_push_until_kaspi_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                state = pricing_service._load_state()
                product = state["products"][0]
                product["lastPricePushStatus"] = "accepted"
                product["lastPricePushPrice"] = 6200
                product["lastPricePushApplyBefore"] = "2099-01-01T00:00:00"
                pricing_service._save_state(state)
                pending_payload = preview_kaspi_pricing_push(group_query="велосипеды")

                product["lastPricePushApplyBefore"] = "2000-01-01T00:00:00"
                pricing_service._save_state(state)
                expired_payload = preview_kaspi_pricing_push(group_query="велосипеды")

        self.assertEqual(pending_payload["plannedCount"], 0)
        self.assertEqual(pending_payload["skippedCount"], 1)
        self.assertIn("Kaspi применяет до", pending_payload["items"][0]["message"])
        self.assertEqual(expired_payload["plannedCount"], 1)

    def test_push_job_uploads_price_and_updates_local_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            driver = FakeDriver()
            seller_api = FakeSellerApi()
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch("backend.kaspi_pricing_push_service._build_seller_driver", return_value=driver),
                patch("backend.kaspi_pricing_push_service._build_seller_api", return_value=seller_api),
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                plan = _build_push_plan("велосипеды", "", 200)
                _run_kaspi_pricing_push_job(plan)
                status = get_kaspi_pricing_push_status()
                payload = pricing_service.list_kaspi_pricing_products(group_query="велосипеды")
                feed_exists = feed_path.exists()

        self.assertTrue(driver.quit_called)
        self.assertEqual(
            seller_api.uploads,
            [
                {
                    "merchantUid": "30413341",
                    "cityId": "750000000",
                    "storeId": "store-1",
                    "sku": "sku-1",
                    "model": "Товар 1",
                    "price": 6200,
                    "stockCount": 10,
                }
            ],
        )
        self.assertEqual(status["status"], "completed")
        self.assertEqual(status["pushedCount"], 1)
        self.assertTrue(feed_exists)
        item = payload["items"][0]
        self.assertEqual(item["currentPrice"], 6418)
        self.assertEqual(item["suggestedPrice"], 6200)
        self.assertEqual(item["lastPricePushStatus"], "accepted")
        self.assertEqual(item["lastPricePushMerchantUid"], "30413341")
        self.assertEqual(item["lastPricePushStoreId"], "store-1")

    def test_push_job_uses_pricing_catalog_merchant_and_stock_store(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            driver = FakeDriver()
            seller_api = FakeSellerApi(
                merchant_uid="30251170",
                city_id="195220100",
                store_id="30251170_PP1",
            )
            xml_text = (
                KASPI_XML.replace("<merchantid>CompanyID</merchantid>", "<merchantid>30413341</merchantid>")
                .replace('storeId="store-1"', 'storeId="30413341_PP5"')
            )
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch("backend.kaspi_pricing_push_service._build_seller_driver", return_value=driver),
                patch("backend.kaspi_pricing_push_service._build_seller_api", return_value=seller_api),
            ):
                pricing_service.import_kaspi_pricing_catalog(xml_text)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                plan = _build_push_plan("велосипеды", "", 200)
                _run_kaspi_pricing_push_job(plan)
                status = get_kaspi_pricing_push_status()
                payload = pricing_service.list_kaspi_pricing_products(group_query="велосипеды")

        self.assertEqual(status["merchantUid"], "30413341")
        self.assertEqual(status["authorizedMerchantUid"], "30251170")
        self.assertEqual(status["storeId"], "30413341_PP5")
        self.assertEqual(
            seller_api.uploads,
            [
                {
                    "merchantUid": "30413341",
                    "cityId": "195220100",
                    "storeId": "30413341_PP5",
                    "sku": "sku-1",
                    "model": "Товар 1",
                    "price": 6200,
                    "stockCount": 10,
                }
            ],
        )
        self.assertEqual(seller_api.protocol_requests, [{"merchantUid": "30413341", "skus": ["sku-1"]}])
        item = payload["items"][0]
        self.assertEqual(item["lastPricePushMerchantUid"], "30413341")
        self.assertEqual(item["lastPricePushStoreId"], "30413341_PP5")

    def test_preview_does_not_skip_pending_price_from_different_merchant(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            xml_text = KASPI_XML.replace("<merchantid>CompanyID</merchantid>", "<merchantid>30413341</merchantid>")
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                pricing_service.import_kaspi_pricing_catalog(xml_text)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                state = pricing_service._load_state()
                product = state["products"][0]
                product["lastPricePushStatus"] = "submitted"
                product["lastPricePushPrice"] = 6200
                product["lastPricePushApplyBefore"] = "2099-01-01T00:00:00"
                product["lastPricePushProtocol"] = {"id": "30251170_sku-1"}
                pricing_service._save_state(state)

                payload = preview_kaspi_pricing_push(group_query="велосипеды")

        self.assertEqual(payload["plannedCount"], 1)
        self.assertEqual(payload["skippedCount"], 0)

    def test_push_job_fails_and_unlocks_when_seller_auth_does_not_complete(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            driver = FakeDriver()
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch("backend.kaspi_pricing_push_service._build_seller_driver", return_value=driver),
                patch(
                    "backend.kaspi_pricing_push_service._build_seller_api",
                    side_effect=RuntimeError("Авторизация Kaspi не выполнена."),
                ) as mocked_build_api,
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                plan = _build_push_plan("велосипеды", "", 200)
                _run_kaspi_pricing_push_job(plan)
                status = get_kaspi_pricing_push_status()

        self.assertTrue(driver.quit_called)
        mocked_build_api.assert_called_once_with(driver, allow_manual_auth_wait=False)
        self.assertEqual(status["status"], "failed")
        self.assertFalse(status["runInProgress"])
        self.assertIn("Авторизация Kaspi не выполнена", status["lastError"])

    def test_auto_push_without_cached_session_does_not_open_browser(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch(
                    "backend.kaspi_pricing_push_service.build_cached_kaspi_pricing_seller_api",
                    return_value=None,
                ),
                patch("backend.kaspi_pricing_push_service._build_seller_driver") as mocked_driver,
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                plan = _build_push_plan("велосипеды", "", 200)
                _run_kaspi_pricing_push_job(plan, allow_browser_bootstrap=False)
                status = get_kaspi_pricing_push_status()

        mocked_driver.assert_not_called()
        self.assertEqual(status["status"], "failed")
        self.assertIn("не открывает Chrome", status["lastError"])

    def test_auto_push_can_authorize_via_http_telegram_without_browser(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            seller_api = FakeSellerApi()
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch(
                    "backend.kaspi_pricing_push_service.build_cached_kaspi_pricing_seller_api",
                    return_value=None,
                ),
                patch.dict("os.environ", {"KASPI_SELLER_HTTP_AUTH_ENABLED": "true"}),
                patch(
                    "backend.kaspi_seller_http_auth.build_kaspi_seller_api_via_telegram_http_auth",
                    return_value=seller_api,
                ) as mocked_http_auth,
                patch("backend.kaspi_pricing_push_service._build_seller_driver") as mocked_driver,
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                plan = _build_push_plan("велосипеды", "", 200)
                _run_kaspi_pricing_push_job(plan, allow_browser_bootstrap=False)
                status = get_kaspi_pricing_push_status()

        mocked_driver.assert_not_called()
        mocked_http_auth.assert_called_once()
        self.assertEqual(status["status"], "completed")
        self.assertEqual(seller_api.uploads[0]["price"], 6200)

    def test_push_can_authorize_via_browser_telegram_without_selenium(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            seller_api = FakeSellerApi()
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch(
                    "backend.kaspi_pricing_push_service.build_cached_kaspi_pricing_seller_api",
                    return_value=None,
                ),
                patch.dict(
                    "os.environ",
                    {
                        "KASPI_SELLER_BROWSER_AUTH_ENABLED": "true",
                        "KASPI_SELLER_HTTP_AUTH_ENABLED": "false",
                    },
                ),
                patch(
                    "backend.kaspi_seller_browser_auth.build_kaspi_seller_api_via_telegram_browser_auth",
                    return_value=seller_api,
                ) as mocked_browser_auth,
                patch("backend.kaspi_seller_http_auth.build_kaspi_seller_api_via_telegram_http_auth") as mocked_http_auth,
                patch("backend.kaspi_pricing_push_service._build_seller_driver") as mocked_driver,
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                plan = _build_push_plan("велосипеды", "", 200)
                _run_kaspi_pricing_push_job(plan, allow_browser_bootstrap=False)
                status = get_kaspi_pricing_push_status()

        mocked_driver.assert_not_called()
        mocked_http_auth.assert_not_called()
        mocked_browser_auth.assert_called_once()
        self.assertEqual(status["status"], "completed")
        self.assertEqual(seller_api.uploads[0]["price"], 6200)

    def test_auto_push_can_skip_interactive_http_auth(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch(
                    "backend.kaspi_pricing_push_service.build_cached_kaspi_pricing_seller_api",
                    return_value=None,
                ),
                patch.dict("os.environ", {"KASPI_SELLER_HTTP_AUTH_ENABLED": "true"}),
                patch(
                    "backend.kaspi_seller_http_auth.build_kaspi_seller_api_via_telegram_http_auth",
                ) as mocked_http_auth,
                patch("backend.kaspi_pricing_push_service._build_seller_driver") as mocked_driver,
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                plan = _build_push_plan("велосипеды", "", 200)
                _run_kaspi_pricing_push_job(
                    plan,
                    allow_browser_bootstrap=False,
                    allow_http_auth=False,
                )
                status = get_kaspi_pricing_push_status()

        mocked_http_auth.assert_not_called()
        mocked_driver.assert_not_called()
        self.assertEqual(status["status"], "failed")
        self.assertIn("Требуется авторизация", status["lastError"])

    def test_auto_push_uses_cached_session_without_browser(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            seller_api = FakeSellerApi()
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch(
                    "backend.kaspi_pricing_push_service.build_cached_kaspi_pricing_seller_api",
                    return_value=seller_api,
                ),
                patch("backend.kaspi_pricing_push_service._build_seller_driver") as mocked_driver,
            ):
                pricing_service.import_kaspi_pricing_catalog(KASPI_XML)
                pricing_service.save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    pricing_service.refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                plan = _build_push_plan("велосипеды", "", 200)
                _run_kaspi_pricing_push_job(plan, allow_browser_bootstrap=False)
                status = get_kaspi_pricing_push_status()

        mocked_driver.assert_not_called()
        self.assertEqual(status["status"], "completed")
        self.assertEqual(seller_api.uploads[0]["price"], 6200)


if __name__ == "__main__":
    unittest.main()
