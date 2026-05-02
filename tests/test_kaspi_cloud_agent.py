from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from unittest.mock import Mock

from tools import deploy_gcp_kaspi_agent
from tools import kaspi_cloud_agent


class KaspiCloudAgentTests(unittest.TestCase):
    def test_normalize_state_uses_auto_group_and_product_code_from_sku(self) -> None:
        state = kaspi_cloud_agent.normalize_state(
            {
                "merchantId": "30413341",
                "autoCycle": {"groupQuery": "V1"},
                "products": [
                    {
                        "sku": "135011584_751386387",
                        "model": "BMX",
                        "currentPrice": 78495,
                        "group": "V1",
                        "enabled": True,
                    }
                ],
            }
        )

        self.assertEqual(state["groupQuery"], "V1")
        self.assertEqual(state["products"][0]["productCode"], "135011584")
        self.assertEqual(state["products"][0]["step"], 100)

    def test_run_cycle_keeps_current_price_when_own_offer_is_only_offer(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            state_path = data_dir / "state.json"
            feed_path = data_dir / "feed.xml"
            status_path = data_dir / "status.json"
            state_path.write_text(
                json.dumps(
                    {
                        "company": "30413341",
                        "merchantId": "30413341",
                        "groupQuery": "V1",
                        "products": [
                            {
                                "sku": "135011584_751386387",
                                "model": "BMX",
                                "currentPrice": 6200,
                                "suggestedPrice": 6200,
                                "group": "V1",
                                "enabled": True,
                                "productCode": "135011584",
                                "minPrice": 6000,
                                "maxPrice": 7000,
                                "step": 100,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            with (
                patch.object(kaspi_cloud_agent, "STATE_PATH", state_path),
                patch.object(kaspi_cloud_agent, "FEED_PATH", feed_path),
                patch.object(kaspi_cloud_agent, "STATUS_PATH", status_path),
                patch.object(kaspi_cloud_agent, "send_telegram_status"),
                patch.object(
                    kaspi_cloud_agent,
                    "fetch_market_snapshot",
                    return_value={
                        "marketPrice": 6200,
                        "marketSeller": "MiraCYL",
                        "competitorPrice": None,
                        "competitorSeller": "",
                        "ownOfferPrice": 6200,
                        "ownOfferIsLowest": True,
                        "ownOfferPosition": 1,
                        "offerCount": 1,
                    },
                ),
            ):
                status = kaspi_cloud_agent.run_cycle("manual")

            updated = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(status["checkedCount"], 1)
            self.assertEqual(status["changedCount"], 0)
            self.assertEqual(updated["products"][0]["suggestedPrice"], 6200)

    def test_deploy_env_uses_requested_remote_dir(self) -> None:
        with patch.object(deploy_gcp_kaspi_agent, "read_local_env", return_value={}):
            env_lines = deploy_gcp_kaspi_agent.build_env_lines(
                "/home/user/custom",
                8081,
                "token",
                {"workerUrl": "https://worker.example", "adminToken": "worker-token"},
            )

        self.assertIn('KASPI_CLOUD_DATA_DIR="/home/user/custom/output"', env_lines)
        self.assertIn('PORT="8081"', env_lines)
        self.assertIn('KASPI_CLOUD_MIRROR_WORKER_URL="https://worker.example"', env_lines)

    def test_mirror_worker_feed_posts_generated_xml(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            feed_path = Path(temp_dir) / "feed.xml"
            feed_path.write_text("<?xml version=\"1.0\"?><kaspi_catalog/>", encoding="utf-8")
            with (
                patch.object(kaspi_cloud_agent, "FEED_PATH", feed_path),
                patch.dict(
                    "os.environ",
                    {
                        "KASPI_CLOUD_MIRROR_WORKER_URL": "https://worker.example",
                        "KASPI_CLOUD_MIRROR_WORKER_TOKEN": "secret",
                    },
                    clear=True,
                ),
                patch("urllib.request.urlopen") as mocked_urlopen,
            ):
                mocked_urlopen.return_value.__enter__.return_value = Mock()
                kaspi_cloud_agent.mirror_worker_feed({"status": "completed"})

            request = mocked_urlopen.call_args.args[0]
            self.assertEqual(request.full_url, "https://worker.example/mirror")
            self.assertEqual(request.headers["X-dos-seller-token"], "secret")

    def test_schema_fallback_marks_competitor_when_public_price_is_lower(self) -> None:
        html = """
        <script type="application/ld+json">
        {"@type":"Product","offers":{"@type":"Offer","price":"6 100"}}
        </script>
        """
        response = Mock()
        response.read.return_value = html.encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch("urllib.request.urlopen", return_value=response):
            snapshot = kaspi_cloud_agent.fetch_schema_market_snapshot(
                {"publicCardUrl": "https://kaspi.kz/shop/p/test-100500/", "currentPrice": 6200},
                "Kaspi offers HTTP 403",
            )

        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot["marketPrice"], 6100)
        self.assertEqual(snapshot["competitorPrice"], 6100)
        self.assertFalse(snapshot["ownOfferIsLowest"])


if __name__ == "__main__":
    unittest.main()
