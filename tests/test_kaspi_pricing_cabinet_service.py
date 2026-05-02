from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import backend.kaspi_pricing_cabinet_service as cabinet_service
from backend.kaspi_pricing_cabinet_service import (
    _reset_kaspi_pricing_cabinet_state_for_tests,
    _run_kaspi_pricing_cabinet_authorization,
    get_kaspi_pricing_cabinet_status,
)
from backend.kaspi_seller_api import KaspiSellerContext


class FakeDriver:
    def __init__(self) -> None:
        self.quit_called = False

    def quit(self) -> None:
        self.quit_called = True


class FakeSellerApi:
    def __init__(self) -> None:
        self.context = KaspiSellerContext(
            merchant_uid="30413341",
            city_id="750000000",
            store_id="store-1",
            user_agent="test-agent",
            cookies=(),
        )


class KaspiPricingCabinetServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._session_temp_dir = tempfile.TemporaryDirectory()
        self._session_path_patcher = patch(
            "backend.kaspi_pricing_seller_session.KASPI_PRICING_SELLER_SESSION_PATH",
            Path(self._session_temp_dir.name) / "seller_session.json",
        )
        self._session_path_patcher.start()
        _reset_kaspi_pricing_cabinet_state_for_tests()

    def tearDown(self) -> None:
        _reset_kaspi_pricing_cabinet_state_for_tests()
        self._session_path_patcher.stop()
        self._session_temp_dir.cleanup()

    def test_authorization_runner_sets_authorized_context(self) -> None:
        driver = FakeDriver()
        seller_api = FakeSellerApi()

        with (
            patch("backend.kaspi_pricing_cabinet_service._build_seller_driver", return_value=driver),
            patch("backend.kaspi_pricing_cabinet_service._build_seller_api", return_value=seller_api) as mocked_build_api,
        ):
            _run_kaspi_pricing_cabinet_authorization()

        status = get_kaspi_pricing_cabinet_status()
        self.assertEqual(status["status"], "authorized")
        self.assertEqual(status["merchantUid"], "30413341")
        self.assertEqual(status["cityId"], "750000000")
        self.assertEqual(status["storeId"], "store-1")
        self.assertEqual(status["lastError"], "")
        self.assertFalse(status["runInProgress"])
        self.assertTrue(driver.quit_called)
        mocked_build_api.assert_called_once_with(driver)

    def test_authorization_runner_records_failure(self) -> None:
        with patch(
            "backend.kaspi_pricing_cabinet_service._build_seller_driver",
            side_effect=RuntimeError("Chrome не запустился"),
        ):
            _run_kaspi_pricing_cabinet_authorization()

        status = get_kaspi_pricing_cabinet_status()
        self.assertEqual(status["status"], "failed")
        self.assertIn("Chrome не запустился", status["lastError"])
        self.assertFalse(status["runInProgress"])

    def test_status_marks_stalled_finished_thread_as_failed(self) -> None:
        class FinishedThread:
            def is_alive(self) -> bool:
                return False

        with cabinet_service.KASPI_PRICING_CABINET_LOCK:
            cabinet_service.KASPI_PRICING_CABINET_THREAD = FinishedThread()
            cabinet_service.KASPI_PRICING_CABINET_STATE.update(
                {
                    "status": "waiting_for_auth",
                    "runInProgress": True,
                    "lastError": "",
                }
            )

        status = get_kaspi_pricing_cabinet_status()
        self.assertEqual(status["status"], "failed")
        self.assertIn("остановилась", status["lastError"])
        self.assertFalse(status["runInProgress"])


if __name__ == "__main__":
    unittest.main()
