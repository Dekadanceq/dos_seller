from __future__ import annotations

import tempfile
import time
from pathlib import Path
import unittest
from unittest.mock import patch

import backend.kaspi_pricing_service as kaspi_pricing_service
from backend.kaspi_pricing_service import (
    KaspiPricingError,
    _extract_market_price_from_schema,
    _extract_market_snapshot_from_offers,
    _fetch_public_market_snapshot,
    apply_kaspi_pricing_bulk_rules,
    assign_kaspi_pricing_group,
    build_kaspi_pricing_feed,
    delete_kaspi_pricing_group,
    get_kaspi_pricing_auto_status,
    import_kaspi_pricing_catalog,
    list_kaspi_pricing_products,
    normalize_kaspi_pricing_public_card_urls,
    refresh_kaspi_pricing_market_snapshot,
    remove_kaspi_pricing_group_items,
    restore_kaspi_pricing_auto_cycle_if_configured,
    run_kaspi_pricing_auto_cycle_now,
    save_kaspi_pricing_products,
)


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
        <availability available="yes" storeId="store-1" preOrder="3" stockCount="10"/>
      </availabilities>
      <price>6418</price>
    </offer>
    <offer sku="sku-2">
      <model>Товар 2</model>
      <brand>Brand B</brand>
      <availabilities>
        <availability available="yes" storeId="store-2" stockCount="5"/>
      </availabilities>
      <cityprices>
        <cityprice cityId="750000000">193000</cityprice>
        <cityprice cityId="710000000">195000</cityprice>
      </cityprices>
    </offer>
  </offers>
</kaspi_catalog>
"""


KASPI_XML_WITH_PRODUCT_CODE_SKU = """<?xml version="1.0" encoding="utf-8"?>
<kaspi_catalog date="string"
    xmlns="kaspiShopping"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
    xsi:schemaLocation="kaspiShopping http://kaspi.kz/kaspishopping.xsd">
  <company>CompanyName</company>
  <merchantid>CompanyID</merchantid>
  <offers>
    <offer sku="1005003_123456789">
      <model>Товар 1005003</model>
      <brand>Brand A</brand>
      <availabilities>
        <availability available="yes" storeId="store-1" stockCount="10"/>
      </availabilities>
      <price>6418</price>
    </offer>
    <offer sku="1005004_223456789">
      <model>Товар 1005004</model>
      <brand>Brand B</brand>
      <availabilities>
        <availability available="yes" storeId="store-1" stockCount="10"/>
      </availabilities>
      <price>7418</price>
    </offer>
  </offers>
