import socket
import unittest

from backend.wb_source import (
    _format_public_connection_error,
    _is_dns_resolution_error,
    apply_characteristics_override,
    build_sizes_summary,
    build_photo_urls,
    extract_characteristics,
    format_characteristics_text,
    get_basket_host_candidates,
    get_basket_host_index,
    get_storage_segments,
    infer_source_price,
    normalize_public_price,
    parse_characteristics_text,
)


class WBSourceHelpersTests(unittest.TestCase):
    def test_storage_segments_follow_observed_wb_pattern(self) -> None:
        self.assertEqual(get_storage_segments(277489653), (2774, 277489))
        self.assertEqual(get_storage_segments(98892471), (988, 98892))

    def test_basket_host_index_matches_observed_wb_sharding(self) -> None:
        self.assertEqual(get_basket_host_index(221973010), 15)
        self.assertEqual(get_basket_host_index(277489653), 17)
        self.assertEqual(get_basket_host_index(311133623), 19)

    def test_basket_host_candidates_start_with_predicted_host(self) -> None:
        candidates = get_basket_host_candidates(311133623)
        self.assertEqual(candidates[0], "https://basket-19.wbbasket.ru")
        self.assertIn("https://basket-18.wbbasket.ru", candidates)

    def test_photo_urls_are_built_from_basket_host(self) -> None:
        urls = build_photo_urls("https://basket-17.wbbasket.ru", 277489653, 2)
        self.assertEqual(
            urls,
            [
                "https://basket-17.wbbasket.ru/vol2774/part277489/277489653/images/big/1.webp",
                "https://basket-17.wbbasket.ru/vol2774/part277489/277489653/images/big/2.webp",
            ],
        )

    def test_extract_and_format_characteristics(self) -> None:
        grouped = [
            {
                "group_name": "Материалы",
                "options": [
                    {"name": "Материал изделия", "value": "хлопок", "charc_type": 1},
                ],
            },
            {
                "group_name": "Дополнительно",
                "options": [
                    {"name": "Комплектация", "value": "1 шт", "charc_type": 1},
                ],
            },
        ]
        extracted = extract_characteristics(grouped)
        self.assertEqual(len(extracted), 2)
        self.assertEqual(extracted[0]["name"], "Материал изделия")
        formatted = format_characteristics_text(extracted)
        self.assertIn("[Материалы] Материал изделия: хлопок", formatted)
        self.assertIn("[Дополнительно] Комплектация: 1 шт", formatted)

    def test_parse_and_apply_characteristics_override(self) -> None:
        parsed = parse_characteristics_text(
            "[Материалы] Материал изделия: хлопок\nКомплектация: 2 шт"
        )
        self.assertEqual(parsed[0]["group"], "Материалы")
        self.assertEqual(parsed[1]["name"], "Комплектация")

        bundle = {
            "template": {
                "subjectId": 10,
                "items": [
                    {"id": 1, "name": "Материал изделия", "required": True, "charcType": 1, "unitName": None, "maxCount": 1},
                    {"id": 2, "name": "Комплектация", "required": False, "charcType": 1, "unitName": None, "maxCount": 1},
                ],
            },
            "source": {
                "basketHost": "https://basket-01.wbbasket.ru",
                "characteristics": [{"group": "", "name": "Цвет", "value": "белый"}],
                "characteristicsCount": 1,
            },
            "characteristicsText": "Цвет: белый",
            "stages": [
                {"code": "source_card_fetch", "note": ""},
                {"code": "characteristics_normalization", "note": ""},
            ],
        }
        updated = apply_characteristics_override(bundle, "[Материалы] Материал изделия: хлопок")
        self.assertEqual(updated["source"]["characteristicsCount"], 1)
        self.assertEqual(updated["source"]["characteristics"][0]["name"], "Материал изделия")
        self.assertEqual(updated["template"]["matchedCount"], 1)
        self.assertIn("ручного редактирования", updated["stages"][1]["note"])

    def test_public_price_helpers_normalize_minor_units(self) -> None:
        sizes = build_sizes_summary(
            [
                {"origName": "0", "name": "", "price": {"product": 195000}},
                {"origName": "L", "name": "L", "price": {"product": 0}},
            ]
        )
        self.assertEqual(sizes[0]["sourcePrice"], 1950)
        self.assertEqual(normalize_public_price(709100), 7091)
        self.assertEqual(infer_source_price(sizes), 1950)

    def test_dns_error_helpers_are_explicit(self) -> None:
        error = socket.gaierror(11001, "getaddrinfo failed")
        self.assertTrue(_is_dns_resolution_error(error))
        message = _format_public_connection_error("card.wb.ru", error)
        self.assertIn("DNS не резолвит card.wb.ru", message)


if __name__ == "__main__":
    unittest.main()
