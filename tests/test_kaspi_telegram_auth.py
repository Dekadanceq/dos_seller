from __future__ import annotations

import unittest
from unittest.mock import ANY, Mock, patch

from backend.kaspi_telegram_auth import (
    CODE_REPLY_TIMEOUT_SECONDS,
    CODE_TTL_SECONDS,
    _is_direct_auth_message,
    build_code_prompt,
    build_phone_prompt,
    extract_sms_code,
    normalize_kz_phone_number,
    try_restore_kaspi_authorization_via_telegram,
)
from backend.telegram_auth_bot import TelegramIncomingMessage


class KaspiTelegramAuthTests(unittest.TestCase):
    def test_build_phone_prompt_contains_reply_template(self) -> None:
        prompt = build_phone_prompt("Kaspi seller требует повторную авторизацию.")
        self.assertIn("Ответьте на это сообщение номером", prompt)
        self.assertIn("+7 777 777 77 77", prompt)
        self.assertIn("номер +7 777 777 77 77", prompt)

    def test_build_code_prompt_contains_phone_and_template(self) -> None:
        prompt = build_code_prompt("+7 (777) 777-77-77")
        self.assertIn("+7 (777) 777-77-77", prompt)
        self.assertIn("SMS-кодом из 6 цифр", prompt)
        self.assertIn("код 123456", prompt)
        self.assertIn(f"Таймер: {CODE_TTL_SECONDS} секунд", prompt)
        self.assertEqual(CODE_REPLY_TIMEOUT_SECONDS, float(CODE_TTL_SECONDS))

    def test_normalize_kz_phone_number_accepts_space_format(self) -> None:
        self.assertEqual(
            normalize_kz_phone_number("+7 777 777 77 77"),
            "+7 (777) 777-77-77",
        )

    def test_extract_sms_code_finds_six_digits(self) -> None:
        self.assertEqual(extract_sms_code("Код: 375580"), "375580")
        self.assertIsNone(extract_sms_code("Код: 12345"))

    def test_is_direct_auth_message_accepts_phone_and_code_commands(self) -> None:
        self.assertTrue(_is_direct_auth_message("номер +7 777 777 77 77"))
        self.assertTrue(_is_direct_auth_message("код 123456"))
        self.assertTrue(_is_direct_auth_message("+7 777 777 77 77"))
        self.assertFalse(_is_direct_auth_message("привет"))

    @patch("backend.kaspi_telegram_auth._complete_login_redirect")
    @patch("backend.kaspi_telegram_auth._submit_login_code", return_value=200)
    @patch("backend.kaspi_telegram_auth._submit_login_phone", return_value=200)
    @patch("backend.kaspi_telegram_auth._wait_for_code_reply")
    @patch("backend.kaspi_telegram_auth._wait_for_phone_reply")
    @patch("backend.kaspi_telegram_auth._broadcast_phone_prompt", return_value={8061092395: 101})
    @patch("backend.kaspi_telegram_auth._get_next_update_offset", return_value=500)
    @patch("backend.kaspi_telegram_auth.build_telegram_auth_bot")
    @patch("backend.kaspi_telegram_auth._resume_kaspi_pricing_telegram_polling")
    @patch("backend.kaspi_telegram_auth._pause_kaspi_pricing_telegram_polling", return_value=True)
    def test_try_restore_authorization_uses_phone_then_code_flow(
        self,
        mocked_pause_pricing_polling: Mock,
        mocked_resume_pricing_polling: Mock,
        mocked_build_bot: Mock,
        _mocked_offset: Mock,
        _mocked_broadcast: Mock,
        mocked_wait_phone: Mock,
        mocked_wait_code: Mock,
        mocked_submit_phone: Mock,
        mocked_submit_code: Mock,
        mocked_complete_redirect: Mock,
    ) -> None:
        bot = Mock()
        bot.send_message.side_effect = [
            {"message_id": 202},
            {"message_id": 303},
        ]
        mocked_build_bot.return_value = bot
        phone_message = TelegramIncomingMessage(
            update_id=501,
            chat_id=8061092395,
            text="+7 777 777 77 77",
            user_id=7001,
            username="seller-user",
            first_name="Seller",
            reply_to_message_id=101,
        )
        code_message = TelegramIncomingMessage(
            update_id=502,
            chat_id=8061092395,
            text="726481",
            user_id=7001,
            username="seller-user",
            first_name="Seller",
            reply_to_message_id=202,
        )
        mocked_wait_phone.return_value = ("+7 (777) 777-77-77", phone_message, 502)
        mocked_wait_code.return_value = ("726481", code_message, 503)

        driver = Mock()
        result = try_restore_kaspi_authorization_via_telegram(
            driver,
            "Kaspi seller требует повторную авторизацию.",
        )

        self.assertTrue(result)
        mocked_submit_phone.assert_called_once_with(driver, "+7 (777) 777-77-77")
        mocked_submit_code.assert_called_once_with(driver, "726481")
        mocked_complete_redirect.assert_called_once_with(driver)
        self.assertEqual(bot.send_message.call_args_list[0].args[0], 8061092395)
        self.assertIn("Номер +7 (777) 777-77-77 принят.", bot.send_message.call_args_list[0].args[1])
        self.assertIn("Авторизация Kaspi успешно пройдена", bot.send_message.call_args_list[1].args[1])
        self.assertEqual(len(bot.send_message.call_args_list), 2)
        mocked_pause_pricing_polling.assert_called_once_with()
        mocked_resume_pricing_polling.assert_called_once_with()

    @patch("backend.kaspi_telegram_auth._wait_for_phone_reply", return_value=None)
    @patch("backend.kaspi_telegram_auth._broadcast_phone_prompt", return_value={8061092395: 101})
    @patch("backend.kaspi_telegram_auth._get_next_update_offset", return_value=500)
    @patch("backend.kaspi_telegram_auth.build_telegram_auth_bot")
    @patch("backend.kaspi_telegram_auth._resume_kaspi_pricing_telegram_polling")
    @patch("backend.kaspi_telegram_auth._pause_kaspi_pricing_telegram_polling", return_value=True)
    def test_try_restore_authorization_resumes_pricing_polling_after_timeout(
        self,
        mocked_pause_pricing_polling: Mock,
        mocked_resume_pricing_polling: Mock,
        mocked_build_bot: Mock,
        _mocked_offset: Mock,
        _mocked_broadcast: Mock,
        _mocked_wait_phone: Mock,
    ) -> None:
        mocked_build_bot.return_value = Mock()

        result = try_restore_kaspi_authorization_via_telegram(
            Mock(),
            "Kaspi seller требует повторную авторизацию.",
        )

        self.assertFalse(result)
        mocked_pause_pricing_polling.assert_called_once_with()
        mocked_resume_pricing_polling.assert_called_once_with()

    @patch("backend.kaspi_telegram_auth._submit_login_phone", return_value=200)
    @patch("backend.kaspi_telegram_auth._wait_for_code_reply", return_value=None)
    @patch("backend.kaspi_telegram_auth._wait_for_phone_reply")
    @patch("backend.kaspi_telegram_auth._broadcast_phone_prompt", return_value={8061092395: 101})
    @patch("backend.kaspi_telegram_auth._get_next_update_offset", return_value=500)
    @patch("backend.kaspi_telegram_auth.build_telegram_auth_bot")
    @patch("backend.kaspi_telegram_auth._resume_kaspi_pricing_telegram_polling")
    @patch("backend.kaspi_telegram_auth._pause_kaspi_pricing_telegram_polling", return_value=True)
    def test_code_timeout_notifies_user(
        self,
        mocked_pause_pricing_polling: Mock,
        mocked_resume_pricing_polling: Mock,
        mocked_build_bot: Mock,
        _mocked_offset: Mock,
        _mocked_broadcast: Mock,
        mocked_wait_phone: Mock,
        _mocked_wait_code: Mock,
        _mocked_submit_phone: Mock,
    ) -> None:
        bot = Mock()
        bot.send_message.side_effect = [
            {"message_id": 202},
            {"message_id": 303},
        ]
        mocked_build_bot.return_value = bot
        phone_message = TelegramIncomingMessage(
            update_id=501,
            chat_id=8061092395,
            text="+7 777 777 77 77",
            user_id=7001,
            username="seller-user",
            first_name="Seller",
            reply_to_message_id=101,
        )
        mocked_wait_phone.return_value = ("+7 (777) 777-77-77", phone_message, 502)

        result = try_restore_kaspi_authorization_via_telegram(
            Mock(),
            "Kaspi seller требует повторную авторизацию.",
        )

        self.assertFalse(result)
        self.assertIn("Время действия SMS-кода истекло", bot.send_message.call_args_list[1].args[1])
        mocked_pause_pricing_polling.assert_called_once_with()
        mocked_resume_pricing_polling.assert_called_once_with()

    @patch("backend.kaspi_telegram_auth._complete_login_redirect")
    @patch("backend.kaspi_telegram_auth._submit_login_code", side_effect=[401, 200])
    @patch("backend.kaspi_telegram_auth._submit_login_phone", return_value=200)
    @patch("backend.kaspi_telegram_auth._wait_for_code_reply")
    @patch("backend.kaspi_telegram_auth._wait_for_phone_reply")
    @patch("backend.kaspi_telegram_auth._broadcast_phone_prompt", return_value={8061092395: 101})
    @patch("backend.kaspi_telegram_auth._get_next_update_offset", return_value=500)
    @patch("backend.kaspi_telegram_auth.build_telegram_auth_bot")
    @patch("backend.kaspi_telegram_auth._resume_kaspi_pricing_telegram_polling")
    @patch("backend.kaspi_telegram_auth._pause_kaspi_pricing_telegram_polling", return_value=True)
    def test_wrong_code_requests_new_sms_for_same_phone(
        self,
        mocked_pause_pricing_polling: Mock,
        mocked_resume_pricing_polling: Mock,
        mocked_build_bot: Mock,
        _mocked_offset: Mock,
        _mocked_broadcast: Mock,
        mocked_wait_phone: Mock,
        mocked_wait_code: Mock,
        mocked_submit_phone: Mock,
        mocked_submit_code: Mock,
        mocked_complete_redirect: Mock,
    ) -> None:
        bot = Mock()
        bot.send_message.side_effect = [
            {"message_id": 202},
            {"message_id": 303},
            {"message_id": 404},
        ]
        mocked_build_bot.return_value = bot
        phone_message = TelegramIncomingMessage(
            update_id=501,
            chat_id=8061092395,
            text="+7 777 777 77 77",
            user_id=7001,
            username="seller-user",
            first_name="Seller",
            reply_to_message_id=101,
        )
        wrong_code_message = TelegramIncomingMessage(
            update_id=502,
            chat_id=8061092395,
            text="111111",
            user_id=7001,
            username="seller-user",
            first_name="Seller",
            reply_to_message_id=202,
        )
        new_code_message = TelegramIncomingMessage(
            update_id=503,
            chat_id=8061092395,
            text="222222",
            user_id=7001,
            username="seller-user",
            first_name="Seller",
            reply_to_message_id=303,
        )
        mocked_wait_phone.return_value = ("+7 (777) 777-77-77", phone_message, 502)
        mocked_wait_code.side_effect = [
            ("111111", wrong_code_message, 503),
            ("222222", new_code_message, 504),
        ]

        result = try_restore_kaspi_authorization_via_telegram(
            Mock(),
            "Kaspi seller требует повторную авторизацию.",
        )

        self.assertTrue(result)
        self.assertEqual(mocked_submit_phone.call_count, 2)
        mocked_submit_phone.assert_any_call(ANY, "+7 (777) 777-77-77")
        self.assertEqual(
            [call.args[1] for call in mocked_submit_code.call_args_list],
            ["111111", "222222"],
        )
        retry_text = bot.send_message.call_args_list[1].args[1]
        self.assertIn("Запросил новый SMS", retry_text)
        self.assertIn(f"Таймер: {CODE_TTL_SECONDS} секунд", retry_text)
        self.assertIn("Авторизация Kaspi успешно пройдена", bot.send_message.call_args_list[2].args[1])
        mocked_complete_redirect.assert_called_once()
        mocked_pause_pricing_polling.assert_called_once_with()
        mocked_resume_pricing_polling.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
