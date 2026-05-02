from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.ai_clients import build_test_png_base64
from backend.design_collage_service import (
    DesignCollageError,
    generate_design_collage,
    get_design_collage_file,
    normalize_collage_source_files,
    prepare_collage_gemini_files,
)


class DesignCollageServiceTests(unittest.TestCase):
    def test_normalize_accepts_images_and_pdf(self) -> None:
        mime_type, png_base64 = build_test_png_base64()
        normalized = normalize_collage_source_files(
            [
                {"name": "photo.png", "mimeType": mime_type, "data": png_base64},
                {"name": "source.pdf", "mimeType": "application/pdf", "data": "JVBERi0xLjQ="},
            ]
        )

        self.assertEqual(len(normalized), 2)
        self.assertEqual(normalized[0]["mimeType"], "image/png")
        self.assertEqual(normalized[1]["mimeType"], "application/pdf")
        self.assertNotEqual(normalized[0]["sizeBytes"], 0)

    def test_normalize_rejects_unknown_mime_type(self) -> None:
        with self.assertRaises(DesignCollageError):
            normalize_collage_source_files(
                [{"name": "notes.txt", "mimeType": "text/plain", "data": "ZmFrZQ=="}]
            )

    def test_prepare_pdf_falls_back_to_raw_pdf_when_render_fails(self) -> None:
        source_files = normalize_collage_source_files(
            [{"name": "source.pdf", "mimeType": "application/pdf", "data": "JVBERi0xLjQ="}]
        )

        prepared = prepare_collage_gemini_files(source_files)

        self.assertEqual(prepared[0]["mimeType"], "application/pdf")

    def test_generate_design_collage_saves_result_file(self) -> None:
        mime_type, png_base64 = build_test_png_base64()
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_dir = Path(tmp_dir)
            with (
                patch("backend.design_collage_service.COLLAGE_OUTPUT_DIR", output_dir),
                patch("backend.design_collage_service.generate_design_collage_with_gemini") as mocked_generate,
            ):
                mocked_generate.return_value = {
                    "mimeType": "image/png",
                    "data": png_base64,
                    "model": "gemini-test",
                    "usedPrompt": "prompt",
                }

                result = generate_design_collage(
                    [{"name": "photo.png", "mimeType": mime_type, "data": png_base64}],
                    product_name="BMX",
                    design_brief="brief",
                )
                saved_payload, saved_mime_type, safe_name = get_design_collage_file(result["filename"])

        self.assertEqual(result["status"], "generated")
        self.assertTrue(result["imageUrl"].startswith("/api/design-collage/file/"))
        self.assertEqual(result["downloadUrl"], f'{result["imageUrl"]}?download=1')
        self.assertEqual(result["sourceFiles"][0]["name"], "photo.png")
        self.assertNotIn("data", result["sourceFiles"][0])
        self.assertEqual(saved_mime_type, "image/png")
        self.assertEqual(safe_name, result["filename"])
        self.assertGreater(len(saved_payload), 0)
        mocked_generate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
