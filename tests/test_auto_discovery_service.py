import unittest
from unittest.mock import patch

from backend.auto_discovery_service import (
    AUTO_DISCOVERY_BLOCKLIST_TERMS,
    discover_generic_catalog_urls,
    filter_discovery_candidates,
)


class AutoDiscoveryServiceTests(unittest.TestCase):
    def test_filter_discovery_candidates_skips_blocked_brand_terms(self) -> None:
        products = [
            {
                "id": 1,
                "name": "Наушники беспроводные для iPhone и Android",
                "brand": "",
                "supplier": "GenericStore",
                "entity": "наушники",
            },
            {
                "id": 2,
                "name": "AirPods 4",
                "brand": "Apple",
                "supplier": "BrandStore",
                "entity": "наушники",
            },
            {
                "id": 3,
                "name": "A.Pods Pro 2",
                "brand": "",
                "supplier": "CloneStore",
                "entity": "наушники",
            },
            {
                "id": 4,
                "name": "Air 2 для iPhone и Android",
                "brand": "",
                "supplier": "CloneStore",
                "entity": "наушники",
            },
        ]

        result = filter_discovery_candidates(products, "headphones")

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["nmId"], 1)
        self.assertIn("airpods", AUTO_DISCOVERY_BLOCKLIST_TERMS)

    @patch("backend.auto_discovery_service.fetch_public_search_results")
    @patch("backend.auto_discovery_service.collect_seen_catalog_nm_ids")
    def test_discover_generic_catalog_urls_returns_filtered_urls(
        self,
        mocked_collect_seen_catalog_nm_ids,
        mocked_fetch_search_results,
    ) -> None:
        mocked_collect_seen_catalog_nm_ids.return_value = {11}
        mocked_fetch_search_results.side_effect = [
            [
                {
                    "id": 11,
                    "name": "Наушники беспроводные для iPhone и Android",
                    "brand": "",
                    "supplier": "StoreA",
                    "entity": "наушники",
                    "subjectId": 593,
                    "subjectParentId": 6260,
                },
                {
                    "id": 12,
                    "name": "AirPods Pro",
                    "brand": "Apple",
                    "supplier": "StoreB",
                    "entity": "наушники",
                },
            ],
            [
                {
                    "id": 21,
                    "name": "Смарт часы для iphone android",
                    "brand": "",
                    "supplier": "StoreC",
                    "entity": "часы",
                    "subjectId": 123,
                    "subjectParentId": 456,
                }
            ],
        ]

        result = discover_generic_catalog_urls(category="both", limit=10)

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["skippedKnownCount"], 1)
        self.assertEqual(
            result["urls"],
            [
                "https://global.wildberries.ru/catalog/21/detail.aspx",
            ],
        )

    @patch("backend.auto_discovery_service.fetch_public_search_results")
    @patch("backend.auto_discovery_service.collect_seen_catalog_nm_ids")
    def test_discover_generic_catalog_urls_skips_explicit_excluded_ids(
        self,
        mocked_collect_seen_catalog_nm_ids,
        mocked_fetch_search_results,
    ) -> None:
        mocked_collect_seen_catalog_nm_ids.return_value = set()
        mocked_fetch_search_results.return_value = [
            {
                "id": 31,
                "name": "Наушники беспроводные для iPhone и Android",
                "brand": "",
                "supplier": "StoreA",
                "entity": "наушники",
            },
            {
                "id": 32,
                "name": "Наушники bluetooth для iphone",
                "brand": "",
                "supplier": "StoreB",
                "entity": "наушники",
            },
        ]

        result = discover_generic_catalog_urls(category="headphones", limit=10, excluded_nm_ids={31})

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["skippedKnownCount"], 1)
        self.assertEqual(
            result["urls"],
            [
                "https://global.wildberries.ru/catalog/32/detail.aspx",
            ],
        )


if __name__ == "__main__":
    unittest.main()
