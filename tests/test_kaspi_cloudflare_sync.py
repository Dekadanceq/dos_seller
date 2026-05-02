from __future__ import annotations

import unittest

from tools.kaspi_cloudflare_sync import build_worker_config_from_state


class KaspiCloudflareSyncTests(unittest.TestCase):
    def test_build_worker_config_uses_auto_group_and_keeps_full_catalog(self) -> None:
        payload = build_worker_config_from_state(
            {
                "company": "30413341",
                "merchantId": "30413341",
                "autoCycle": {"groupQuery": "V1"},
                "products": [
                    {
                        "sku": "135011584_751386387",
                        "model": "BMX",
                        "brand": "MiraCYL",
                        "currentPrice": 78495,
                        "suggestedPrice": 78490,
                        "minPrice": 70000,
                        "maxPrice": 90000,
                        "step": 1,
                        "group": "V1",
                        "enabled": True,
                        "publicCardUrl": "https://kaspi.kz/shop/p/test-135011584/",
                        "availabilities": [{"available": "yes", "storeId": "store-1", "stockCount": "10"}],
                    },
                    {
                        "sku": "sku-2",
                        "model": "Other",
                        "currentPrice": 1000,
                        "group": "",
                        "enabled": False,
                    },
                ],
            }
        )

        self.assertEqual(payload["groupQuery"], "V1")
        self.assertEqual(payload["merchantId"], "30413341")
        self.assertEqual(len(payload["products"]), 2)
        first = payload["products"][0]
        self.assertEqual(first["productCode"], "135011584")
        self.assertEqual(first["availabilities"][0]["storeId"], "store-1")

    def test_group_override_wins_over_auto_group(self) -> None:
        payload = build_worker_config_from_state(
            {"autoCycle": {"groupQuery": "old"}, "products": []},
            group_query="new",
        )

        self.assertEqual(payload["groupQuery"], "new")


if __name__ == "__main__":
    unittest.main()
