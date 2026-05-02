from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.config import AppConfig
from backend.kaspi_pricing_telegram_bot import (
    KaspiPricingTelegramController,
    KaspiPricingTelegramBotRunner,
    _format_push_status_notification,
    _format_push_status_notification_details,
    build_kaspi_pricing_telegram_bot,
)
from backend.kaspi_seller_api import KaspiSellerContext
from backend.telegram_auth_bot import TelegramCallbackQuery, TelegramIncomingMessage


class FakeTelegramBot:
    def __init__(self, allowed_chat_ids: tuple[int, ...] = (111,)) -> None:
        self.allowed_chat_ids = allowed_chat_ids
        self.sent_messages: list[dict[str, object]] = []
        self.answered_callbacks: list[dict[str, object]] = []
        self.deleted_messages: list[dict[str, int]] = []
        self.updates: list[dict[str, object]] = []

    def send_message(self, chat_id: int, text: str, reply_markup=None) -> dict[str, object]:
        payload = {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
            "message_id": len(self.sent_messages) + 1,
        }
        self.sent_messages.append(payload)
        return payload

    def delete_message(self, chat_id: int, message_id: int) -> dict[str, object]:
        self.deleted_messages.append({"chat_id": int(chat_id), "message_id": int(message_id)})
        return {"ok": True}

    def answer_callback_query(self, callback_query_id: str, text: str = "") -> dict[str, object]:
        payload = {"callback_query_id": callback_query_id, "text": text}
        self.answered_callbacks.append(payload)
        return payload

    def get_updates(self, offset: int | None = None, timeout_seconds: int = 0) -> list[dict[str, object]]:
        return self.updates


def message(text: str, chat_id: int = 111) -> TelegramIncomingMessage:
    return TelegramIncomingMessage(
        update_id=1,
        chat_id=chat_id,
        text=text,
        user_id=7001,
        username="seller",
        first_name="Seller",
        reply_to_message_id=None,
    )


def callback(data: str, chat_id: int = 111) -> TelegramCallbackQuery:
    return TelegramCallbackQuery(
        update_id=2,
        callback_query_id="callback-1",
        chat_id=chat_id,
        message_id=10,
        data=data,
        user_id=7001,
        username="seller",
        first_name="Seller",
    )


def inline_button_texts(reply_markup: dict[str, object] | None) -> list[str]:
    if not isinstance(reply_markup, dict):
        return []
    rows = reply_markup.get("inline_keyboard")
    if not isinstance(rows, list):
        return []
    texts: list[str] = []
    for row in rows:
        if not isinstance(row, list):
            continue
        for button in row:
            if isinstance(button, dict):
                texts.append(str(button.get("text") or ""))
    return texts


