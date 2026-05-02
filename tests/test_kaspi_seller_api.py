from __future__ import annotations

from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from backend.kaspi_seller_api import (
    KaspiSellerApi,
    KaspiSellerApiAuthRequiredError,
    KaspiSellerApiError,
    KaspiSellerContext,
)


def _build_api() -> KaspiSellerApi:
    return KaspiSellerApi(
        KaspiSellerContext(
            merchant_uid="30413341",
            city_id="750000000",
            store_id="30413341_PP5",
            user_agent="pytest-agent",
            cookies=(),
        )
    )


class KaspiSellerApiTests(unittest.TestCase):
    def test_request_text_retries_temporary_network_error(self) -> None:
        api = _build_api()
        response = Mock()
        response.read.return_value = b'{"valid": true}'
        context_manager = Mock()
        context_manager.__enter__ = Mock(return_value=response)
        context_manager.__exit__ = Mock(return_value=None)

        with (
            patch(
                "backend.kaspi_seller_api.urlopen",
                side_effect=[URLError("timeout"), context_manager],
            ) as mocked_urlopen,
            patch("backend.kaspi_seller_api.time.sleep") as mocked_sleep,
        ):
            payload = api.validate_link_candidate("116404266")

        self.assertEqual(payload["valid"], True)
        self.assertEqual(mocked_urlopen.call_count, 2)
        mocked_sleep.assert_called_once()

    def test_request_text_raises_kaspi_error_after_retry_budget(self) -> None:
        api = _build_api()
        with (
            patch(
                "backend.kaspi_seller_api.urlopen",
                side_effect=URLError("timeout"),
            ) as mocked_urlopen,
            patch("backend.kaspi_seller_api.time.sleep") as mocked_sleep,
        ):
            with self.assertRaises(KaspiSellerApiError) as context:
                api.validate_link_candidate("116404266")

        self.assertIn("Kaspi seller API did not respond", str(context.exception))
        self.assertEqual(mocked_urlopen.call_count, 3)
        self.assertEqual(mocked_sleep.call_count, 2)

    def test_request_text_raises_auth_required_for_http_401(self) -> None:
        api = _build_api()
        http_error = HTTPError(
            url="https://mc.shop.kaspi.kz/offer-validation-api/merchant/offer/validate/v2",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=BytesIO(b"https://idmc.shop.kaspi.kz/login"),
        )

        try:
            with patch("backend.kaspi_seller_api.urlopen", side_effect=http_error):
                with self.assertRaises(KaspiSellerApiAuthRequiredError):
                    api.validate_link_candidate("116404266")
        finally:
            http_error.close()

    def test_upload_price_and_stock_sends_pricefeed_payload(self) -> None:
        api = _build_api()
        response = Mock()
        response.read.return_value = b'{"accepted": true}'
        context_manager = Mock()
        context_manager.__enter__ = Mock(return_value=response)
        context_manager.__exit__ = Mock(return_value=None)

        with patch("backend.kaspi_seller_api.urlopen", return_value=context_manager) as mocked_urlopen:
            payload = api.upload_price_and_stock(
                sku="sku-1",
                model="Товар 1",
                price=6200,
                stock_count=10,
            )

        request = mocked_urlopen.call_args.args[0]
        request_payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["accepted"], True)
        self.assertIn("/pricefeed/upload/merchant/process", request.full_url)
        self.assertEqual(request_payload["merchantUid"], "30413341")
        self.assertEqual(request_payload["sku"], "sku-1")
        self.assertEqual(request_payload["cityPrices"], [{"cityId": "750000000", "value": 6200}])
        self.assertEqual(
            request_payload["availabilities"],
            [{"available": "yes", "storeId": "30413341_PP5", "stockCount": 10}],
        )


if __name__ == "__main__":
    unittest.main()
