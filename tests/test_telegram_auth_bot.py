from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch

from backend.config import AppConfig
from backend.telegram_auth_bot import (
    TelegramAuthBot,
    TelegramBotError,
    TelegramCallbackQuery,
    TelegramIncomingMessage,
    build_telegram_auth_bot,
    parse_callback_query,
    parse_text_message,
)


def _context_manager_for_payload(payload: dict) -> Mock:
    response = Mock()
    response.read.return_value = json.dumps(payload).encode("utf-8")
    context_manager = Mock()
    context_manager.__enter__ = Mock(return_value=response)
    context_manager.__exit__ = Mock(return_value=None)
    return context_manager


class TelegramAuthBotTests(unittest.TestCase):
    def test_send_message_posts_to_telegram_api(self) -> None:
        bot = TelegramAuthBot("token-123", allowed_chat_ids=(111,))
        with patch(
            "backend.telegram_auth_bot.urlopen",
            return_value=_context_manager_for_payload({"ok": True, "result": {"message_id": 7}}),
        ) as mocked_urlopen:
            result = bot.send_message(111, "test")

        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.telegram.org/bottoken-123/sendMessage")
        self.assertEqual(json.loads(request.data.decode("utf-8")), {"chat_id": 111, "text": "test"})
        self.assertEqual(result["message_id"], 7)

    def test_send_message_can_include_inline_keyboard(self) -> None:
        bot = TelegramAuthBot("token-123", allowed_chat_ids=(111,))
        reply_markup = {
            "inline_keyboard": [[{"text": "Проверить группу", "callback_data": "kp:check:1"}]]
        }
        with patch(
            "backend.telegram_auth_bot.urlopen",
            return_value=_context_manager_for_payload({"ok": True, "result": {"message_id": 7}}),
        ) as mocked_urlopen:
            bot.send_message(111, "test", reply_markup=reply_markup)

        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(
            json.loads(request.data.decode("utf-8")),
            {"chat_id": 111, "text": "test", "reply_markup": reply_markup},
        )

    def test_delete_message_posts_to_telegram_api(self) -> None:
        bot = TelegramAuthBot("token-123", allowed_chat_ids=(111,))
        with patch(
            "backend.telegram_auth_bot.urlopen",
            return_value=_context_manager_for_payload({"ok": True, "result": True}),
        ) as mocked_urlopen:
            result = bot.delete_message(111, 77)

        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.telegram.org/bottoken-123/deleteMessage")
        self.assertEqual(json.loads(request.data.decode("utf-8")), {"chat_id": 111, "message_id": 77})
        self.assertTrue(result)

    def test_wait_for_allowed_text_message_skips_other_chat_ids(self) -> None:
        bot = TelegramAuthBot("token-123", allowed_chat_ids=(222,))
        updates = [
            {
                "update_id": 1,
                "message": {
                    "text": "ignored",
                    "chat": {"id": 111},
                    "from": {"id": 1111, "username": "ignored-user"},
                },
            },
            {
                "update_id": 2,
                "message": {
                    "text": "77011234567",
                    "chat": {"id": 222},
                    "from": {"id": 2222, "username": "allowed-user", "first_name": "Allowed"},
                },
            },
        ]
        with (
            patch.object(bot, "get_updates", return_value=updates),
            patch("backend.telegram_auth_bot.time.sleep"),
        ):
            message = bot.wait_for_allowed_text_message(
                timeout_seconds=1,
                poll_timeout_seconds=0,
                poll_interval_seconds=0,
            )

        self.assertIsInstance(message, TelegramIncomingMessage)
        self.assertEqual(message.chat_id, 222)
        self.assertEqual(message.text, "77011234567")
        self.assertEqual(message.user_id, 2222)
        self.assertEqual(message.username, "allowed-user")

    def test_build_telegram_auth_bot_returns_none_without_token(self) -> None:
        config = AppConfig(
            text_provider="gemini",
            openai_api_key=None,
            openai_text_model="gpt-5.4",
            gemini_api_key=None,
            gemini_text_model="gemini-2.5-flash",
            gemini_image_model="gemini-3.1-flash-image-preview",
            wb_api_token=None,
        )
        self.assertIsNone(build_telegram_auth_bot(config))

    def test_parse_text_message_returns_none_for_non_text_update(self) -> None:
        self.assertIsNone(parse_text_message({"update_id": 1, "callback_query": {}}))

    def test_parse_text_message_extracts_reply_metadata(self) -> None:
        message = parse_text_message(
            {
                "update_id": 9,
                "message": {
                    "text": "+7 777 777 77 77",
                    "chat": {"id": 8061092395},
                    "from": {"id": 7001, "username": "seller-user", "first_name": "Seller"},
                    "reply_to_message": {"message_id": 44},
                },
            }
        )

        self.assertIsNotNone(message)
        assert message is not None
        self.assertEqual(message.user_id, 7001)
        self.assertEqual(message.reply_to_message_id, 44)

    def test_parse_callback_query_extracts_button_metadata(self) -> None:
        callback = parse_callback_query(
            {
                "update_id": 10,
                "callback_query": {
                    "id": "callback-1",
                    "data": "kp:check:1",
                    "from": {"id": 7001, "username": "seller-user", "first_name": "Seller"},
                    "message": {
                        "message_id": 55,
                        "chat": {"id": 8061092395},
                    },
                },
            }
        )

        self.assertIsInstance(callback, TelegramCallbackQuery)
        assert callback is not None
        self.assertEqual(callback.chat_id, 8061092395)
        self.assertEqual(callback.callback_query_id, "callback-1")
        self.assertEqual(callback.data, "kp:check:1")
        self.assertEqual(callback.message_id, 55)

    def test_get_updates_raises_for_unsuccessful_payload(self) -> None:
        bot = TelegramAuthBot("token-123")
        with patch(
            "backend.telegram_auth_bot.urlopen",
            return_value=_context_manager_for_payload({"ok": False, "result": []}),
        ):
            with self.assertRaises(TelegramBotError):
                bot.get_updates()


if __name__ == "__main__":
    unittest.main()
