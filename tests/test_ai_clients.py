import http.client
import unittest
from unittest.mock import patch

from backend.ai_clients import AIRequestError, _http_post_json, generate_product_copy
from backend.config import AppConfig


class AIClientTransportTests(unittest.TestCase):
    def test_http_post_json_wraps_remote_disconnect(self) -> None:
        with patch(
            "urllib.request.urlopen",
            side_effect=http.client.RemoteDisconnected("Remote end closed connection without response"),
        ):
            with self.assertRaises(AIRequestError) as ctx:
                _http_post_json(
                    "https://example.com",
                    {"Content-Type": "application/json"},
                    {"ping": "pong"},
                )
        self.assertIn("Gemini закрыл соединение без ответа", str(ctx.exception))

    def test_generate_product_copy_uses_gemini_when_selected(self) -> None:
        config = AppConfig(
            text_provider="gemini",
            openai_api_key=None,
            openai_text_model="gpt-5.4",
            gemini_api_key="gemini-key",
            gemini_text_model="gemini-2.5-flash",
            gemini_image_model="gemini-3.1-flash-image-preview",
            wb_api_token=None,
        )
        response_payload = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": (
                                    '{"title":"Набор полотенец","description":"Мягкий текст без бренда",'
                                    '"notes":["Характеристик достаточно"]}'
                                )
                            }
                        ]
                    }
                }
            ]
        }

        with (
            patch("backend.ai_clients.load_config", return_value=config),
            patch("backend.ai_clients._http_post_json", return_value=response_payload),
        ):
            result = generate_product_copy(
                "StoreX BrandX",
                "Материал: хлопок",
                "Исходное описание карточки",
            )

        self.assertEqual(result["model"], "gemini-2.5-flash")
        self.assertEqual(result["title"], "Набор полотенец")
        self.assertIn("без бренда", result["description"])


if __name__ == "__main__":
    unittest.main()
