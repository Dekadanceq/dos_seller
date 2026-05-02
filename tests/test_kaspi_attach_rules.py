from __future__ import annotations

import unittest

from backend.kaspi_attach_rules import (
    KaspiFilterRules,
    build_candidate_evaluation,
    calculate_price,
    extract_brand_restriction,
    extract_merchant_uid,
    extract_personal_brand_name,
    extract_product_code,
    extract_product_code_from_url,
    extract_product_schema,
    is_personal_brand_restriction,
    parse_weight_grams,
    pick_active_pickup_point,
)


NECKLACE_HTML = """
<html>
  <head>
    <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Product",
        "id": "116404266",
        "productID": "116404266",
        "sku": "116404266",
        "brand": "Exclusive Italy",
        "name": "Колье Exclusive Italy вес 3.96 г золото",
        "category": "Колье ювелирные",
        "description": "Изготовленное из золота 585 пробы. Цвет металла - желтое золото. Вставка - без вставок."
      }
    </script>
  </head>
  <body>Код товара: 116404266</body>
</html>
"""

FIANIT_NECKLACE_HTML = """
<html>
  <head>
    <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Product",
        "id": "216404266",
        "productID": "216404266",
        "sku": "216404266",
        "brand": "Exclusive Italy",
        "name": "Колье Exclusive Italy вес 4.16 г золото",
        "category": "Колье ювелирные",
        "description": "Изготовленное из золота 585 пробы. Цвет металла - красное золото. Вставка - фианит."
      }
    </script>
  </head>
  <body>Код товара: 216404266</body>
</html>
"""

DIAMOND_NECKLACE_HTML = """
<html>
  <head>
    <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Product",
        "id": "316404266",
        "productID": "316404266",
        "sku": "316404266",
        "brand": "Exclusive Italy",
        "name": "Колье Exclusive Italy вес 4.26 г золото",
        "category": "Колье ювелирные",
        "description": "Изготовленное из золота 585 пробы. Цвет металла - желтое золото. Вставка - бриллиант."
      }
    </script>
  </head>
  <body>Код товара: 316404266</body>
</html>
"""


