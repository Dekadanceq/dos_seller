import unittest

from backend.wb_pipeline import PipelineValidationError, build_pipeline_preview, extract_nm_id


class ExtractNmIdTests(unittest.TestCase):
    def test_extracts_from_detail_url(self) -> None:
        nm_id, normalized, resolver = extract_nm_id(
            "https://www.wildberries.ru/catalog/277489653/detail.aspx"
        )
        self.assertEqual(nm_id, 277489653)
        self.assertEqual(
            normalized,
            "https://www.wildberries.ru/catalog/277489653/detail.aspx",
        )
        self.assertEqual(resolver, "catalog-path")

    def test_extracts_from_short_url(self) -> None:
        nm_id, normalized, resolver = extract_nm_id(
            "wildberries.ru/catalog/273783221"
        )
        self.assertEqual(nm_id, 273783221)
        self.assertEqual(
            normalized,
            "https://wildberries.ru/catalog/273783221/detail.aspx",
        )
        self.assertEqual(resolver, "catalog-path")

    def test_accepts_raw_nm_id(self) -> None:
        nm_id, normalized, resolver = extract_nm_id("305981523")
        self.assertEqual(nm_id, 305981523)
        self.assertEqual(
            normalized,
            "https://www.wildberries.ru/catalog/305981523/detail.aspx",
        )
        self.assertEqual(resolver, "raw-id")

    def test_rejects_non_wb_host(self) -> None:
        with self.assertRaises(PipelineValidationError):
            extract_nm_id("https://example.com/catalog/123456/detail.aspx")

    def test_accepts_global_wb_host(self) -> None:
        nm_id, normalized, resolver = extract_nm_id(
            "https://global.wildberries.ru/catalog/221973010/detail.aspx"
        )
        self.assertEqual(nm_id, 221973010)
        self.assertEqual(
            normalized,
            "https://global.wildberries.ru/catalog/221973010/detail.aspx",
        )
        self.assertEqual(resolver, "catalog-path")

    def test_preview_contains_fixed_rewrite_policy(self) -> None:
        preview = build_pipeline_preview("274981965")
        self.assertEqual(preview["rewritePolicy"]["sellerName"], "MiraCYL")
        self.assertEqual(preview["rewritePolicy"]["brand"], "без бренда")
        self.assertEqual(preview["nmId"], 274981965)


if __name__ == "__main__":
    unittest.main()
