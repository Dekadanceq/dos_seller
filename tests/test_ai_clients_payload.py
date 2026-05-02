import unittest

from backend.ai_clients import (
    build_gemini_collage_payload,
    build_gemini_image_payload,
    build_gemini_text_payload,
)


class GeminiPayloadTests(unittest.TestCase):
    def test_image_payload_matches_expected_shape(self) -> None:
        payload = build_gemini_image_payload("ZmFrZQ==", "image/png", "Темный фон")
        self.assertEqual(payload["contents"][0]["role"], "user")
        self.assertEqual(payload["contents"][0]["parts"][0]["inline_data"]["mime_type"], "image/png")
        self.assertEqual(payload["contents"][0]["parts"][1]["text"].startswith("Используй входную фотографию"), True)
        self.assertNotIn("generationConfig", payload)

    def test_text_payload_requests_json_schema(self) -> None:
        payload = build_gemini_text_payload(
            "Набор полотенец",
            "Материал: хлопок",
            "Исходное описание карточки",
        )
        self.assertEqual(payload["contents"][0]["role"], "user")
        self.assertEqual(payload["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(payload["generationConfig"]["responseJsonSchema"]["type"], "object")
        self.assertIn("notes", payload["generationConfig"]["responseJsonSchema"]["properties"])
        self.assertIn("Новый бренд: без бренда", payload["contents"][0]["parts"][0]["text"])
        self.assertIn("Исходное описание карточки", payload["contents"][0]["parts"][0]["text"])

    def test_collage_payload_accepts_multiple_files_and_prompt(self) -> None:
        payload = build_gemini_collage_payload(
            [
                {"mimeType": "image/png", "data": "ZmFrZTE="},
                {"mimeType": "application/pdf", "data": "ZmFrZTI="},
            ],
            product_name="BMX велосипед",
            design_brief="светлый стиль",
        )

        parts = payload["contents"][0]["parts"]
        self.assertEqual(payload["contents"][0]["role"], "user")
        self.assertEqual(parts[0]["inline_data"]["mime_type"], "image/png")
        self.assertEqual(parts[1]["inline_data"]["mime_type"], "application/pdf")
        self.assertIn("2x2 коллаж", parts[2]["text"])
        self.assertIn("BMX велосипед", parts[2]["text"])
        self.assertIn("светлый стиль", parts[2]["text"])


if __name__ == "__main__":
    unittest.main()