class KaspiAttachRulesTests(unittest.TestCase):
    def test_extract_product_code(self) -> None:
        self.assertEqual(extract_product_code("Код товара: 116404266"), "116404266")

    def test_extract_product_code_from_url(self) -> None:
        self.assertEqual(
            extract_product_code_from_url(
                "https://kaspi.kz/shop/p/test-model-116404266/?c=750000000"
            ),
            "116404266",
        )

    def test_extract_merchant_uid(self) -> None:
        self.assertEqual(extract_merchant_uid("ID - 30413341"), "30413341")

    def test_parse_weight_grams(self) -> None:
        self.assertEqual(parse_weight_grams("вес 7,5 г золото"), 7.5)

    def test_calculate_price(self) -> None:
        self.assertEqual(calculate_price(3.96, 80000), 316800)

    def test_extract_product_schema(self) -> None:
        schema = extract_product_schema(NECKLACE_HTML)
        self.assertIsNotNone(schema)
        assert schema is not None
        self.assertEqual(schema["sku"], "116404266")

    def test_build_candidate_evaluation_accepts_matching_necklace(self) -> None:
        rules = KaspiFilterRules()
        evaluation = build_candidate_evaluation(
            page_text="Код товара: 116404266",
            page_source=NECKLACE_HTML,
            source_url="https://kaspi.kz/shop/p/test-116404266/",
            rules=rules,
        )
        self.assertTrue(evaluation.eligible)
        self.assertEqual(evaluation.master_sku, "116404266")
        self.assertEqual(evaluation.price, 316800)

    def test_build_candidate_evaluation_rejects_wrong_color(self) -> None:
        rules = KaspiFilterRules(
            allowed_gold_colors=("красное золото",),
            use_marketplace_filters=False,
        )
        evaluation = build_candidate_evaluation(
            page_text="Код товара: 116404266",
            page_source=NECKLACE_HTML,
            source_url="https://kaspi.kz/shop/p/test-116404266/",
            rules=rules,
        )
        self.assertFalse(evaluation.eligible)
        self.assertIn("gold_color_not_allowed", evaluation.reasons)

    def test_build_candidate_evaluation_accepts_fianit_insert(self) -> None:
        rules = KaspiFilterRules()
        evaluation = build_candidate_evaluation(
            page_text="Код товара: 216404266",
            page_source=FIANIT_NECKLACE_HTML,
            source_url="https://kaspi.kz/shop/p/test-216404266/",
            rules=rules,
        )
        self.assertTrue(evaluation.eligible)
        self.assertEqual(evaluation.master_sku, "216404266")

    def test_build_candidate_evaluation_rejects_disallowed_insert(self) -> None:
        rules = KaspiFilterRules()
        evaluation = build_candidate_evaluation(
            page_text="Код товара: 316404266",
            page_source=DIAMOND_NECKLACE_HTML,
            source_url="https://kaspi.kz/shop/p/test-316404266/",
            rules=rules,
        )
        self.assertFalse(evaluation.eligible)
        self.assertIn("insert_not_allowed", evaluation.reasons)

    def test_build_candidate_evaluation_relies_on_marketplace_filters_for_color_and_proof(self) -> None:
        rules = KaspiFilterRules(use_marketplace_filters=True)
        evaluation = build_candidate_evaluation(
            page_text="Код товара: 116404266",
            page_source="""
            <html><head><script type="application/ld+json">
            {"@type":"Product","sku":"116404266","name":"Колье вес 3.96 г золото","category":"Колье ювелирные","description":"Без указания цвета и пробы. Вставка - без вставок."}
            </script></head><body>Код товара: 116404266</body></html>
            """,
            source_url="https://kaspi.kz/shop/p/test-116404266/",
            rules=rules,
        )
        self.assertTrue(evaluation.eligible)

    def test_detect_personal_brand_restriction(self) -> None:
        payload = {
            "valid": False,
            "errorOffers": [
                {
                    "errorType": "PERSONAL_BRAND",
                    "errorParams": {"BRAND_NAME": "Bau_Ken"},
                }
            ],
        }
        self.assertTrue(is_personal_brand_restriction(payload))
        self.assertEqual(extract_personal_brand_name(payload), "Bau_Ken")
        self.assertEqual(extract_brand_restriction(payload), "PERSONAL_BRAND")

    def test_extract_brand_restriction_supports_closed_and_restricted_brands(self) -> None:
        restricted_payload = {
            "valid": False,
            "errorOffers": [
                {
                    "errorType": "BRAND_RESTRICTED",
                    "errorParams": {"BRAND_NAME": "Qulan"},
                }
            ],
        }
        closed_payload = {
            "valid": False,
            "errorOffers": [
                {
                    "errorType": "BRAND_CLOSED",
                    "errorParams": {"BRAND_NAME": "КРАСЦВЕТМЕТ"},
                }
            ],
        }

        self.assertEqual(extract_brand_restriction(restricted_payload), "BRAND_RESTRICTED")
        self.assertEqual(extract_personal_brand_name(restricted_payload), "Qulan")
        self.assertEqual(extract_brand_restriction(closed_payload), "BRAND_CLOSED")
        self.assertEqual(extract_personal_brand_name(closed_payload), "КРАСЦВЕТМЕТ")

    def test_pick_active_pickup_point_prefers_city(self) -> None:
        payload = [
            {"id": "111", "pickupPoints": [{"name": "111_PP1", "active": True}]},
            {"id": "750000000", "pickupPoints": [{"name": "30413341_PP5", "active": True}]},
        ]
        self.assertEqual(
            pick_active_pickup_point(payload, "750000000"),
            ("750000000", "30413341_PP5"),
        )


if __name__ == "__main__":
    unittest.main()
