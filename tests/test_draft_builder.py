import unittest

from backend.draft_builder import (
    DraftOverrides,
    build_update_payload,
    build_sizes_draft,
    build_upload_value,
    build_vendor_code,
    fit_description_to_wb_limit,
    generate_local_description,
    infer_dimensions,
    sanitize_title,
)


class DraftBuilderTests(unittest.TestCase):
    def test_sanitize_title_removes_brand_and_supplier_and_truncates(self) -> None:
        title = sanitize_title(
            "ProPetStoreez Поводок рулетка для собак 3 м до 15 кг",
            "ProPetStoreez",
            "ProPetStoreez",
            "Поводки",
        )
        self.assertEqual(title, "Поводок рулетка для собак 3 м до 15 кг")

    def test_build_upload_value_splits_multi_text_values(self) -> None:
        value = build_upload_value(
            "темно-синий; белый",
            {"charcType": 1, "maxCount": 3},
        )
        self.assertEqual(value, ["темно-синий", "белый"])

    def test_build_upload_value_extracts_numeric_value(self) -> None:
        value = build_upload_value(
            "20.5 Гц",
            {"charcType": 4, "maxCount": 1},
        )
        self.assertEqual(value, 20.5)

    def test_generate_local_description_uses_characteristics(self) -> None:
        description = generate_local_description(
            {
                "subjectName": "Поводки",
                "characteristics": [
                    {"name": "Материал изделия", "value": "нейлон"},
                    {"name": "Комплектация", "value": "1 шт"},
                ],
            },
            "Поводок рулетка для собак",
        )
        self.assertIn("Поводок рулетка для собак.", description)
        self.assertIn("Материал: нейлон.", description)
        self.assertIn("Комплектация: 1 шт.", description)

    def test_vendor_code_is_deterministic(self) -> None:
        self.assertEqual(build_vendor_code(277489653), "IZB-WB-277489653")

    def test_build_sizes_draft_uses_effective_price(self) -> None:
        sizes = build_sizes_draft(
            {
                "nmId": 1,
                "subjectId": 2,
                "sizesSummary": [{"techSize": "0", "wbSize": "", "sourcePrice": 1950}],
            },
            1950,
        )
        self.assertEqual(sizes[0]["price"], 1950)
        self.assertTrue(sizes[0]["skus"])

    def test_fit_description_to_wb_limit_truncates_to_safe_length(self) -> None:
        description = ("Это длинное описание. " * 160).strip()
        fitted, trimmed, limit = fit_description_to_wb_limit(description, 593)
        self.assertTrue(trimmed)
        self.assertEqual(limit, 2000)
        self.assertLessEqual(len(fitted), 2000)

    def test_build_update_payload_uses_existing_nm_and_chrt_ids(self) -> None:
        payload = build_update_payload(
            {
                "nmID": 957293421,
                "imtID": 1514739571,
                "subjectID": 593,
                "sizes": [
                    {
                        "chrtID": 1436855669,
                        "techSize": "0",
                        "wbSize": "",
                        "skus": ["2050374354627"],
                    }
                ],
            },
            {
                "source": {"subjectId": 593},
                "draft": {
                    "vendorCode": "IZB-WB-386297939",
                    "brand": "без бренда",
                    "title": "Наушники",
                    "description": "Описание",
                    "dimensions": {
                        "length": 20,
                        "width": 10,
                        "height": 5,
                        "weightBrutto": 0.5,
                    },
                    "characteristics": [
                        {
                            "status": "mapped",
                            "templateId": 14177449,
                            "uploadValue": ["белый"],
                        }
                    ],
                    "sizes": [{"price": 18900, "skus": ["NEW"], "techSize": "", "wbSize": ""}],
                },
            },
        )

        self.assertEqual(payload[0]["nmID"], 957293421)
        self.assertEqual(payload[0]["vendorCode"], "IZB-WB-386297939")
        self.assertEqual(payload[0]["characteristics"], [{"id": 14177449, "value": ["белый"]}])
        self.assertEqual(
            payload[0]["sizes"],
            [{"chrtID": 1436855669, "techSize": "0", "skus": ["2050374354627"]}],
        )

    def test_infer_dimensions_keeps_kilograms_as_kilograms(self) -> None:
        dimensions = infer_dimensions(
            [{"name": "Вес с упаковкой (кг)", "value": "0.273 кг"}],
            DraftOverrides(),
        )
        self.assertEqual(dimensions["weightBrutto"], 0.273)

    def test_infer_dimensions_converts_grams_to_kilograms(self) -> None:
        dimensions = infer_dimensions(
            [{"name": "Вес с упаковкой (г)", "value": "273 г"}],
            DraftOverrides(),
        )
        self.assertEqual(dimensions["weightBrutto"], 0.273)


if __name__ == "__main__":
    unittest.main()
