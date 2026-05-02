from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.config import ConfigError, load_config, parse_chat_ids


class ConfigTests(unittest.TestCase):
    def test_parse_chat_ids_accepts_comma_separated_integers(self) -> None:
        self.assertEqual(parse_chat_ids("123, 456,789"), (123, 456, 789))

    def test_parse_chat_ids_rejects_non_integer_value(self) -> None:
        with self.assertRaises(ConfigError):
            parse_chat_ids("123,abc")

    def test_load_config_reads_telegram_settings(self) -> None:
        with (
            patch("backend.config.load_env_file", return_value={
                "TEXT_PROVIDER": "gemini",
                "KASPI_API_TOKEN": "kaspi-token",
                "TELEGRAM_BOT_TOKEN": "telegram-token",
                "TELEGRAM_CHAT_IDS": "111,222",
            }),
            patch.dict("os.environ", {}, clear=True),
        ):
            config = load_config()

        self.assertEqual(config.kaspi_api_token, "kaspi-token")
        self.assertEqual(config.telegram_bot_token, "telegram-token")
        self.assertEqual(config.telegram_chat_ids, (111, 222))


if __name__ == "__main__":
    unittest.main()
