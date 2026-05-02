from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import backend.kaspi_pricing_seller_session as seller_session
from backend.kaspi_seller_api import KaspiSellerContext


class KaspiPricingSellerSessionTests(unittest.TestCase):
    def test_cached_context_survives_memory_reset_and_can_be_cleared(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = Path(temp_dir) / "seller_session.json"
            context = KaspiSellerContext(
                merchant_uid="30413341",
                city_id="750000000",
                store_id="store-1",
                user_agent="pytest-agent",
                cookies=(
                    {
                        "name": "sid",
                        "value": "abc",
                        "domain": ".kaspi.kz",
                        "path": "/",
                    },
                ),
            )
            with patch(
                "backend.kaspi_pricing_seller_session.KASPI_PRICING_SELLER_SESSION_PATH",
                session_path,
            ):
                seller_session._reset_kaspi_pricing_seller_session_for_tests()

                seller_session.cache_kaspi_pricing_seller_context(context)
                self.assertTrue(session_path.exists())

                with seller_session.KASPI_PRICING_SELLER_SESSION_LOCK:
                    seller_session.KASPI_PRICING_SELLER_CONTEXT = None
                seller_api = seller_session.build_cached_kaspi_pricing_seller_api()

                self.assertIsNotNone(seller_api)
                self.assertEqual("30413341", seller_api.context.merchant_uid)
                self.assertEqual("store-1", seller_api.context.store_id)

                seller_session.clear_kaspi_pricing_seller_context()

                self.assertFalse(session_path.exists())
                self.assertIsNone(seller_session.build_cached_kaspi_pricing_seller_api())


if __name__ == "__main__":
    unittest.main()