</kaspi_catalog>
"""


def market_snapshot(
    price: int,
    seller: str = "Другой продавец",
    competitor_price: int | None = None,
    competitor_seller: str = "Другой продавец",
    own_offer_price: int | None = None,
) -> dict[str, object]:
    return {
        "marketPrice": price,
        "marketSeller": seller,
        "marketMerchantId": "merchant-1",
        "marketMerchantSku": "sku-market",
        "competitorPrice": competitor_price,
        "competitorSeller": competitor_seller if competitor_price is not None else "",
        "competitorMerchantId": "competitor-1" if competitor_price is not None else "",
        "competitorMerchantSku": "sku-competitor" if competitor_price is not None else "",
        "ownOfferPrice": own_offer_price,
        "ownOfferIsLowest": seller == "MiraCYL",
        "ownOfferPosition": 1 if seller == "MiraCYL" else None,
        "offerCount": 2,
        "source": "offers",
    }


class KaspiPricingServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        kaspi_pricing_service.stop_kaspi_pricing_auto_cycle()

    def test_save_state_replaces_file_without_temp_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            state_path.write_text('{"old": true}', encoding="utf-8")

            with patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path):
                kaspi_pricing_service._save_state(
                    {
                        "company": "CompanyName",
                        "merchantId": "CompanyID",
                        "importedAt": None,
                        "lastRepricedAt": None,
                        "products": [{"sku": "sku-1"}],
                    }
                )
                state = kaspi_pricing_service._load_state()

            self.assertEqual(state["company"], "CompanyName")
            self.assertEqual(state["products"][0]["sku"], "sku-1")
            self.assertEqual([], list(Path(temp_dir).glob("*.tmp")))

    def test_import_catalog_parses_products_and_preserves_editable_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                payload = import_kaspi_pricing_catalog(KASPI_XML)
                self.assertEqual(payload["counts"]["total"], 2)
                self.assertEqual(payload["items"][0]["sku"], "sku-1")

                save_kaspi_pricing_products(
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
                second_payload = import_kaspi_pricing_catalog(KASPI_XML)
                first_item = next(item for item in second_payload["items"] if item["sku"] == "sku-1")
                self.assertEqual(first_item["group"], "велосипеды")
                self.assertTrue(first_item["enabled"])
                self.assertEqual(first_item["minPrice"], 6000)
                self.assertEqual(first_item["publicCardUrl"], "https://kaspi.kz/shop/p/test-card-1005003/")

    def test_import_catalog_clears_previous_market_snapshot_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 1,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    refresh_kaspi_pricing_market_snapshot()

                payload = import_kaspi_pricing_catalog(KASPI_XML)
                first_item = next(item for item in payload["items"] if item["sku"] == "sku-1")
                self.assertIsNone(first_item["marketPrice"])
                self.assertIsNone(first_item["suggestedPrice"])
                self.assertEqual(first_item["group"], "велосипеды")
                self.assertEqual(first_item["step"], 1)

    def test_assign_group_by_sku_updates_matching_products_and_reports_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                payload = assign_kaspi_pricing_group("группа A", "sku-1\nsku-2\nmissing-sku")

                self.assertEqual(payload["assignedCount"], 2)
                self.assertEqual(payload["missingSkus"], ["missing-sku"])
                self.assertEqual(
                    {item["sku"]: item["group"] for item in payload["items"]},
                    {"sku-1": "группа A", "sku-2": "группа A"},
                )

    def test_assign_group_accepts_sku_with_public_card_url_and_summary_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                payload = assign_kaspi_pricing_group(
                    "группа A",
                    "sku-1 https://kaspi.kz/shop/p/test-card-1005003/",
                    include_items=False,
                )

                self.assertEqual(payload["assignedCount"], 1)
                self.assertEqual(payload["items"], [])
                self.assertEqual(payload["counts"]["visible"], 2)
                self.assertEqual(payload["counts"]["visibleWithCardUrl"], 1)

                state_payload = list_kaspi_pricing_products(include_items=True)
                first_item = next(item for item in state_payload["items"] if item["sku"] == "sku-1")
                self.assertEqual(first_item["group"], "группа A")
                self.assertEqual(
                    first_item["publicCardUrl"],
                    "https://kaspi.kz/shop/p/test-card-1005003/",
                )

    def test_remove_group_items_clears_only_requested_sku(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                assign_kaspi_pricing_group("группа A", "sku-1\nsku-2")

                payload = remove_kaspi_pricing_group_items(
                    "группа A",
                    ["sku-1"],
                    include_items=True,
                )

                self.assertEqual(payload["removedCount"], 1)
                self.assertEqual(payload["removedSkus"], ["sku-1"])
                self.assertEqual(payload["missingSkus"], [])
                state_payload = list_kaspi_pricing_products(include_items=True)
                groups_by_sku = {
                    item["sku"]: item["group"] for item in state_payload["items"]
                }
                self.assertEqual(groups_by_sku["sku-1"], "")
                self.assertEqual(groups_by_sku["sku-2"], "группа A")

    def test_remove_group_items_reports_sku_outside_group_as_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                assign_kaspi_pricing_group("группа A", "sku-1")

                with self.assertRaises(KaspiPricingError):
                    remove_kaspi_pricing_group_items("группа A", ["sku-2"])

    def test_assign_group_accepts_public_card_url_without_sku(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                payload = assign_kaspi_pricing_group(
                    "группа A",
                    "https://kaspi.kz/shop/p/test-card-1005003/",
                    include_items=False,
                )

                self.assertEqual(payload["assignedCount"], 1)
                self.assertEqual(payload["missingSkus"], [])

                state_payload = list_kaspi_pricing_products(include_items=True)
                first_item = state_payload["items"][0]
                self.assertEqual(first_item["sku"], "1005003_123456789")
                self.assertEqual(first_item["group"], "группа A")
                self.assertEqual(
                    first_item["publicCardUrl"],
                    "https://kaspi.kz/shop/p/test-card-1005003/",
                )

    def test_assign_group_accepts_product_code_without_full_sku(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                payload = assign_kaspi_pricing_group("группа A", "1005003")

                self.assertEqual(payload["assignedCount"], 1)
                self.assertEqual(payload["missingSkus"], [])
                self.assertEqual(payload["items"][0]["sku"], "1005003_123456789")
                self.assertEqual(payload["items"][0]["group"], "группа A")

    def test_assign_group_not_found_error_explains_current_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)

                with self.assertRaises(KaspiPricingError) as context:
                    assign_kaspi_pricing_group("группа A", "missing-sku")

        self.assertIn("текущем каталоге", str(context.exception))
        self.assertIn("импортированном XML", str(context.exception))
        self.assertIn("missing-sku", str(context.exception))

    def test_assign_group_accepts_merchant_sku_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                payload = assign_kaspi_pricing_group("группа A", "123456789")

                self.assertEqual(payload["assignedCount"], 1)
                self.assertEqual(payload["missingSkus"], [])
                self.assertEqual(payload["items"][0]["sku"], "1005003_123456789")
                self.assertEqual(payload["items"][0]["group"], "группа A")

    def test_assign_group_accepts_space_separated_articles(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                payload = assign_kaspi_pricing_group("группа A", "1005003 223456789")

                self.assertEqual(payload["assignedCount"], 2)
                self.assertEqual(payload["missingSkus"], [])
                self.assertEqual(
                    {item["sku"]: item["group"] for item in payload["items"]},
                    {
                        "1005003_123456789": "группа A",
                        "1005004_223456789": "группа A",
                    },
                )

    def test_assign_group_accepts_mobile_short_link_without_sku(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch(
                    "backend.kaspi_pricing_service._resolve_kaspi_short_public_card_url",
                    return_value="https://kaspi.kz/shop/p/test-card-1005003/?c=750000000",
                ) as mocked_resolve,
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                payload = assign_kaspi_pricing_group(
                    "группа A",
                    "https://l.kaspi.kz/shop/HqfKtzJW6kFh3Tp",
                    include_items=False,
                )

                self.assertEqual(payload["assignedCount"], 1)
                self.assertEqual(payload["missingSkus"], [])
                mocked_resolve.assert_called_once_with("https://l.kaspi.kz/shop/HqfKtzJW6kFh3Tp")

                state_payload = list_kaspi_pricing_products(include_items=True)
                first_item = state_payload["items"][0]
                self.assertEqual(first_item["sku"], "1005003_123456789")
                self.assertEqual(first_item["group"], "группа A")
                self.assertEqual(
                    first_item["publicCardUrl"],
                    "https://kaspi.kz/shop/p/test-card-1005003/",
                )

    def test_assign_group_strips_merchant_query_from_public_card_url(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                assign_kaspi_pricing_group(
                    "китай товары",
                    (
                        "https://kaspi.kz/shop/p/test-card-1005003/"
                        "?c=750000000&m=30413341&ms=true&ref=Merchant%2bPage"
                    ),
                    include_items=False,
                )

                state_payload = list_kaspi_pricing_products(include_items=True)
                first_item = state_payload["items"][0]
                self.assertEqual(
                    first_item["publicCardUrl"],
                    "https://kaspi.kz/shop/p/test-card-1005003/",
                )

    def test_normalize_public_card_urls_repairs_existing_merchant_links(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                state = kaspi_pricing_service._load_state()
                state["products"][0]["group"] = "китай товары"
                state["products"][0]["publicCardUrl"] = (
                    "https://kaspi.kz/shop/p/test-card-1005003/"
                    "?c=750000000&m=30413341&ms=true&ref=Merchant%2bPage"
                )
                kaspi_pricing_service._save_state(state)

                payload = normalize_kaspi_pricing_public_card_urls(
                    group_query="китай товары",
                    include_items=True,
                )

                self.assertEqual(payload["normalizedCount"], 1)
                self.assertEqual(payload["skippedCount"], 0)
                first_item = payload["items"][0]
                self.assertEqual(
                    first_item["publicCardUrl"],
                    "https://kaspi.kz/shop/p/test-card-1005003/",
                )

    def test_assign_group_accepts_multiple_public_card_urls_separated_by_spaces(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                payload = assign_kaspi_pricing_group(
                    "группа A",
                    (
                        "https://kaspi.kz/shop/p/test-card-1005003/ "
                        "https://kaspi.kz/shop/p/test-card-1005004/"
                    ),
                )

                self.assertEqual(payload["assignedCount"], 2)
                self.assertEqual(payload["missingSkus"], [])
                self.assertEqual(
                    {item["sku"]: item["group"] for item in payload["items"]},
                    {
                        "1005003_123456789": "группа A",
                        "1005004_223456789": "группа A",
                    },
                )

    def test_save_products_preserves_active_filter_in_response(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                assign_kaspi_pricing_group("велосипеды", "sku-1")
                assign_kaspi_pricing_group("самокаты", "sku-2")

                payload = save_kaspi_pricing_products(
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
                    ],
                    group_query="велосипеды",
                )

                self.assertEqual(payload["groupQuery"], "велосипеды")
                self.assertEqual([item["sku"] for item in payload["items"]], ["sku-1"])

    def test_save_products_rejects_invalid_price_range(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                with self.assertRaises(KaspiPricingError):
                    save_kaspi_pricing_products(
                        [
                            {
                                "sku": "sku-1",
                                "group": "test",
                                "enabled": True,
                                "minPrice": 7000,
                                "maxPrice": 6000,
                                "step": 100,
                                "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1005003/",
                            }
                        ]
                    )

    def test_refresh_market_snapshot_suggests_lower_price_with_floor(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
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
                    payload = refresh_kaspi_pricing_market_snapshot()

                first_item = next(item for item in payload["items"] if item["sku"] == "sku-1")
                self.assertEqual(first_item["marketPrice"], 6300)
                self.assertEqual(first_item["suggestedPrice"], 6200)
                self.assertEqual(payload["changedCount"], 1)
                self.assertEqual(payload["pendingChangedCount"], 1)

    def test_refresh_market_snapshot_checks_disabled_items_without_repricing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        },
                        {
                            "sku": "sku-2",
                            "group": "велосипеды",
                            "enabled": False,
                            "minPrice": 180000,
                            "maxPrice": 210000,
                            "step": 1000,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-2/",
                        },
                    ]
                )

                def fake_fetch(public_card_url: str) -> dict[str, object]:
                    if public_card_url.endswith("test-card-2/"):
                        return market_snapshot(190000)
                    return market_snapshot(6300)

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    side_effect=fake_fetch,
                ) as mocked_fetch:
                    payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                first_item = next(item for item in payload["items"] if item["sku"] == "sku-1")
                second_item = next(item for item in payload["items"] if item["sku"] == "sku-2")
                self.assertEqual(mocked_fetch.call_count, 2)
                self.assertEqual(payload["checkedCount"], 2)
                self.assertEqual(first_item["suggestedPrice"], 6200)
                self.assertEqual(second_item["marketPrice"], 190000)
                self.assertIsNone(second_item["suggestedPrice"])
                self.assertEqual(payload["changedCount"], 1)

    def test_refresh_market_snapshot_uses_product_code_sku_without_public_card_url(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML_WITH_PRODUCT_CODE_SKU)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "1005003_123456789",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_offers_market_snapshot",
                    return_value=market_snapshot(6300),
                ) as mocked_fetch:
                    payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                mocked_fetch.assert_called_once_with(
                    product_id="1005003",
                    referer_url="https://kaspi.kz/shop/p/product-1005003/",
                )
                first_item = payload["items"][0]
                self.assertEqual(payload["checkedCount"], 1)
                self.assertEqual(payload["counts"]["visibleWithCardUrl"], 0)
                self.assertEqual(first_item["marketPrice"], 6300)
                self.assertEqual(first_item["suggestedPrice"], 6200)

    def test_refresh_market_snapshot_keeps_price_when_own_offer_is_lowest(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300, seller="MiraCYL"),
                ):
                    payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                first_item = payload["items"][0]
                self.assertEqual(first_item["marketSeller"], "MiraCYL")
                self.assertTrue(first_item["ownOfferIsLowest"])
                self.assertEqual(first_item["suggestedPrice"], 6418)
                self.assertEqual(payload["changedCount"], 0)

    def test_refresh_market_snapshot_marks_sent_price_as_applied(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        }
                    ]
                )
                state = kaspi_pricing_service._load_state()
                state["products"][0]["lastPricePushStatus"] = "accepted"
                state["products"][0]["lastPricePushPrice"] = 6200
                state["products"][0]["lastPricePushError"] = "Kaspi применяет"
                state["products"][0]["lastPricePushApplyBefore"] = "2099-01-01T00:00:00"
                kaspi_pricing_service._save_state(state)

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(
                        6200,
                        seller="MiraCYL",
                        competitor_price=6300,
                        competitor_seller="Aikids",
                        own_offer_price=6200,
                    ),
                ):
                    payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

        first_item = payload["items"][0]
        self.assertEqual(first_item["currentPrice"], 6200)
        self.assertEqual(first_item["lastPricePushStatus"], "applied")
        self.assertEqual(first_item["lastPricePushError"], "")
        self.assertIsNone(first_item["lastPricePushApplyBefore"])

    def test_refresh_market_snapshot_raises_price_when_competitor_moves_up(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6000,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(
                        6418,
                        seller="MiraCYL",
                        competitor_price=6900,
                        competitor_seller="Aikids",
                    ),
                ):
                    payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                first_item = payload["items"][0]
                self.assertTrue(first_item["ownOfferIsLowest"])
                self.assertEqual(first_item["competitorPrice"], 6900)
                self.assertEqual(first_item["competitorSeller"], "Aikids")
                self.assertEqual(first_item["suggestedPrice"], 6800)
                self.assertEqual(payload["changedCount"], 1)

    def test_refresh_market_snapshot_does_not_raise_from_min_floor_when_competitor_is_lower(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6500,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        }
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                first_item = payload["items"][0]
                self.assertEqual(first_item["suggestedPrice"], 6418)
                self.assertEqual(payload["changedCount"], 0)

    def test_refresh_market_snapshot_scopes_to_group_filter(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        },
                        {
                            "sku": "sku-2",
                            "group": "самокаты",
                            "enabled": True,
                            "minPrice": 180000,
                            "maxPrice": 210000,
                            "step": 1000,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-2/",
                        },
                    ]
                )
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ) as mocked_fetch:
                    payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")

                self.assertEqual(mocked_fetch.call_count, 1)
                self.assertEqual(payload["groupQuery"], "велосипеды")
                self.assertEqual([item["sku"] for item in payload["items"]], ["sku-1"])
                self.assertEqual(payload["checkedCount"], 1)

    def test_apply_bulk_rules_updates_selected_group(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                assign_kaspi_pricing_group("велосипеды", "sku-1")
                assign_kaspi_pricing_group("самокаты", "sku-2")

                payload = apply_kaspi_pricing_bulk_rules(
                    group_query="велосипеды",
                    enabled=True,
                    min_price=6000,
                    max_price=7000,
                    step=1,
                )

                self.assertEqual(payload["updatedCount"], 1)
                self.assertEqual(payload["groupQuery"], "велосипеды")
                item = payload["items"][0]
                self.assertEqual(item["sku"], "sku-1")
                self.assertTrue(item["enabled"])
                self.assertEqual(item["step"], 1)
                self.assertEqual(item["minPrice"], 6000)
                self.assertEqual(item["maxPrice"], 7000)

    def test_refresh_market_snapshot_keeps_processing_when_one_card_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        },
                        {
                            "sku": "sku-2",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 180000,
                            "maxPrice": 210000,
                            "step": 1000,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-2/",
                        },
                    ]
                )

                def fake_fetch(url: str) -> dict[str, object]:
                    if url.endswith("/test-card-1/"):
                        raise KaspiPricingError("network fail")
                    return market_snapshot(190000)

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    side_effect=fake_fetch,
                ):
                    payload = refresh_kaspi_pricing_market_snapshot()

                first_item = next(item for item in payload["items"] if item["sku"] == "sku-1")
                second_item = next(item for item in payload["items"] if item["sku"] == "sku-2")
                self.assertEqual(first_item["monitorError"], "network fail")
                self.assertEqual(second_item["marketPrice"], 190000)
                self.assertEqual(second_item["suggestedPrice"], 189000)
                self.assertEqual(payload["checkedCount"], 2)
                self.assertEqual(payload["changedCount"], 1)

    def test_refresh_market_snapshot_uses_previous_suggested_price_as_current_price(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        }
                    ]
                )

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ):
                    first_payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")
                first_item = first_payload["items"][0]
                self.assertEqual(first_item["suggestedPrice"], 6200)
                self.assertEqual(first_payload["changedCount"], 1)

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(
                        6200,
                        seller="MiraCYL",
                        competitor_price=6300,
                    ),
                ):
                    second_payload = refresh_kaspi_pricing_market_snapshot(group_query="велосипеды")
                second_item = second_payload["items"][0]
                self.assertEqual(second_item["suggestedPrice"], 6200)
                self.assertEqual(second_payload["changedCount"], 0)
                self.assertEqual(second_payload["pendingChangedCount"], 1)

    def test_auto_cycle_run_now_refreshes_group_and_builds_full_feed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        },
                        {
                            "sku": "sku-2",
                            "group": "самокаты",
                            "enabled": True,
                            "minPrice": 180000,
                            "maxPrice": 210000,
                            "step": 1000,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-2/",
                        },
                    ]
                )

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ) as mocked_fetch, patch(
                    "backend.kaspi_pricing_push_service.run_kaspi_pricing_push_once",
                    return_value={
                        "pushedCount": 1,
                        "failedCount": 0,
                        "skippedCount": 0,
                        "lastError": "",
                    },
                ) as mocked_push:
                    status = run_kaspi_pricing_auto_cycle_now("велосипеды")

                self.assertEqual(mocked_fetch.call_count, 1)
                mocked_push.assert_called_once_with(
                    group_query="велосипеды",
                    max_items=200,
                    allow_browser_bootstrap=False,
                    allow_http_auth=False,
                )
                self.assertEqual(status["groupQuery"], "велосипеды")
                self.assertEqual(status["lastCheckedCount"], 1)
                self.assertEqual(status["lastChangedCount"], 1)
                self.assertEqual(status["lastPushedCount"], 1)
                self.assertEqual(status["status"], "stopped")
                self.assertTrue(feed_path.exists())
                xml_text = feed_path.read_text(encoding="utf-8")
                self.assertIn("<price>6200</price>", xml_text)
                self.assertIn('<cityprice cityId="750000000">193000</cityprice>', xml_text)

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ), patch(
                    "backend.kaspi_pricing_push_service.run_kaspi_pricing_push_once",
                    return_value={
                        "pushedCount": 0,
                        "failedCount": 0,
                        "skippedCount": 1,
                        "lastError": "",
                    },
                ):
                    second_status = run_kaspi_pricing_auto_cycle_now("велосипеды")

                self.assertEqual(second_status["lastChangedCount"], 1)
                self.assertEqual(second_status["lastNewChangedCount"], 0)

    def test_auto_cycle_cloud_feed_mode_mirrors_feed_without_seller_push(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch.dict(
                    "os.environ",
                    {
                        "KASPI_PRICING_CLOUD_FEED_MODE": "true",
                        "KASPI_PRICING_CLOUD_FEED_URL": "https://worker.example/feed.xml",
                    },
                    clear=False,
                ),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        }
                    ]
                )

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ), patch(
                    "backend.kaspi_pricing_service.mirror_kaspi_pricing_feed",
                    return_value={"feedUrl": "https://worker.example/feed.xml"},
                ) as mocked_mirror, patch(
                    "backend.kaspi_pricing_push_service.run_kaspi_pricing_push_once",
                ) as mocked_push:
                    status = run_kaspi_pricing_auto_cycle_now("велосипеды")

                mocked_push.assert_not_called()
                mocked_mirror.assert_called_once()
                self.assertIn("<price>6200</price>", mocked_mirror.call_args.args[0])
                self.assertEqual(status["lastPushedCount"], 1)
                self.assertEqual(status["lastPushFailedCount"], 0)
                self.assertEqual(status["lastFeedUrl"], "https://worker.example/feed.xml")

    def test_delete_group_clears_group_without_deleting_products(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {"sku": "sku-1", "group": "велосипеды", "enabled": True, "step": 100},
                        {"sku": "sku-2", "group": "самокаты", "enabled": True, "step": 100},
                    ]
                )

                payload = delete_kaspi_pricing_group("велосипеды")

                self.assertEqual(payload["deletedGroup"], "велосипеды")
                self.assertEqual(payload["deletedCount"], 1)
                self.assertNotIn("велосипеды", payload["groups"])
                self.assertIn("самокаты", payload["groups"])
                self.assertEqual(payload["counts"]["total"], 2)
                state = kaspi_pricing_service._load_state()
                product_by_sku = {item["sku"]: item for item in state["products"]}
                self.assertEqual(product_by_sku["sku-1"]["group"], "")
                self.assertEqual(product_by_sku["sku-2"]["group"], "самокаты")

    def test_auto_cycle_run_now_keeps_market_counts_when_push_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        }
                    ]
                )

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ), patch(
                    "backend.kaspi_pricing_push_service.run_kaspi_pricing_push_once",
                    side_effect=RuntimeError("Авторизация Kaspi не выполнена."),
                ):
                    status = run_kaspi_pricing_auto_cycle_now("велосипеды")

                self.assertEqual(status["status"], "error")
                self.assertIn("Авторизация Kaspi не выполнена", status["lastError"])
                self.assertEqual(status["lastCheckedCount"], 1)
                self.assertEqual(status["lastChangedCount"], 1)
                self.assertEqual(status["lastNewChangedCount"], 1)
                self.assertEqual(status["lastPushedCount"], 0)
                self.assertIsNotNone(status["lastFeedGeneratedAt"])
                self.assertTrue(feed_path.exists())

    def test_auto_cycle_run_now_defers_when_push_is_already_running(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {
                            "sku": "sku-1",
                            "group": "велосипеды",
                            "enabled": True,
                            "minPrice": 6200,
                            "maxPrice": 7000,
                            "step": 100,
                            "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                        }
                    ]
                )

                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    return_value=market_snapshot(6300),
                ), patch(
                    "backend.kaspi_pricing_push_service.get_kaspi_pricing_push_status",
                    return_value={"runInProgress": True, "status": "running"},
                ), patch(
                    "backend.kaspi_pricing_push_service.run_kaspi_pricing_push_once",
                ) as mocked_push:
                    status = run_kaspi_pricing_auto_cycle_now("велосипеды")

                mocked_push.assert_not_called()
                self.assertEqual(status["status"], "stopped")
                self.assertEqual(status["lastError"], "")
                self.assertEqual(status["lastCheckedCount"], 1)
                self.assertEqual(status["lastChangedCount"], 1)
                self.assertEqual(status["lastNewChangedCount"], 1)
                self.assertEqual(status["lastPushedCount"], 0)
                self.assertIsNotNone(status["lastFeedGeneratedAt"])
                self.assertTrue(feed_path.exists())

    def test_restore_auto_cycle_starts_persisted_group(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch(
                    "backend.kaspi_pricing_service.start_kaspi_pricing_auto_cycle",
                    return_value={"status": "waiting", "groupQuery": "велосипеды"},
                ) as mocked_start,
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                state = kaspi_pricing_service._load_state()
                state["autoCycle"] = {
                    "enabled": True,
                    "groupQuery": "велосипеды",
                    "intervalMinutes": 15,
                }
                kaspi_pricing_service._save_state(state)

                status = restore_kaspi_pricing_auto_cycle_if_configured()

                mocked_start.assert_called_once_with("велосипеды", 15)
                self.assertEqual(status["status"], "waiting")

    def test_start_auto_cycle_switches_waiting_group(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            loop_stop_events = []

            def fake_auto_loop(stop_event):
                loop_stop_events.append(stop_event)
                stop_event.wait(5)

            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
                patch(
                    "backend.kaspi_pricing_service._run_kaspi_pricing_auto_loop",
                    side_effect=fake_auto_loop,
                ),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                save_kaspi_pricing_products(
                    [
                        {"sku": "sku-1", "group": "велосипеды"},
                        {"sku": "sku-2", "group": "самокаты"},
                    ]
                )

                try:
                    first_status = kaspi_pricing_service.start_kaspi_pricing_auto_cycle(
                        "велосипеды",
                        15,
                    )
                    for _ in range(100):
                        if len(loop_stop_events) >= 1:
                            break
                        time.sleep(0.01)

                    second_status = kaspi_pricing_service.start_kaspi_pricing_auto_cycle(
                        "самокаты",
                        15,
                    )
                    for _ in range(100):
                        if len(loop_stop_events) >= 2:
                            break
                        time.sleep(0.01)
                finally:
                    kaspi_pricing_service.stop_kaspi_pricing_auto_cycle()

                self.assertEqual(first_status["groupQuery"], "велосипеды")
                self.assertEqual(second_status["groupQuery"], "самокаты")
                self.assertEqual(second_status["lastCheckedCount"], 0)
                self.assertGreaterEqual(len(loop_stop_events), 2)
                self.assertTrue(loop_stop_events[0].is_set())

    def test_build_feed_uses_suggested_price_for_city_prices(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_pricing_state.json"
            feed_path = Path(temp_dir) / "kaspi_pricefeed.xml"
            with (
                patch("backend.kaspi_pricing_service.KASPI_PRICING_STATE_PATH", state_path),
                patch("backend.kaspi_pricing_service.KASPI_PRICING_FEED_PATH", feed_path),
            ):
                import_kaspi_pricing_catalog(KASPI_XML)
                with patch(
                    "backend.kaspi_pricing_service._fetch_public_market_snapshot",
                    side_effect=[market_snapshot(6400), market_snapshot(190000)],
                ):
                    save_kaspi_pricing_products(
                        [
                            {
                                "sku": "sku-1",
                                "group": "A",
                                "enabled": True,
                                "minPrice": 6000,
                                "maxPrice": 7000,
                                "step": 100,
                                "publicCardUrl": "https://kaspi.kz/shop/p/test-card-1/",
                            },
                            {
                                "sku": "sku-2",
                                "group": "B",
                                "enabled": True,
                                "minPrice": 180000,
                                "maxPrice": 210000,
                                "step": 1000,
                                "publicCardUrl": "https://kaspi.kz/shop/p/test-card-2/",
                            },
                        ]
                    )
                    refresh_kaspi_pricing_market_snapshot()

                result = build_kaspi_pricing_feed()
                xml_text = feed_path.read_text(encoding="utf-8")

                self.assertEqual(result["itemCount"], 2)
                self.assertIn('<cityprice cityId="750000000">189000</cityprice>', xml_text)
                self.assertIn("<price>6300</price>", xml_text)

    def test_extract_market_price_from_schema_prefers_instock_offer(self) -> None:
        value = _extract_market_price_from_schema(
            {
                "offers": [
                    {"@type": "AggregateOffer", "lowPrice": None},
                    {"@type": "Offer", "price": "3180", "availability": "InStock"},
                ]
            }
        )

        self.assertEqual(value, 3180)

    def test_fetch_public_market_snapshot_returns_schema_fallback(self) -> None:
        with (
            patch("backend.kaspi_pricing_service._fetch_public_card_page", return_value="<html></html>"),
            patch("backend.kaspi_pricing_service.extract_product_code_from_url", return_value=None),
            patch(
                "backend.kaspi_pricing_service.extract_product_schema",
                return_value={"offers": {"@type": "Offer", "price": "3180", "availability": "InStock"}},
            ),
        ):
            snapshot = _fetch_public_market_snapshot("https://kaspi.kz/shop/p/test-card/")

        self.assertEqual(snapshot["marketPrice"], 3180)
        self.assertEqual(snapshot["competitorPrice"], 3180)
        self.assertEqual(snapshot["source"], "schema")

    def test_extract_market_snapshot_from_offers_detects_own_lowest_offer(self) -> None:
        snapshot = _extract_market_snapshot_from_offers(
            [
                {
                    "merchantName": "MiraCYL",
                    "merchantId": "30413341",
                    "merchantSku": "135011584_751386387",
                    "price": 78495.0,
                },
                {
                    "merchantName": "Aikids",
                    "merchantId": "14656042",
                    "merchantSku": "135011584_572509241",
                    "price": 78496.0,
                },
            ],
            "MiraCYL",
        )

        self.assertEqual(snapshot["marketPrice"], 78495)
        self.assertEqual(snapshot["marketSeller"], "MiraCYL")
        self.assertEqual(snapshot["competitorPrice"], 78496)
        self.assertEqual(snapshot["competitorSeller"], "Aikids")
        self.assertTrue(snapshot["ownOfferIsLowest"])
        self.assertEqual(snapshot["ownOfferPosition"], 1)
        self.assertEqual(snapshot["offerCount"], 2)

    def test_extract_market_snapshot_from_offers_detects_competitor_lowest_offer(self) -> None:
        snapshot = _extract_market_snapshot_from_offers(
            [
                {
                    "merchantName": "Aikids",
                    "merchantId": "14656042",
                    "merchantSku": "135011584_572509241",
                    "price": 78000.0,
                },
                {
                    "merchantName": "MiraCYL",
                    "merchantId": "30413341",
                    "merchantSku": "135011584_751386387",
                    "price": 78495.0,
                },
            ],
            "MiraCYL",
        )

        self.assertEqual(snapshot["marketPrice"], 78000)
        self.assertEqual(snapshot["marketSeller"], "Aikids")
        self.assertEqual(snapshot["competitorPrice"], 78000)
        self.assertEqual(snapshot["competitorSeller"], "Aikids")
        self.assertFalse(snapshot["ownOfferIsLowest"])
        self.assertEqual(snapshot["ownOfferPrice"], 78495)
        self.assertEqual(snapshot["ownOfferPosition"], 2)
        self.assertEqual(snapshot["offerCount"], 2)


if __name__ == "__main__":
    unittest.main()

