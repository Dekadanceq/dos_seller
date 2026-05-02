from __future__ import annotations

from http.cookiejar import Cookie
import unittest

from backend.kaspi_seller_http_auth import (
    KaspiSellerHttpLoginSession,
    build_code_prompt,
    extract_sms_code,
    normalize_kz_phone_number,
)


def _cookie(name: str, value: str, domain: str = ".kaspi.kz", path: str = "/") -> Cookie:
    return Cookie(
        version=0,
        name=name,
        value=value,
        port=None,
        port_specified=False,
        domain=domain,
        domain_specified=True,
        domain_initial_dot=domain.startswith("."),
        path=path,
        path_specified=True,
        secure=True,
        expires=None,
        discard=True,
        comment=None,
        comment_url=None,
        rest={},
        rfc2109=False,
    )


class KaspiSellerHttpAuthTests(unittest.TestCase):
    def test_phone_and_code_helpers(self) -> None:
        self.assertEqual(normalize_kz_phone_number("+7 777 777 77 77"), "+7 (777) 777-77-77")
        self.assertEqual(extract_sms_code("код 123456"), "123456")
        self.assertIn("Таймер: 60 секунд", build_code_prompt("+7 (777) 777-77-77"))

    def test_build_context_exports_cookiejar_for_seller_api(self) -> None:
        session = KaspiSellerHttpLoginSession()
        session.cookie_jar.set_cookie(_cookie("SESSION", "abc", ".kaspi.kz"))

        context = session.build_context(
            merchant_uid="30413341",
            city_id="750000000",
            store_id="30413341_PP1",
        )

        self.assertEqual(context.merchant_uid, "30413341")
        self.assertEqual(context.city_id, "750000000")
        self.assertEqual(context.store_id, "30413341_PP1")
        self.assertEqual(context.cookies[0]["name"], "SESSION")
        self.assertEqual(context.cookies[0]["domain"], ".kaspi.kz")

    def test_build_context_adds_seller_api_cookie_scope_for_idmc_cookies(self) -> None:
        session = KaspiSellerHttpLoginSession()
        session.cookie_jar.set_cookie(
            _cookie("IDMC_SESSION", "abc", "idmc.shop.kaspi.kz")
        )

        context = session.build_context(
            merchant_uid="30413341",
            city_id="750000000",
            store_id="30413341_PP1",
        )

        domains_by_name = {
            (item["name"], item["domain"])
            for item in context.cookies
        }
        self.assertIn(("IDMC_SESSION", "idmc.shop.kaspi.kz"), domains_by_name)
        self.assertIn(("IDMC_SESSION", "mc.shop.kaspi.kz"), domains_by_name)


if __name__ == "__main__":
    unittest.main()
