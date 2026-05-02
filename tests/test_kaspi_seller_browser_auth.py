from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.kaspi_seller_browser_auth import (
    IDMC_CONTINUE_URL,
    SELLER_PRODUCTS_URL,
    _build_api_from_browser_context,
    _seller_api_cookies_from_browser_cookies,
)


class FakePage:
    def __init__(self) -> None:
        self.goto_urls: list[str] = []

    def evaluate(self, _script: str) -> str:
        return "pytest-agent"

    def goto(self, url: str, **_kwargs) -> None:
        self.goto_urls.append(url)

    def wait_for_load_state(self, *_args, **_kwargs) -> None:
        return


class FakeContext:
    def cookies(self):
        return [
            {
                "name": "SESSION",
                "value": "abc",
                "domain": ".kaspi.kz",
                "path": "/",
            }
        ]


class FakeKaspiSellerApi:
    def __init__(self, context) -> None:
        self.context = context

    def resolve_default_store(self) -> tuple[str, str]:
        return "750000000", "store-1"


class KaspiSellerBrowserAuthTests(unittest.TestCase):
    def test_build_api_uses_light_redirect_without_opening_seller_spa(self) -> None:
        page = FakePage()
        redirect_url = "https://kaspi.kz/mc/redirect"

        with patch("backend.kaspi_seller_browser_auth.KaspiSellerApi", FakeKaspiSellerApi):
            api = _build_api_from_browser_context(
                page=page,
                context=FakeContext(),
                merchant_uid="30413341",
                city_id="",
                store_id="",
                redirect_url=redirect_url,
            )

        self.assertIn(redirect_url, page.goto_urls)
        self.assertNotIn(IDMC_CONTINUE_URL, page.goto_urls)
        self.assertNotIn(SELLER_PRODUCTS_URL, page.goto_urls)
        self.assertEqual(api.context.merchant_uid, "30413341")
        self.assertEqual(api.context.city_id, "750000000")
        self.assertEqual(api.context.store_id, "store-1")
        self.assertEqual(api.context.user_agent, "pytest-agent")

    def test_browser_cookies_are_aliased_for_seller_api_host(self) -> None:
        cookies = _seller_api_cookies_from_browser_cookies(
            [
                {
                    "name": "IDMC_SESSION",
                    "value": "abc",
                    "domain": "idmc.shop.kaspi.kz",
                    "path": "/",
                }
            ]
        )

        domains = {(item["name"], item["domain"]) for item in cookies}
        self.assertIn(("IDMC_SESSION", "idmc.shop.kaspi.kz"), domains)
        self.assertIn(("IDMC_SESSION", "mc.shop.kaspi.kz"), domains)


if __name__ == "__main__":
    unittest.main()
