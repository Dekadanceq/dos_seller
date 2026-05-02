import unittest
from unittest.mock import patch

from backend.wb_api import decode_wb_token, find_product_card_by_vendor_code


class DecodeWbTokenTests(unittest.TestCase):
    def test_decodes_scopes_from_realistic_token(self) -> None:
        token = (
            "eyJhbGciOiJFUzI1NiIsImtpZCI6IjIwMjYwMzAydjEiLCJ0eXAiOiJKV1QifQ."
            "eyJhY2MiOjEsImVudCI6MSwiZXhwIjoxNzkxNTIyOTA3LCJpZCI6IjAxOWQ3MzNkLTkwOGIt"
            "NzhkNi1iNzM1LTk5NGI3YzQ4MDg5MCIsImlpZCI6MTE4MzcwMDYwLCJvaWQiOjI1MDEyMDk2OCw"
            "icyI6MTYxMjYsInNpZCI6IjMyNDQ4ZDZkLTljMjAtNDk2OC05MDg3LThkNDI0ZGM3OGQzMyIsIn"
            "QiOmZhbHNlLCJ1aWQiOjExODM3MDA2MH0."
            "ve_nSHC3p_M-3MKaG1zIIlSbRKge5jN-TNzAJLKE5OhuN6nZp1KiOsIQrEG9SojrsFiwx_TdCzPb"
            "nf7C5Ktk_A"
        )
        decoded = decode_wb_token(token)
        self.assertEqual(decoded["tokenType"], "base")
        self.assertIn("content", decoded["scopes"])
        self.assertFalse(decoded["readOnly"])
        self.assertFalse(decoded["isTest"])

    @patch("backend.wb_api.list_product_cards")
    def test_find_product_card_by_vendor_code_returns_exact_match(self, mocked_list) -> None:
        mocked_list.return_value = {
            "cards": [
                {"vendorCode": "OTHER-1", "nmID": 1},
                {"vendorCode": "IZB-WB-221973010", "nmID": 2},
            ]
        }
        card = find_product_card_by_vendor_code("IZB-WB-221973010", attempts=1, delay_seconds=0)
        self.assertIsNotNone(card)
        self.assertEqual(card["nmID"], 2)


if __name__ == "__main__":
    unittest.main()