class KaspiPricingTelegramBotTests(unittest.TestCase):
    def test_plain_chat_message_is_ignored(self) -> None:
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        handled = controller.handle_message(message("привет, как дела?"))

        self.assertFalse(handled)
        self.assertEqual([], bot.sent_messages)

    @patch("backend.kaspi_pricing_telegram_bot.assign_kaspi_pricing_group")
    def test_plain_chat_message_with_selected_group_is_not_treated_as_article(
        self,
        mocked_assign_group,
    ) -> None:
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group Велосипеды"))

        handled = controller.handle_message(message("привет 12345"))

        self.assertFalse(handled)
        mocked_assign_group.assert_not_called()

    def test_group_command_selects_group(self) -> None:
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/group Велосипеды"))

        self.assertIn('Группа "Велосипеды" выбрана.', str(bot.sent_messages[-1]["text"]))
        self.assertIsNotNone(bot.sent_messages[-1]["reply_markup"])

    def test_menu_has_manual_auth_button(self) -> None:
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/menu"))

        self.assertIn(
            "Авторизация Kaspi",
            inline_button_texts(bot.sent_messages[-1]["reply_markup"]),
        )

    @patch("backend.kaspi_pricing_telegram_bot.cache_kaspi_pricing_seller_context")
    @patch("backend.kaspi_seller_http_auth.build_kaspi_seller_api_via_telegram_http_auth")
    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    def test_auth_callback_runs_http_auth_and_caches_seller_context(
        self,
        mocked_list_products,
        mocked_http_auth,
        mocked_cache_context,
    ) -> None:
        class FakeSellerApi:
            def __init__(self) -> None:
                self.context = KaspiSellerContext(
                    merchant_uid="30413341",
                    city_id="",
                    store_id="",
                    user_agent="pytest-agent",
                    cookies=({"name": "sid", "value": "abc", "domain": ".kaspi.kz", "path": "/"},),
                )

            def resolve_default_store(self) -> tuple[str, str]:
                return "750000000", "store-1"

        mocked_list_products.return_value = {"merchantId": "30413341"}
        mocked_http_auth.return_value = FakeSellerApi()
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_callback(callback("kp:auth"))

        mocked_http_auth.assert_called_once_with(
            intro_message="Ручная авторизация Kaspi seller для обновления цен.",
            merchant_uid="30413341",
            city_id="",
            store_id="",
        )
        mocked_cache_context.assert_called_once()
        cached_context = mocked_cache_context.call_args.args[0]
        self.assertEqual("30413341", cached_context.merchant_uid)
        self.assertEqual("750000000", cached_context.city_id)
        self.assertEqual("store-1", cached_context.store_id)
        self.assertEqual("Запускаю авторизацию.", bot.answered_callbacks[-1]["text"])
        self.assertIn("Авторизация Kaspi успешно сохранена.", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.cache_kaspi_pricing_seller_context")
    @patch("backend.kaspi_seller_browser_auth.build_kaspi_seller_api_via_telegram_browser_auth")
    @patch("backend.kaspi_seller_http_auth.build_kaspi_seller_api_via_telegram_http_auth")
    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    def test_auth_callback_prefers_browser_auth_when_enabled(
        self,
        mocked_list_products,
        mocked_http_auth,
        mocked_browser_auth,
        mocked_cache_context,
    ) -> None:
        class FakeSellerApi:
            def __init__(self) -> None:
                self.context = KaspiSellerContext(
                    merchant_uid="30413341",
                    city_id="750000000",
                    store_id="store-1",
                    user_agent="pytest-agent",
                    cookies=({"name": "sid", "value": "abc", "domain": ".kaspi.kz", "path": "/"},),
                )

        mocked_list_products.return_value = {"merchantId": "30413341"}
        mocked_browser_auth.return_value = FakeSellerApi()
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        with patch.dict("os.environ", {"KASPI_SELLER_BROWSER_AUTH_ENABLED": "true"}):
            controller.handle_callback(callback("kp:auth"))

        mocked_browser_auth.assert_called_once_with(
            intro_message="Ручная авторизация Kaspi seller для обновления цен.",
            merchant_uid="30413341",
            city_id="",
            store_id="",
        )
        mocked_http_auth.assert_not_called()
        mocked_cache_context.assert_called_once()
        self.assertIn("Авторизация Kaspi успешно сохранена.", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.delete_kaspi_pricing_group")
    def test_delete_group_command_removes_group(self, mocked_delete_group) -> None:
        mocked_delete_group.return_value = {
            "deletedGroup": "Велосипеды",
            "deletedCount": 2,
            "groups": [],
            "items": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/delete_group Велосипеды"))

        mocked_delete_group.assert_called_once_with("Велосипеды", include_items=False)
        self.assertIn("Группа удалена", str(bot.sent_messages[-1]["text"]))
        self.assertIn("Товаров снято с группы: 2", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    @patch("backend.kaspi_pricing_telegram_bot.remove_kaspi_pricing_group_items")
    def test_remove_sku_command_removes_item_from_selected_group(
        self,
        mocked_remove_items,
        mocked_list_products,
    ) -> None:
        mocked_remove_items.return_value = {
            "groupName": "Велосипеды",
            "removedCount": 1,
            "removedSkus": ["sku-1"],
            "missingSkus": [],
        }
        mocked_list_products.return_value = {"items": []}
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group Велосипеды"))

        controller.handle_message(message("/remove sku-1"))

        mocked_remove_items.assert_called_once_with("Велосипеды", "sku-1", include_items=False)
        self.assertIn("SKU убраны из группы", str(bot.sent_messages[-1]["text"]))
        self.assertIn("sku-1", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    @patch("backend.kaspi_pricing_telegram_bot.remove_kaspi_pricing_group_items")
    def test_group_item_remove_callback_requires_confirmation_and_removes(
        self,
        mocked_remove_items,
        mocked_list_products,
    ) -> None:
        mocked_list_products.return_value = {
            "counts": {"visiblePendingChanged": 0},
            "items": [
                {
                    "sku": "sku-1",
                    "model": "Велосипед",
                    "currentPrice": 1000,
                    "ownOfferPosition": 2,
                    "offerCount": 3,
                }
            ],
        }
        mocked_remove_items.return_value = {
            "groupName": "Велосипеды",
            "removedCount": 1,
            "removedSkus": ["sku-1"],
            "missingSkus": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/groups"))
        controller._send_group_items(111, "Велосипеды")
        remove_callback_data = next(
            button["callback_data"]
            for row in bot.sent_messages[-1]["reply_markup"]["inline_keyboard"]
            for button in row
            if button.get("text") == "Убрать"
        )
        controller.handle_callback(callback(remove_callback_data))
        confirm_callback_data = bot.sent_messages[-1]["reply_markup"]["inline_keyboard"][0][0][
            "callback_data"
        ]
        controller.handle_callback(callback(confirm_callback_data))

        mocked_remove_items.assert_called_once_with("Велосипеды", "sku-1", include_items=False)
        self.assertIn("SKU убраны из группы", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.normalize_kaspi_pricing_public_card_urls")
    def test_fix_links_callback_normalizes_selected_group(self, mocked_normalize) -> None:
        mocked_normalize.return_value = {
            "normalizedCount": 3,
            "skippedCount": 0,
            "counts": {"visible": 5},
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/group китай товары"))
        reply_markup = bot.sent_messages[-1]["reply_markup"]
        fix_callback_data = next(
            button["callback_data"]
            for row in reply_markup["inline_keyboard"]
            for button in row
            if button["text"] == "Исправить ссылки"
        )
        controller.handle_callback(callback(fix_callback_data))

        mocked_normalize.assert_called_once_with(
            group_query="китай товары",
            search_query="",
            include_items=False,
        )
        self.assertIn("Исправлено ссылок: 3", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.assign_kaspi_pricing_group")
    def test_add_sku_uses_selected_group_and_public_card_url(self, mocked_assign_group) -> None:
        mocked_assign_group.return_value = {
            "assignedCount": 1,
            "missingSkus": [],
            "items": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group Велосипеды"))

        controller.handle_message(
            message("/add sku-1 | https://kaspi.kz/shop/p/test-card-1005003/")
        )

        mocked_assign_group.assert_called_once_with(
            "Велосипеды",
            "sku-1 https://kaspi.kz/shop/p/test-card-1005003/",
            group_query="Велосипеды",
            search_query="",
            include_items=False,
        )
        self.assertIn("Товары добавлены", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.assign_kaspi_pricing_group")
    def test_add_public_card_url_uses_selected_group(self, mocked_assign_group) -> None:
        mocked_assign_group.return_value = {
            "assignedCount": 1,
            "missingSkus": [],
            "items": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group Велосипеды"))

        controller.handle_message(message("/add https://kaspi.kz/shop/p/test-card-1005003/"))

        mocked_assign_group.assert_called_once_with(
            "Велосипеды",
            "https://kaspi.kz/shop/p/test-card-1005003/",
            group_query="Велосипеды",
            search_query="",
            include_items=False,
        )
        self.assertIn("Товары добавлены", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.assign_kaspi_pricing_group")
    def test_plain_public_card_links_are_added_to_selected_group(self, mocked_assign_group) -> None:
        mocked_assign_group.return_value = {
            "assignedCount": 2,
            "missingSkus": [],
            "items": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group Велосипеды"))

        handled = controller.handle_message(
            message(
                "https://kaspi.kz/shop/p/test-card-1005003/ "
                "https://kaspi.kz/shop/p/test-card-1005004/"
            )
        )

        self.assertTrue(handled)
        mocked_assign_group.assert_called_once_with(
            "Велосипеды",
            (
                "https://kaspi.kz/shop/p/test-card-1005003/ "
                "https://kaspi.kz/shop/p/test-card-1005004/"
            ),
            group_query="Велосипеды",
            search_query="",
            include_items=False,
        )
        self.assertIn("Добавлено: 2", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.assign_kaspi_pricing_group")
    def test_plain_mobile_short_link_is_added_to_selected_group(self, mocked_assign_group) -> None:
        mocked_assign_group.return_value = {
            "assignedCount": 1,
            "missingSkus": [],
            "items": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group Велосипеды"))

        handled = controller.handle_message(message("https://l.kaspi.kz/shop/HqfKtzJW6kFh3Tp"))

        self.assertTrue(handled)
        mocked_assign_group.assert_called_once_with(
            "Велосипеды",
            "https://l.kaspi.kz/shop/HqfKtzJW6kFh3Tp",
            group_query="Велосипеды",
            search_query="",
            include_items=False,
        )
        self.assertNotIn(
            "Без ссылки проверка рынка не сможет пересчитать цену.",
            str(bot.sent_messages[-1]["text"]),
        )

    @patch("backend.kaspi_pricing_telegram_bot.assign_kaspi_pricing_group")
    def test_plain_articles_are_added_to_selected_group(self, mocked_assign_group) -> None:
        mocked_assign_group.return_value = {
            "assignedCount": 2,
            "missingSkus": [],
            "items": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group Велосипеды"))

        handled = controller.handle_message(message("135011584 016832938"))

        self.assertTrue(handled)
        mocked_assign_group.assert_called_once_with(
            "Велосипеды",
            "135011584 016832938",
            group_query="Велосипеды",
            search_query="",
            include_items=False,
        )
        self.assertIn("Добавлено: 2", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    def test_groups_callback_opens_group_items_and_deletes_previous_bot_message(
        self,
        mocked_list_products,
    ) -> None:
        mocked_list_products.side_effect = [
            {
                "groups": ["вело1"],
                "counts": {"groups": 1},
                "items": [],
            },
            {
                "groups": ["вело1"],
                "counts": {
                    "visible": 1,
                    "visibleEnabled": 1,
                    "visiblePendingChanged": 0,
                },
                "items": [
                    {
                        "sku": "sku-1",
                        "model": "Велосипед тестовый",
                        "currentPrice": 1000,
                        "suggestedPrice": 1000,
                        "competitorPrice": 1001,
                        "ownOfferPosition": 1,
                        "offerCount": 2,
                    }
                ],
            },
        ]
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/groups"))
        reply_markup = bot.sent_messages[-1]["reply_markup"]
        group_callback_data = reply_markup["inline_keyboard"][0][0]["callback_data"]
        controller.handle_callback(callback(group_callback_data))

        self.assertEqual(bot.deleted_messages, [{"chat_id": 111, "message_id": 1}])
        self.assertIn("Группа: вело1", str(bot.sent_messages[-1]["text"]))
        buttons = bot.sent_messages[-1]["reply_markup"]["inline_keyboard"]
        self.assertIn("01 | 1/2 | 1000 | Велосипед тестовый", inline_button_texts(bot.sent_messages[-1]["reply_markup"]))
        self.assertIn("Назад", buttons[-1][0]["text"])
        self.assertIn("Меню", buttons[-1][1]["text"])

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    def test_group_button_works_after_controller_restart(self, mocked_list_products) -> None:
        mocked_list_products.side_effect = [
            {
                "groups": ["V1"],
                "counts": {"groups": 1},
                "items": [],
            },
            {
                "groups": ["V1"],
                "counts": {
                    "visible": 1,
                    "visibleEnabled": 1,
                    "visiblePendingChanged": 0,
                },
                "items": [
                    {
                        "sku": "sku-1",
                        "model": "Велосипед тестовый",
                        "currentPrice": 1000,
                        "suggestedPrice": 1000,
                        "competitorPrice": 1001,
                        "ownOfferPosition": 1,
                        "offerCount": 2,
                    }
                ],
            },
        ]
        bot = FakeTelegramBot()
        first_controller = KaspiPricingTelegramController(bot)

        first_controller.handle_message(message("/groups"))
        group_callback_data = bot.sent_messages[-1]["reply_markup"]["inline_keyboard"][0][0][
            "callback_data"
        ]
        restarted_controller = KaspiPricingTelegramController(bot)
        restarted_controller.handle_callback(callback(group_callback_data))

        self.assertIn("Группа: V1", str(bot.sent_messages[-1]["text"]))
        self.assertIn("01 | 1/2 | 1000 | Велосипед тестовый", inline_button_texts(bot.sent_messages[-1]["reply_markup"]))

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    def test_group_items_support_next_page(self, mocked_list_products) -> None:
        items = [
            {
                "sku": f"sku-{index:02d}",
                "model": f"Товар {index:02d}",
                "currentPrice": 1000 + index,
                "suggestedPrice": 1000 + index,
                "competitorPrice": 1100 + index,
                "ownOfferPosition": index,
                "offerCount": 13,
            }
            for index in range(1, 14)
        ]
        mocked_list_products.side_effect = [
            {
                "groups": ["вело1"],
                "counts": {"groups": 1},
                "items": [],
            },
            {
                "groups": ["вело1"],
                "counts": {
                    "visible": 13,
                    "visibleEnabled": 13,
                    "visiblePendingChanged": 0,
                },
                "items": items,
            },
            {
                "groups": ["вело1"],
                "counts": {
                    "visible": 13,
                    "visibleEnabled": 13,
                    "visiblePendingChanged": 0,
                },
                "items": items,
            },
        ]
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/groups"))
        group_callback_data = bot.sent_messages[-1]["reply_markup"]["inline_keyboard"][0][0][
            "callback_data"
        ]
        controller.handle_callback(callback(group_callback_data))
        first_page_text = str(bot.sent_messages[-1]["text"])
        self.assertIn("Страница: 1/2", first_page_text)
        first_page_buttons = inline_button_texts(bot.sent_messages[-1]["reply_markup"])
        self.assertTrue(any("Товар 01" in text for text in first_page_buttons))
        self.assertFalse(any("Товар 13" in text for text in first_page_buttons))

        next_callback_data = next(
            button["callback_data"]
            for row in bot.sent_messages[-1]["reply_markup"]["inline_keyboard"]
            for button in row
            if button["text"] == "Вперед"
        )
        controller.handle_callback(callback(next_callback_data))
        second_page_text = str(bot.sent_messages[-1]["text"])

        self.assertIn("Страница: 2/2", second_page_text)
        second_page_buttons = inline_button_texts(bot.sent_messages[-1]["reply_markup"])
        self.assertTrue(any("Товар 13" in text for text in second_page_buttons))
        self.assertFalse(any("Товар 01" in text for text in second_page_buttons))

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    def test_groups_list_supports_next_page(self, mocked_list_products) -> None:
        mocked_list_products.return_value = {
            "groups": [f"group-{index:02d}" for index in range(1, 22)],
            "counts": {"groups": 21},
            "items": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/groups"))
        first_page_text = str(bot.sent_messages[-1]["text"])
        self.assertIn("Страница 1/3", first_page_text)
        self.assertIn("group-01", first_page_text)
        self.assertNotIn("group-11", first_page_text)

        next_callback_data = next(
            button["callback_data"]
            for row in bot.sent_messages[-1]["reply_markup"]["inline_keyboard"]
            for button in row
            if button["text"] == "Вперед"
        )
        controller.handle_callback(callback(next_callback_data))
        second_page_text = str(bot.sent_messages[-1]["text"])

        self.assertIn("Страница 2/3", second_page_text)
        self.assertIn("group-11", second_page_text)
        self.assertNotIn("group-01", second_page_text)

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    def test_back_button_returns_to_groups(self, mocked_list_products) -> None:
        mocked_list_products.side_effect = [
            {
                "groups": ["вело1"],
                "counts": {"groups": 1},
                "items": [],
            },
            {
                "groups": ["вело1"],
                "counts": {"visible": 0, "visibleEnabled": 0, "visiblePendingChanged": 0},
                "items": [],
            },
            {
                "groups": ["вело1"],
                "counts": {"groups": 1},
                "items": [],
            },
        ]
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/groups"))
        group_callback_data = bot.sent_messages[-1]["reply_markup"]["inline_keyboard"][0][0][
            "callback_data"
        ]
        controller.handle_callback(callback(group_callback_data))
        controller.handle_callback(callback("kp:back:groups"))

        self.assertIn("Группы:", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.start_kaspi_pricing_auto_cycle")
    def test_auto_start_button_starts_selected_group(self, mocked_start_auto) -> None:
        mocked_start_auto.return_value = {
            "status": "waiting",
            "groupQuery": "bike1",
            "intervalMinutes": 2,
            "nextRunAt": "2026-04-25T10:00:00+00:00",
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group bike1"))

        rows = bot.sent_messages[-1]["reply_markup"]["inline_keyboard"]
        auto_callback_data = next(
            button["callback_data"]
            for row in rows
            for button in row
            if button["text"] == "Авто 2 мин"
        )
        controller.handle_callback(callback(auto_callback_data))

        mocked_start_auto.assert_called_once_with("V1", 2)
        self.assertIn("Автоцикл запущен", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.assign_kaspi_pricing_group")
    def test_add_sku_without_public_card_url_does_not_warn_when_found(
        self,
        mocked_assign_group,
    ) -> None:
        mocked_assign_group.return_value = {
            "assignedCount": 1,
            "missingSkus": [],
            "items": [],
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)
        controller.handle_message(message("/group bike1"))

        controller.handle_message(message("/add 118305585_016832938"))

        self.assertNotIn(
            "Если товар не находится по артикулу",
            str(bot.sent_messages[-1]["text"]),
        )

    @patch("backend.kaspi_pricing_telegram_bot.refresh_kaspi_pricing_market_snapshot")
    def test_check_group_sends_update_button_when_prices_changed(self, mocked_refresh) -> None:
        mocked_refresh.return_value = {
            "checkedCount": 3,
            "changedCount": 2,
            "pendingChangedCount": 2,
            "counts": {"visiblePendingChanged": 2},
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/check Велосипеды"))

        mocked_refresh.assert_called_once_with(
            group_query="Велосипеды",
            search_query="",
            include_items=False,
        )
        reply_markup = bot.sent_messages[-1]["reply_markup"]
        self.assertIsInstance(reply_markup, dict)
        buttons = reply_markup["inline_keyboard"]
        self.assertIn("Обновить цены", buttons[0][0]["text"])

    @patch("backend.kaspi_pricing_telegram_bot.refresh_kaspi_pricing_market_snapshot")
    def test_check_group_explains_missing_public_card_urls(self, mocked_refresh) -> None:
        mocked_refresh.return_value = {
            "checkedCount": 0,
            "changedCount": 0,
            "pendingChangedCount": 0,
            "counts": {
                "visibleEnabled": 1,
                "visibleWithCardUrl": 0,
                "visiblePendingChanged": 0,
            },
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/check bike1"))

        self.assertIn(
            "нет публичных ссылок или SKU формата productCode_артикул",
            str(bot.sent_messages[-1]["text"]),
        )

    @patch("backend.kaspi_pricing_telegram_bot.start_kaspi_pricing_push")
    @patch("backend.kaspi_pricing_telegram_bot.refresh_kaspi_pricing_market_snapshot")
    def test_update_callback_starts_price_push(self, mocked_refresh, mocked_start_push) -> None:
        mocked_refresh.return_value = {
            "checkedCount": 1,
            "changedCount": 1,
            "pendingChangedCount": 1,
        }
        mocked_start_push.return_value = {
            "status": "running",
            "plannedCount": 1,
            "pushedCount": 0,
            "failedCount": 0,
            "skippedCount": 0,
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/check Велосипеды"))
        reply_markup = bot.sent_messages[-1]["reply_markup"]
        update_callback_data = reply_markup["inline_keyboard"][0][0]["callback_data"]
        controller.handle_callback(callback(update_callback_data))

        mocked_start_push.assert_called_once_with(
            group_query="Велосипеды",
            search_query="",
            max_items=200,
            confirm=True,
            allow_browser_bootstrap=False,
            allow_http_auth=False,
        )
        self.assertIn("Обновление цен", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot._seller_http_auth_active", return_value=True)
    @patch("backend.kaspi_pricing_telegram_bot.get_kaspi_pricing_push_status")
    @patch("backend.kaspi_pricing_telegram_bot.start_kaspi_pricing_push")
    def test_update_does_not_start_second_push_while_auth_is_running(
        self,
        mocked_start_push,
        mocked_get_push_status,
        _mocked_auth_active,
    ) -> None:
        mocked_get_push_status.return_value = {
            "status": "running",
            "runInProgress": True,
            "plannedCount": 2,
            "pushedCount": 0,
            "failedCount": 0,
            "skippedCount": 0,
        }
        bot = FakeTelegramBot()
        controller = KaspiPricingTelegramController(bot)

        controller.handle_message(message("/update Велосипеды"))

        mocked_start_push.assert_not_called()
        self.assertIn("Обновление цен уже выполняется", str(bot.sent_messages[-1]["text"]))
        self.assertIn("идет авторизация Kaspi", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    @patch("backend.kaspi_pricing_telegram_bot.get_kaspi_pricing_auto_status")
    def test_status_broadcasts_position_report_every_interval(
        self,
        mocked_auto_status,
        mocked_list_products,
    ) -> None:
        mocked_auto_status.return_value = {
            "enabled": True,
            "status": "waiting",
            "groupQuery": "V1",
            "lastRunAt": "2026-04-25T10:00:00+00:00",
            "lastError": "",
        }
        mocked_list_products.return_value = {
            "items": [
                {
                    "sku": "sku-1",
                    "model": "Велосипед тестовый",
                    "currentPrice": 1000,
                    "ownOfferPosition": 1,
                    "offerCount": 3,
                }
            ],
        }
        bot = FakeTelegramBot()
        runner = KaspiPricingTelegramBotRunner(bot, status_interval_seconds=1.0)

        runner._broadcast_status_changes_if_needed()
        self.assertEqual(1, len(bot.sent_messages))
        first_text = str(bot.sent_messages[-1]["text"])
        self.assertIn("Позиции Kaspi", first_text)
        self.assertIn("Товаров: 1", first_text)
        self.assertIn("На 1 месте: 1", first_text)
        self.assertNotIn("Велосипед тестовый | 1000 | 1/3", first_text)
        first_buttons = inline_button_texts(bot.sent_messages[-1]["reply_markup"])
        self.assertIn("Подробнее", first_buttons)

        details_callback_data = next(
            button["callback_data"]
            for row in bot.sent_messages[-1]["reply_markup"]["inline_keyboard"]
            for button in row
            if button["text"] == "Подробнее"
        )
        runner.controller.handle_callback(callback(details_callback_data))
        self.assertIn("Велосипед тестовый | 1000 | 1/3", str(bot.sent_messages[-1]["text"]))

        runner._broadcast_status_changes_if_needed()
        self.assertEqual(2, len(bot.sent_messages))

        runner._next_status_check_at = 0.0
        runner._broadcast_status_changes_if_needed()
        self.assertEqual(3, len(bot.sent_messages))

    @patch("backend.kaspi_pricing_telegram_bot.list_kaspi_pricing_products")
    @patch("backend.kaspi_pricing_telegram_bot.get_kaspi_pricing_auto_status")
    def test_status_report_explains_missing_positions(
        self,
        mocked_auto_status,
        mocked_list_products,
    ) -> None:
        mocked_auto_status.return_value = {
            "enabled": True,
            "status": "waiting",
            "groupQuery": "V1",
            "lastRunAt": "2026-04-25T10:00:00+00:00",
            "lastError": "",
        }
        mocked_list_products.return_value = {
            "items": [
                {"sku": "no-url", "publicCardUrl": "", "lastCheckAt": "2026-04-25T10:00:00+00:00"},
                {
                    "sku": "error",
                    "publicCardUrl": "https://kaspi.kz/shop/p/test-1/",
                    "monitorError": "market unavailable",
                    "lastCheckAt": "2026-04-25T10:00:00+00:00",
                },
                {"sku": "new", "publicCardUrl": "https://kaspi.kz/shop/p/test-2/"},
                {
                    "sku": "missing-own",
                    "publicCardUrl": "https://kaspi.kz/shop/p/test-3/",
                    "lastCheckAt": "2026-04-25T10:00:00+00:00",
                },
            ],
        }
        bot = FakeTelegramBot()
        runner = KaspiPricingTelegramBotRunner(bot, status_interval_seconds=1.0)

        runner._broadcast_status_changes_if_needed()

        text = str(bot.sent_messages[-1]["text"])
        self.assertIn("Без позиции: 4", text)
        self.assertIn(
            "Причины без позиции: нет ссылки 1, ошибок проверки 1, не проверялись 1, наш магазин не найден 1.",
            text,
        )

    def test_push_notification_lists_changed_items_and_auth_guidance(self) -> None:
        payload = {
            "status": "failed",
            "groupQuery": "bike1",
            "pushedCount": 0,
            "failedCount": 1,
            "skippedCount": 0,
            "lastError": "Авторизация Kaspi не выполнена. Отправка цен остановлена.",
            "items": [
                {
                    "sku": "135011584_751386387",
                    "model": "Велосипед BMX 2025",
                    "currentPrice": 78495,
                    "suggestedPrice": 78494,
                    "status": "error",
                    "message": "Авторизация Kaspi не выполнена.",
                }
            ],
        }

        text = _format_push_status_notification(payload)
        details = _format_push_status_notification_details(payload)

        self.assertIn("Товаров в ответе: 1", text)
        self.assertNotIn("135011584_751386387", text)
        self.assertIn("Требуется авторизация Kaspi", text)
        self.assertIn("135011584_751386387", details)
        self.assertIn("78495 -> 78494", details)

    @patch("backend.kaspi_pricing_telegram_bot.get_kaspi_pricing_push_status")
    @patch("backend.kaspi_pricing_telegram_bot.get_kaspi_pricing_auto_status")
    def test_status_broadcast_skips_non_v1_groups(
        self,
        mocked_auto_status,
        mocked_push_status,
    ) -> None:
        mocked_auto_status.return_value = {
            "status": "waiting",
            "groupQuery": "китай+вело",
            "lastRunAt": "2026-04-25T10:00:00+00:00",
            "lastChangedCount": 1,
            "lastPushedCount": 1,
            "lastError": "",
        }
        mocked_push_status.return_value = {
            "status": "completed",
            "groupQuery": "китай+вело",
            "finishedAt": "2026-04-25T10:00:00+00:00",
            "plannedCount": 1,
            "pushedCount": 1,
            "failedCount": 0,
            "skippedCount": 0,
            "lastError": "",
        }
        bot = FakeTelegramBot()
        runner = KaspiPricingTelegramBotRunner(bot, status_interval_seconds=1.0)

        runner._broadcast_status_changes_if_needed()
        self.assertEqual([], bot.sent_messages)

        mocked_auto_status.return_value = {
            **mocked_auto_status.return_value,
            "lastRunAt": "2026-04-25T10:15:00+00:00",
            "lastChangedCount": 2,
        }
        mocked_push_status.return_value = {
            **mocked_push_status.return_value,
            "finishedAt": "2026-04-25T10:15:00+00:00",
            "pushedCount": 2,
        }
        runner._next_status_check_at = 0.0
        runner._broadcast_status_changes_if_needed()

        self.assertEqual([], bot.sent_messages)

    @patch("backend.kaspi_pricing_telegram_bot.collect_kaspi_order_notifications")
    def test_order_notification_broadcasts_new_orders(self, mocked_collect) -> None:
        mocked_collect.return_value = {
            "status": "ok",
            "notifiedCount": 1,
            "orders": [
                {
                    "orderId": "order-1",
                    "orderCode": "1001",
                    "status": "APPROVED_BY_BANK",
                    "price": 25000,
                    "phone": "+7 707 000 00 01",
                    "city": "Алматы",
                    "deliveryMethod": "Kaspi Доставка",
                    "productLines": [
                        {"title": "Велосипед BMX", "quantity": 1},
                    ],
                }
            ],
        }
        bot = FakeTelegramBot()
        runner = KaspiPricingTelegramBotRunner(
            bot,
            order_notification_interval_seconds=10,
        )

        runner._broadcast_order_notifications_if_needed()

        self.assertEqual(1, len(bot.sent_messages))
        self.assertIn("Новые заказы Kaspi: 1", str(bot.sent_messages[-1]["text"]))
        self.assertIn("Заказ: 1001", str(bot.sent_messages[-1]["text"]))
        self.assertIn("Телефон: +7 707 000 00 01", str(bot.sent_messages[-1]["text"]))

    @patch("backend.kaspi_pricing_telegram_bot.collect_kaspi_order_notifications")
    def test_order_notification_errors_do_not_stop_runner(self, mocked_collect) -> None:
        mocked_collect.side_effect = RuntimeError("temporary network error")
        bot = FakeTelegramBot()
        runner = KaspiPricingTelegramBotRunner(
            bot,
            order_notification_interval_seconds=10,
        )

        runner._broadcast_order_notifications_if_needed()
        runner._next_order_notification_check_at = 0.0
        runner._broadcast_order_notifications_if_needed()

        self.assertEqual(1, len(bot.sent_messages))
        self.assertIn("Мониторинг заказов Kaspi: ошибка.", str(bot.sent_messages[-1]["text"]))

    def test_build_bot_requires_explicit_enable_and_chat_ids(self) -> None:
        base_config = AppConfig(
            text_provider="gemini",
            openai_api_key=None,
            openai_text_model="gpt-5.4",
            gemini_api_key=None,
            gemini_text_model="gemini-2.5-flash",
            gemini_image_model="gemini-3.1-flash-image-preview",
            wb_api_token=None,
            telegram_bot_token="token-123",
            telegram_chat_ids=(111,),
        )
        self.assertIsNone(build_kaspi_pricing_telegram_bot(base_config))

        enabled_config = AppConfig(
            text_provider="gemini",
            openai_api_key=None,
            openai_text_model="gpt-5.4",
            gemini_api_key=None,
            gemini_text_model="gemini-2.5-flash",
            gemini_image_model="gemini-3.1-flash-image-preview",
            wb_api_token=None,
            telegram_bot_token="token-123",
            telegram_chat_ids=(111,),
            kaspi_pricing_telegram_enabled=True,
        )
        self.assertIsNotNone(build_kaspi_pricing_telegram_bot(enabled_config))


if __name__ == "__main__":
    unittest.main()
