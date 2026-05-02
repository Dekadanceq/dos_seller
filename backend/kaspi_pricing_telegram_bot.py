from __future__ import annotations

import base64
import itertools
import re
import threading
import time
from typing import Any

from backend.config import AppConfig, ConfigError, load_config
from backend.kaspi_order_notification_service import (
    KaspiOrderNotificationError,
    collect_kaspi_order_notifications,
    format_kaspi_order_notification_message,
)
from backend.kaspi_pricing_push_service import (
    KaspiPricingPushError,
    get_kaspi_pricing_push_status,
    start_kaspi_pricing_push,
)
from backend.kaspi_pricing_service import (
    KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES,
    KASPI_PRICING_FEED_PATH,
    KaspiPricingError,
    apply_kaspi_pricing_bulk_rules,
    assign_kaspi_pricing_group,
    build_kaspi_pricing_feed,
    delete_kaspi_pricing_group,
    get_kaspi_pricing_auto_status,
    list_kaspi_pricing_products,
    normalize_kaspi_pricing_public_card_urls,
    refresh_kaspi_pricing_market_snapshot,
    remove_kaspi_pricing_group_items,
    start_kaspi_pricing_auto_cycle,
    stop_kaspi_pricing_auto_cycle,
)
from backend.kaspi_pricing_cloud_feed_service import (
    get_kaspi_pricing_cloud_feed_url,
    is_kaspi_pricing_cloud_feed_mode_enabled,
    mirror_kaspi_pricing_feed,
)
from backend.kaspi_pricing_seller_session import cache_kaspi_pricing_seller_context
from backend.kaspi_seller_api import KaspiSellerApiError, KaspiSellerContext
from backend.kaspi_waybill_service import KaspiWaybillError
from backend.telegram_auth_bot import (
    TelegramAuthBot,
    TelegramBotError,
    TelegramCallbackQuery,
    TelegramIncomingMessage,
    parse_callback_query,
    parse_text_message,
)


KASPI_PRICING_TELEGRAM_POLL_TIMEOUT_SECONDS = 1
KASPI_PRICING_TELEGRAM_STATUS_INTERVAL_SECONDS = 15 * 60.0
KASPI_ORDER_TELEGRAM_NOTIFICATION_INTERVAL_SECONDS = 60.0
KASPI_PRICING_TELEGRAM_MAX_GROUP_BUTTONS = 20
KASPI_PRICING_TELEGRAM_GROUP_PAGE_SIZE = 10
KASPI_PRICING_TELEGRAM_MAX_PRODUCT_LINES = 12
KASPI_PRICING_TELEGRAM_POSITION_REPORT_MAX_ITEMS = 40
KASPI_PRICING_TELEGRAM_ACTION_CACHE_LIMIT = 256
KASPI_PRICING_TELEGRAM_RUNNER: "KaspiPricingTelegramBotRunner | None" = None
KASPI_PRICING_TELEGRAM_SEPARATOR = "------------------------------"
KASPI_PRICING_TELEGRAM_AUTO_GROUP_QUERY = "V1"


class KaspiPricingTelegramController:
    def __init__(self, bot: TelegramAuthBot) -> None:
        self.bot = bot
        self._selected_groups: dict[int, str] = {}
        self._action_counter = itertools.count(1)
        self._actions: dict[str, dict[str, Any]] = {}
        self._last_message_ids: dict[int, int] = {}

    def handle_update(self, update: dict[str, Any]) -> bool:
        callback = parse_callback_query(update)
        if callback is not None:
            return self.handle_callback(callback)
        message = parse_text_message(update)
        if message is not None:
            return self.handle_message(message)
        return False

    def handle_message(self, message: TelegramIncomingMessage) -> bool:
        if not self._allowed_chat(message.chat_id):
            return False
        if not _is_bot_command(message.text):
            if self._selected_groups.get(message.chat_id) and _looks_like_group_assignment_text(
                message.text
            ):
                try:
                    self._add_sku(message.chat_id, message.text)
                except (KaspiPricingError, KaspiPricingPushError, ValueError) as exc:
                    self._send_message(message.chat_id, f"Ошибка: {exc}")
                return True
            return False
        command, rest = _split_command(message.text)
        try:
            if command in {"/start", "/help", "help"}:
                self._send_help(message.chat_id)
            elif command in {"/menu", "menu"}:
                self._send_menu(message.chat_id)
            elif command in {"/group", "/create_group", "group"}:
                self._create_group(message.chat_id, rest)
            elif command in {"/groups", "groups"}:
                self._send_groups(message.chat_id)
            elif command in {"/add", "/addsku", "/sku", "add"}:
                self._add_sku(message.chat_id, rest)
            elif command in {"/delete_group", "/deletegroup", "/del_group"}:
                self._delete_group(message.chat_id, rest)
            elif command in {"/remove", "/remove_sku", "/delete_sku", "/del_sku"}:
                self._remove_group_items(message.chat_id, rest)
            elif command in {"/fix_links", "/links", "fix_links"}:
                self._fix_group_links(message.chat_id, rest)
            elif command in {"/rules", "/rule", "rules"}:
                self._save_rules(message.chat_id, rest)
            elif command in {"/check", "/run", "check"}:
                self._check_group(message.chat_id, rest)
            elif command in {"/update", "/push", "update"}:
                self._update_prices(message.chat_id, rest)
            elif command in {"/auto", "/auto_start", "auto"}:
                self._start_auto_cycle(message.chat_id, rest)
            elif command in {"/auto_stop", "/stop_auto"}:
                self._stop_auto_cycle(message.chat_id)
            elif command in {"/auth", "/authorize", "auth"}:
                self._authorize_seller(message.chat_id)
            elif command in {"/status", "status"}:
                self._send_status(message.chat_id)
            else:
                self._send_message(
                    message.chat_id,
                    "Команда не распознана. Нажмите /help для списка команд.",
                    reply_markup=self._main_keyboard(),
                )
        except (KaspiPricingError, KaspiPricingPushError, ValueError) as exc:
            self._send_message(message.chat_id, f"Ошибка: {exc}")
        return True

    def handle_callback(self, callback: TelegramCallbackQuery) -> bool:
        if not self._allowed_chat(callback.chat_id):
            return False
        data = callback.data
        try:
            if data == "kp:menu":
                self._answer_callback(callback, "Открываю меню.")
                self._send_menu(callback.chat_id)
                return True
            if data == "kp:back:groups":
                self._answer_callback(callback, "Назад к группам.")
                self._send_groups(callback.chat_id)
                return True
            if data == "kp:auto_stop":
                self._answer_callback(callback, "Останавливаю автоцикл.")
                self._stop_auto_cycle(callback.chat_id)
                return True
            if data == "kp:groups":
                self._answer_callback(callback, "Открываю группы.")
                self._send_groups(callback.chat_id)
                return True
            if data == "kp:status":
                self._answer_callback(callback, "Показываю статус.")
                self._send_status(callback.chat_id)
                return True
            if data == "kp:auth":
                self._answer_callback(callback, "Запускаю авторизацию.")
                self._authorize_seller(callback.chat_id)
                return True
            if data == "kp:noop":
                self._answer_callback(callback, "Строка товара.")
                return True

            action = _parse_stable_group_callback(data) or self._resolve_action(data)
            if action is None:
                self._answer_callback(callback, "Кнопка устарела. Повторите команду.")
                self._send_message(
                    callback.chat_id,
                    "Эта кнопка устарела. Выполните /groups или /check заново.",
                    reply_markup=self._main_keyboard(),
                )
                return True

            group = action["group"]
            if action["action"] == "groups_page":
                self._answer_callback(callback, "Открываю страницу.")
                self._send_groups(callback.chat_id, page=_action_page(action))
            elif action["action"] == "check":
                self._answer_callback(callback, "Запускаю проверку группы.")
                self._check_group(callback.chat_id, group)
            elif action["action"] == "show":
                self._answer_callback(callback, "Открываю страницу.")
                self._send_group_items(callback.chat_id, group, page=_action_page(action))
            elif action["action"] == "details":
                self._answer_callback(callback, "Показываю подробности.")
                self._send_message(
                    callback.chat_id,
                    str(action.get("text") or "Подробностей нет."),
                    reply_markup=self._group_keyboard(group) if group else self._main_keyboard(),
                )
            elif action["action"] == "fix_links":
                self._answer_callback(callback, "Исправляю ссылки.")
                self._fix_group_links(callback.chat_id, group)
            elif action["action"] == "delete_confirm":
                self._answer_callback(callback, "Подтвердите удаление.")
                self._confirm_delete_group(callback.chat_id, group)
            elif action["action"] == "delete":
                self._answer_callback(callback, "Удаляю группу.")
                self._delete_group(callback.chat_id, group)
            elif action["action"] == "remove_item_confirm":
                self._answer_callback(callback, "Подтвердите удаление SKU.")
                self._confirm_remove_group_item(
                    callback.chat_id,
                    group,
                    str(action.get("sku") or ""),
                    page=_action_page(action),
                )
            elif action["action"] == "remove_item":
                self._answer_callback(callback, "Убираю SKU из группы.")
                self._remove_group_items(
                    callback.chat_id,
                    f"{group} | {action.get('sku') or ''}",
                    page=_action_page(action),
                )
            elif action["action"] == "update":
                self._answer_callback(callback, "Запускаю обновление цен.")
                self._update_prices(callback.chat_id, group)
            elif action["action"] == "auto_start":
                self._answer_callback(callback, "Запускаю автоцикл.")
                self._start_auto_cycle(callback.chat_id, group)
            else:
                self._answer_callback(callback, "Неизвестное действие.")
        except (KaspiPricingError, KaspiPricingPushError, ValueError) as exc:
            self._answer_callback(callback, "Ошибка.")
            self._send_message(callback.chat_id, f"Ошибка: {exc}")
        return True

    def _create_group(self, chat_id: int, raw_group: str) -> None:
        group = str(raw_group or "").strip()
        if not group:
            raise ValueError("Формат: /group Велосипеды")
        self._selected_groups[chat_id] = group
        self._send_message(
            chat_id,
            (
                f"Группа \"{group}\" выбрана.\n"
                "Добавьте товар: отправьте артикул, SKU или ссылку Kaspi.\n"
                "Можно так же: /add артикул\n"
                "Или явно: /add Группа | артикул"
            ),
            reply_markup=self._group_keyboard(group),
        )

    def _send_groups(self, chat_id: int, page: int = 0) -> None:
        payload = list_kaspi_pricing_products(include_items=False)
        groups = [str(item).strip() for item in payload.get("groups") or [] if str(item).strip()]
        if not groups:
            self._send_message(
                chat_id,
                "Групп пока нет. Создайте группу командой /group Название и добавьте артикул.",
                reply_markup=self._main_keyboard(),
            )
            return

        page_size = KASPI_PRICING_TELEGRAM_GROUP_PAGE_SIZE
        page = _clamp_page(page, len(groups), page_size)
        page_count = _page_count(len(groups), page_size)
        start = page * page_size
        visible_groups = groups[start : start + page_size]

        rows: list[list[dict[str, str]]] = []
        for group in visible_groups:
            rows.append(
                [
                    {
                        "text": f"Группа: {group}",
                        "callback_data": self._group_callback_data("show", group),
                    }
                ]
            )
        if page_count > 1:
            page_row: list[dict[str, str]] = []
            if page > 0:
                page_row.append(
                    {
                        "text": "Назад",
                        "callback_data": _stable_groups_page_callback(page - 1),
                    }
                )
            if page < page_count - 1:
                page_row.append(
                    {
                        "text": "Вперед",
                        "callback_data": _stable_groups_page_callback(page + 1),
                    }
                )
            rows.append(page_row)
        rows.append(
            [
                {"text": "Меню", "callback_data": "kp:menu"},
                {"text": "Статус", "callback_data": "kp:status"},
            ]
        )
        page_text = f" Страница {page + 1}/{page_count}." if page_count > 1 else ""
        self._send_message(
            chat_id,
            f"Группы:{page_text}\n" + "\n".join(f"- {group}" for group in visible_groups),
            reply_markup={"inline_keyboard": rows},
        )

    def _send_group_items(self, chat_id: int, group: str, page: int = 0) -> None:
        payload = list_kaspi_pricing_products(group_query=group, search_query="", include_items=True)
        self._selected_groups[chat_id] = group
        counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
        pending_count = int(counts.get("visiblePendingChanged") or 0)
        items = payload.get("items") if isinstance(payload.get("items"), list) else []
        page = _clamp_page(page, len(items), KASPI_PRICING_TELEGRAM_MAX_PRODUCT_LINES)
        page_count = _page_count(len(items), KASPI_PRICING_TELEGRAM_MAX_PRODUCT_LINES)
        self._send_message(
            chat_id,
            _format_group_items_payload(group, payload, page=page),
            reply_markup=self._group_items_keyboard(group, pending_count, items, page, page_count),
        )

    def _add_sku(self, chat_id: int, raw_text: str) -> None:
        group, sku_text = self._parse_group_and_value(chat_id, raw_text)
        payload = assign_kaspi_pricing_group(
            group,
            sku_text,
            group_query=group,
            search_query="",
            include_items=False,
        )
        self._selected_groups[chat_id] = group

        missing = payload.get("missingSkus") or []
        missing_text = f"\nНе найдены: {', '.join(missing)}" if missing else ""
        missing_url_text = (
            "\nЕсли товар не находится по артикулу, отправьте публичную ссылку Kaspi."
            if missing and not _contains_public_card_url(sku_text)
            else ""
        )
        self._send_message(
            chat_id,
            (
                f"Товары добавлены в группу \"{group}\".\n"
                f"Добавлено: {payload.get('assignedCount') or 0}.{missing_text}{missing_url_text}"
            ),
            reply_markup=self._group_keyboard(group),
        )

    def _save_rules(self, chat_id: int, raw_text: str) -> None:
        group, sku, min_price, max_price, step, enabled = self._parse_rules(chat_id, raw_text)
        payload = apply_kaspi_pricing_bulk_rules(
            group_query=group,
            search_query=sku,
            enabled=enabled,
            min_price=min_price,
            max_price=max_price,
            step=step,
            include_items=False,
        )
        self._selected_groups[chat_id] = group
        self._send_message(
            chat_id,
            (
                f"Правила сохранены для SKU {sku} в группе \"{group}\".\n"
                f"Обновлено SKU: {payload.get('updatedCount') or 0}."
            ),
            reply_markup=self._group_keyboard(group),
        )

    def _check_group(self, chat_id: int, raw_group: str) -> None:
        group = self._resolve_group(chat_id, raw_group)
        payload = refresh_kaspi_pricing_market_snapshot(
            group_query=group,
            search_query="",
            include_items=False,
        )
        self._selected_groups[chat_id] = group
        pending_count = _pending_change_count(payload)
        reply_markup = self._check_keyboard(group, pending_count)
        self._send_message(
            chat_id,
            _format_check_payload(group, payload),
            reply_markup=reply_markup,
        )

    def _update_prices(self, chat_id: int, raw_group: str) -> None:
        group = self._resolve_group(chat_id, raw_group)
        if is_kaspi_pricing_cloud_feed_mode_enabled():
            payload = _mirror_group_feed_to_cloud(group)
        else:
            push_status = get_kaspi_pricing_push_status()
            if _seller_http_auth_active():
                self._selected_groups[chat_id] = group
                self._send_message(
                    chat_id,
                    _format_push_wait_payload(
                        group,
                        push_status,
                        "сейчас идет авторизация Kaspi, дождитесь SMS-кода или завершения авторизации",
                    ),
                    reply_markup=self._group_keyboard(group),
                )
                return
            if push_status.get("runInProgress") is True:
                self._selected_groups[chat_id] = group
                self._send_message(
                    chat_id,
                    _format_push_wait_payload(
                        group,
                        push_status,
                        "предыдущее обновление цен еще выполняется",
                    ),
                    reply_markup=self._group_keyboard(group),
                )
                return
            payload = start_kaspi_pricing_push(
                group_query=group,
                search_query="",
                max_items=200,
                confirm=True,
                allow_browser_bootstrap=False,
                allow_http_auth=False,
            )
        self._selected_groups[chat_id] = group
        self._send_message(
            chat_id,
            _format_push_payload(group, payload),
            reply_markup=self._group_keyboard(group),
        )

    def _fix_group_links(self, chat_id: int, raw_group: str) -> None:
        group = self._resolve_group(chat_id, raw_group)
        payload = normalize_kaspi_pricing_public_card_urls(
            group_query=group,
            search_query="",
            include_items=False,
        )
        self._selected_groups[chat_id] = group
        self._send_message(
            chat_id,
            _format_fix_links_payload(group, payload),
            reply_markup=self._group_keyboard(group),
        )

    def _send_status(self, chat_id: int) -> None:
        auto_status = get_kaspi_pricing_auto_status()
        push_status = get_kaspi_pricing_push_status()
        self._send_message(
            chat_id,
            _format_status_payload(auto_status, push_status),
            reply_markup=self._main_keyboard(),
        )

    def _authorize_seller(self, chat_id: int) -> None:
        payload = list_kaspi_pricing_products(include_items=False)
        merchant_uid = str(
            payload.get("merchantId") or payload.get("merchantUid") or ""
        ).strip()
        if not merchant_uid:
            raise ValueError("Не найден merchantId в прайс-листе Kaspi.")

        self._send_message(
            chat_id,
            (
                "Запускаю ручную авторизацию Kaspi seller.\n"
                f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
                "Сейчас бот запросит номер телефона и SMS-код."
            ),
            reply_markup=self._main_keyboard(),
        )

        try:
            seller_api = _build_seller_api_via_configured_telegram_auth(
                intro_message="Ручная авторизация Kaspi seller для обновления цен.",
                merchant_uid=merchant_uid,
                city_id="",
                store_id="",
            )
            if seller_api is None:
                self._send_message(
                    chat_id,
                    "Авторизация Kaspi не завершена. Запустите /auth еще раз.",
                    reply_markup=self._main_keyboard(),
                )
                return

            city_id = str(seller_api.context.city_id or "").strip()
            store_id = str(seller_api.context.store_id or "").strip()
            if not city_id or not store_id:
                resolved_city_id, resolved_store_id = seller_api.resolve_default_store()
                city_id = city_id or str(resolved_city_id or "").strip()
                store_id = store_id or str(resolved_store_id or "").strip()

            context = KaspiSellerContext(
                merchant_uid=str(seller_api.context.merchant_uid or merchant_uid).strip(),
                city_id=city_id,
                store_id=store_id,
                user_agent=str(seller_api.context.user_agent or ""),
                cookies=tuple(seller_api.context.cookies or ()),
            )
            cache_kaspi_pricing_seller_context(context)
        except (KaspiPricingPushError, KaspiSellerApiError) as exc:
            raise KaspiPricingPushError(str(exc)) from exc

        self._send_message(
            chat_id,
            (
                "Авторизация Kaspi успешно сохранена.\n"
                f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
                f"Merchant: {context.merchant_uid}\n"
                f"Город: {context.city_id or '-'}\n"
                f"Склад: {context.store_id or '-'}"
            ),
            reply_markup=self._main_keyboard(),
        )

    def _send_menu(self, chat_id: int) -> None:
        self._send_message(
            chat_id,
            (
                "Меню Kaspi pricing.\n"
                "Выберите группу, откройте товары или проверьте статус автоцикла."
            ),
            reply_markup=self._main_keyboard(),
        )

    def _send_help(self, chat_id: int) -> None:
        self._send_message(
            chat_id,
            (
                "Kaspi контроль цен.\n\n"
                "Команды:\n"
                "/group Велосипеды\n"
                "/add артикул\n"
                "/add SKU | ссылка Kaspi\n"
                "/add Велосипеды | артикул\n"
                "/remove Велосипеды | SKU\n"
                "/delete_group Велосипеды\n"
                "/fix_links Велосипеды\n"
                "/rules Велосипеды | SKU | мин | макс | шаг\n"
                "/check Велосипеды\n"
                "/update Велосипеды\n"
                f"/auto Велосипеды | {KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES}\n"
                "/auto_stop\n"
                "/auth\n"
                "/menu\n"
                "/groups\n"
                "/status"
            ),
            reply_markup=self._main_keyboard(),
        )

    def _start_auto_cycle(self, chat_id: int, raw_text: str) -> None:
        requested_group, interval_minutes = self._parse_auto_start(chat_id, raw_text)
        group = _auto_notification_group_query() or requested_group
        payload = start_kaspi_pricing_auto_cycle(group, interval_minutes)
        self._selected_groups[chat_id] = group
        self._send_message(
            chat_id,
            _format_auto_started_payload(payload),
            reply_markup=self._group_keyboard(group),
        )

    def _stop_auto_cycle(self, chat_id: int) -> None:
        payload = stop_kaspi_pricing_auto_cycle()
        group = str(payload.get("groupQuery") or self._selected_groups.get(chat_id, "")).strip()
        reply_markup = self._group_keyboard(group) if group else self._main_keyboard()
        self._send_message(
            chat_id,
            _format_auto_stopped_payload(payload),
            reply_markup=reply_markup,
        )

    def _confirm_delete_group(self, chat_id: int, raw_group: str) -> None:
        group = self._resolve_group(chat_id, raw_group)
        self._send_message(
            chat_id,
            (
                f"Удалить группу \"{group}\"?\n"
                f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
                "SKU останутся в прайс-листе, но будут убраны из этой группы."
            ),
            reply_markup={
                "inline_keyboard": [
                    [
                        {
                            "text": "Да, удалить",
                            "callback_data": self._group_callback_data("delete", group),
                        }
                    ],
                    [
                        {"text": "Назад", "callback_data": self._group_callback_data("show", group)},
                        {"text": "Меню", "callback_data": "kp:menu"},
                    ],
                ]
            },
        )

    def _delete_group(self, chat_id: int, raw_group: str) -> None:
        group = self._resolve_group(chat_id, raw_group)
        payload = delete_kaspi_pricing_group(group, include_items=False)
        if self._selected_groups.get(chat_id) == group:
            self._selected_groups.pop(chat_id, None)
        self._send_message(
            chat_id,
            _format_delete_group_payload(group, payload),
            reply_markup=self._main_keyboard(),
        )

    def _confirm_remove_group_item(
        self,
        chat_id: int,
        group: str,
        sku: str,
        page: int = 0,
    ) -> None:
        normalized_sku = str(sku or "").strip()
        if not normalized_sku:
            raise ValueError("Не найден SKU для удаления из группы.")
        self._send_message(
            chat_id,
            (
                f"Убрать SKU {normalized_sku} из группы \"{group}\"?\n"
                f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
                "Товар останется в прайс-листе, но больше не будет участвовать в демпинге этой группы."
            ),
            reply_markup={
                "inline_keyboard": [
                    [
                        {
                            "text": "Да, убрать",
                            "callback_data": self._remember_action(
                                "remove_item",
                                group,
                                sku=normalized_sku,
                                page=page,
                            ),
                        }
                    ],
                    [
                        {
                            "text": "Назад",
                            "callback_data": self._group_callback_data("show", group, page=page),
                        },
                        {"text": "Меню", "callback_data": "kp:menu"},
                    ],
                ]
            },
        )

    def _remove_group_items(self, chat_id: int, raw_text: str, page: int = 0) -> None:
        group, sku_text = self._parse_group_and_value(chat_id, raw_text)
        payload = remove_kaspi_pricing_group_items(
            group,
            sku_text,
            include_items=False,
        )
        self._selected_groups[chat_id] = group
        items_payload = list_kaspi_pricing_products(
            group_query=group,
            search_query="",
            include_items=True,
        )
        items = items_payload.get("items") if isinstance(items_payload.get("items"), list) else []
        counts = items_payload.get("counts") if isinstance(items_payload.get("counts"), dict) else {}
        pending_count = int(counts.get("visiblePendingChanged") or 0)
        page_count = _page_count(len(items), KASPI_PRICING_TELEGRAM_MAX_PRODUCT_LINES)
        safe_page = _clamp_page(page, len(items), KASPI_PRICING_TELEGRAM_MAX_PRODUCT_LINES)
        self._send_message(
            chat_id,
            _format_remove_group_items_payload(group, payload),
            reply_markup=self._group_items_keyboard(
                group,
                pending_count=pending_count,
                items=items,
                page=safe_page,
                page_count=page_count,
            ),
        )

    def _parse_group_and_value(self, chat_id: int, raw_text: str) -> tuple[str, str]:
        text = str(raw_text or "").strip()
        parts = _pipe_parts(text)
        selected_group = self._selected_groups.get(chat_id, "")
        if selected_group and len(parts) == 2 and _looks_like_public_card_url(parts[1]):
            return selected_group, " ".join(parts).strip()
        if len(parts) >= 2:
            group = parts[0]
            value = " ".join(parts[1:]).strip()
            if not value:
                raise ValueError("Нужен артикул, SKU или ссылка Kaspi для добавления в группу.")
            return group, value

        if selected_group and text:
            return selected_group, text

        tokens = text.split(maxsplit=1)
        if len(tokens) == 2:
            return tokens[0].strip(), tokens[1].strip()
        raise ValueError("Формат: /add Группа | артикул")

    def _parse_auto_start(self, chat_id: int, raw_text: str) -> tuple[str, int]:
        text = str(raw_text or "").strip()
        selected_group = self._selected_groups.get(chat_id, "")
        interval_minutes = KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES
        parts = _pipe_parts(text)
        if len(parts) >= 2:
            group = parts[0]
            interval_minutes = int(parts[1])
        elif text.isdigit() and selected_group:
            group = selected_group
            interval_minutes = int(text)
        else:
            group = text or selected_group
        if not str(group or "").strip():
            raise ValueError(
                f"Формат: /auto Группа | {KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES}"
            )
        return str(group).strip(), interval_minutes

    def _parse_rules(self, chat_id: int, raw_text: str) -> tuple[str, str, str, str, str, bool]:
        parts = _pipe_parts(raw_text)
        selected_group = self._selected_groups.get(chat_id, "")
        if len(parts) >= 5:
            group, sku, min_price, max_price, step = parts[:5]
            enabled = _parse_enabled(parts[5]) if len(parts) >= 6 else True
            return group, sku, min_price, max_price, step, enabled
        if selected_group and len(parts) >= 4:
            sku, min_price, max_price, step = parts[:4]
            enabled = _parse_enabled(parts[4]) if len(parts) >= 5 else True
            return selected_group, sku, min_price, max_price, step, enabled
        raise ValueError("Формат: /rules Группа | SKU | мин | макс | шаг")

    def _resolve_group(self, chat_id: int, raw_group: str) -> str:
        group = str(raw_group or "").strip() or self._selected_groups.get(chat_id, "")
        if not group:
            raise ValueError("Нужно указать группу.")
        return group

    def _allowed_chat(self, chat_id: int) -> bool:
        allowed_chat_ids = tuple(getattr(self.bot, "allowed_chat_ids", ()))
        return not allowed_chat_ids or int(chat_id) in allowed_chat_ids

    def _main_keyboard(self) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "Группы", "callback_data": "kp:groups"},
                    {"text": "Статус", "callback_data": "kp:status"},
                ],
                [
                    {"text": "Стоп авто", "callback_data": "kp:auto_stop"},
                    {"text": "Авторизация Kaspi", "callback_data": "kp:auth"},
                ],
            ]
        }

    def _group_keyboard(self, group: str) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {
                        "text": "Товары группы",
                        "callback_data": self._group_callback_data("show", group),
                    }
                ],
                [
                    {
                        "text": "Исправить ссылки",
                        "callback_data": self._group_callback_data("fix_links", group),
                    }
                ],
                [
                    {
                        "text": "Удалить группу",
                        "callback_data": self._group_callback_data("delete_confirm", group),
                    }
                ],
                [
                    {
                        "text": "Проверить группу",
                        "callback_data": self._group_callback_data("check", group),
                    }
                ],
                [
                    {
                        "text": f"Авто {KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES} мин",
                        "callback_data": self._group_callback_data("auto_start", group),
                    },
                    {"text": "Стоп авто", "callback_data": "kp:auto_stop"},
                ],
                [
                    {"text": "Назад", "callback_data": "kp:back:groups"},
                    {"text": "Меню", "callback_data": "kp:menu"},
                    {"text": "Авторизация", "callback_data": "kp:auth"},
                ],
            ]
        }

    def _details_keyboard(
        self,
        group: str,
        details_text: str,
        base_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rows: list[list[dict[str, str]]] = [
            [
                {
                    "text": "Подробнее",
                    "callback_data": self._remember_action("details", group, text=details_text),
                }
            ]
        ]
        if isinstance(base_markup, dict) and isinstance(base_markup.get("inline_keyboard"), list):
            rows.extend(base_markup["inline_keyboard"])
        return {"inline_keyboard": rows}

    def _check_keyboard(self, group: str, pending_count: int) -> dict[str, Any] | None:
        rows = [
            [
                {
                    "text": "Проверить еще раз",
                    "callback_data": self._group_callback_data("check", group),
                }
            ],
            [
                {
                    "text": "Товары группы",
                    "callback_data": self._group_callback_data("show", group),
                }
            ],
            [
                {
                    "text": f"Авто {KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES} мин",
                    "callback_data": self._group_callback_data("auto_start", group),
                },
                {"text": "Стоп авто", "callback_data": "kp:auto_stop"},
            ],
            [
                {"text": "Назад", "callback_data": "kp:back:groups"},
                {"text": "Меню", "callback_data": "kp:menu"},
            ],
        ]
        if pending_count > 0:
            rows.insert(
                0,
                [
                    {
                        "text": f"Обновить цены ({pending_count})",
                        "callback_data": self._group_callback_data("update", group),
                    }
                ],
            )
        return {"inline_keyboard": rows}

    def _group_items_keyboard(
        self,
        group: str,
        pending_count: int,
        items: list[Any],
        page: int = 0,
        page_count: int = 1,
    ) -> dict[str, Any]:
        rows: list[list[dict[str, str]]] = []
        if pending_count > 0:
            rows.append(
                [
                    {
                        "text": f"Обновить цены ({pending_count})",
                        "callback_data": self._group_callback_data("update", group),
                    }
                ]
            )
        start = page * KASPI_PRICING_TELEGRAM_MAX_PRODUCT_LINES
        page_items = items[start : start + KASPI_PRICING_TELEGRAM_MAX_PRODUCT_LINES]
        for index, item in enumerate(page_items, start=start + 1):
            row = [_group_item_keyboard_button(index, item)]
            sku = _group_item_sku(item)
            if sku:
                row.append(
                    {
                        "text": "Убрать",
                        "callback_data": self._remember_action(
                            "remove_item_confirm",
                            group,
                            sku=sku,
                            page=page,
                        ),
                    }
                )
            rows.append(row)
        if page_count > 1:
            page_row: list[dict[str, str]] = []
            if page > 0:
                page_row.append(
                    {
                        "text": "Назад",
                        "callback_data": self._group_callback_data("show", group, page=page - 1),
                    }
                )
            if page < page_count - 1:
                page_row.append(
                    {
                        "text": "Вперед",
                        "callback_data": self._group_callback_data("show", group, page=page + 1),
                    }
                )
            rows.append(page_row)
        rows.extend(
            [
                [
                    {
                        "text": "Исправить ссылки",
                        "callback_data": self._group_callback_data("fix_links", group),
                    }
                ],
                [
                    {
                        "text": "Удалить группу",
                        "callback_data": self._group_callback_data("delete_confirm", group),
                    }
                ],
                [
                    {
                        "text": "Проверить группу",
                        "callback_data": self._group_callback_data("check", group),
                    }
                ],
                [
                    {
                        "text": f"Авто {KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES} мин",
                        "callback_data": self._group_callback_data("auto_start", group),
                    },
                    {"text": "Стоп авто", "callback_data": "kp:auto_stop"},
                ],
                [
                    {"text": "Назад", "callback_data": "kp:back:groups"},
                    {"text": "Меню", "callback_data": "kp:menu"},
                ],
            ]
        )
        return {"inline_keyboard": rows}

    def _group_callback_data(self, action: str, group: str, page: int | None = None) -> str:
        stable_callback = _stable_group_callback(action, group, page=page)
        if stable_callback:
            return stable_callback
        params = {"page": page} if page is not None else {}
        return self._remember_action(action, group, **params)

    def _remember_action(self, action: str, group: str, **params: Any) -> str:
        if len(self._actions) >= KASPI_PRICING_TELEGRAM_ACTION_CACHE_LIMIT:
            self._actions.clear()
        token = str(next(self._action_counter))
        self._actions[token] = {"action": action, "group": group, **params}
        return f"kp:{action}:{token}"

    def _resolve_action(self, callback_data: str) -> dict[str, Any] | None:
        parts = str(callback_data or "").split(":", 2)
        if len(parts) != 3 or parts[0] != "kp":
            return None
        action = self._actions.get(parts[2])
        if not action or action.get("action") != parts[1]:
            return None
        return action

    def _answer_callback(self, callback: TelegramCallbackQuery, text: str) -> None:
        try:
            self.bot.answer_callback_query(callback.callback_query_id, text)
        except TelegramBotError:
            return

    def _send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        *,
        replace_previous: bool = True,
    ) -> dict[str, Any]:
        if replace_previous:
            previous_message_id = self._last_message_ids.get(int(chat_id))
            if previous_message_id is not None:
                try:
                    self.bot.delete_message(int(chat_id), int(previous_message_id))
                except (AttributeError, TelegramBotError):
                    pass
        sent = self.bot.send_message(chat_id, text, reply_markup=reply_markup)
        message_id = sent.get("message_id") if isinstance(sent, dict) else None
        if isinstance(message_id, int):
            self._last_message_ids[int(chat_id)] = message_id
        return sent


class KaspiPricingTelegramBotRunner:
    def __init__(
        self,
        bot: TelegramAuthBot,
        *,
        poll_timeout_seconds: int = KASPI_PRICING_TELEGRAM_POLL_TIMEOUT_SECONDS,
        status_interval_seconds: float = KASPI_PRICING_TELEGRAM_STATUS_INTERVAL_SECONDS,
        order_notification_interval_seconds: float = KASPI_ORDER_TELEGRAM_NOTIFICATION_INTERVAL_SECONDS,
    ) -> None:
        self.bot = bot
        self.controller = KaspiPricingTelegramController(bot)
        self.poll_timeout_seconds = max(0, int(poll_timeout_seconds))
        self.status_interval_seconds = max(1.0, float(status_interval_seconds))
        self.order_notification_interval_seconds = max(
            10.0,
            float(order_notification_interval_seconds),
        )
        self._offset: int | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._next_status_check_at = 0.0
        self._next_order_notification_check_at = 0.0
        self._last_auto_signature: tuple[Any, ...] | None = None
        self._last_push_signature: tuple[Any, ...] | None = None
        self._last_notified_auto_run_at = ""
        self._last_notified_push_finished_at = ""
        self._last_order_notification_error = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name="kaspi-pricing-telegram-bot",
        )
        self._thread.start()

    def stop(self, timeout_seconds: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=max(0.0, timeout_seconds))

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def poll_once(self) -> int:
        if _seller_http_auth_active():
            time.sleep(1.0)
            return 0
        updates = self.bot.get_updates(
            offset=self._offset,
            timeout_seconds=self.poll_timeout_seconds,
        )
        handled_count = 0
        for update in updates:
            update_id = int(update.get("update_id") or 0)
            self._offset = update_id + 1
            if self.controller.handle_update(update):
                handled_count += 1
        self._broadcast_status_changes_if_needed()
        self._broadcast_order_notifications_if_needed()
        return handled_count

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except TelegramBotError:
                time.sleep(5.0)
            except (KaspiPricingError, KaspiPricingPushError):
                time.sleep(2.0)

    def _broadcast_order_notifications_if_needed(self) -> None:
        now = time.perf_counter()
        if now < self._next_order_notification_check_at:
            return
        self._next_order_notification_check_at = now + self.order_notification_interval_seconds
        try:
            result = collect_kaspi_order_notifications()
        except (
            ConfigError,
            KaspiOrderNotificationError,
            KaspiWaybillError,
            OSError,
        ) as exc:
            message = str(exc).strip()
            if message and message != self._last_order_notification_error:
                self._broadcast(f"Мониторинг заказов Kaspi: ошибка.\n{message}")
            self._last_order_notification_error = message
            return
        except Exception as exc:
            message = str(exc).strip() or exc.__class__.__name__
            if message != self._last_order_notification_error:
                self._broadcast(f"Мониторинг заказов Kaspi: ошибка.\n{message}")
            self._last_order_notification_error = message
            return

        self._last_order_notification_error = ""
        orders = result.get("orders") if isinstance(result.get("orders"), list) else []
        if not orders:
            return
        self._broadcast(format_kaspi_order_notification_message(orders))

    def _broadcast_status_changes_if_needed(self) -> None:
        now = time.perf_counter()
        if now < self._next_status_check_at:
            return
        self._next_status_check_at = now + self.status_interval_seconds

        auto_status = get_kaspi_pricing_auto_status()
        if not _should_send_position_report(auto_status):
            return
        group = str(auto_status.get("groupQuery") or "").strip()
        try:
            payload = list_kaspi_pricing_products(
                group_query=group,
                search_query="",
                include_items=True,
            )
            message = _format_position_report(group, payload, auto_status)
            details = _format_position_report_details(group, payload, auto_status)
        except KaspiPricingError as exc:
            message = _format_position_report_error(group, str(exc))
            details = ""
        reply_markup = self.controller._group_keyboard(group) if group else self.controller._main_keyboard()
        if details:
            reply_markup = self.controller._details_keyboard(group, details, reply_markup)
        self._broadcast(message, reply_markup=reply_markup)

    def _broadcast(self, text: str, reply_markup: dict[str, Any] | None = None) -> None:
        for chat_id in getattr(self.bot, "allowed_chat_ids", ()):
            try:
                self.bot.send_message(chat_id, text, reply_markup=reply_markup)
            except TelegramBotError:
                continue


def build_kaspi_pricing_telegram_bot(
    config: AppConfig | None = None,
) -> KaspiPricingTelegramBotRunner | None:
    resolved_config = config or load_config()
    if not resolved_config.kaspi_pricing_telegram_enabled:
        return None
    if not resolved_config.telegram_bot_token or not resolved_config.telegram_chat_ids:
        return None
    bot = TelegramAuthBot(
        resolved_config.telegram_bot_token,
        allowed_chat_ids=resolved_config.telegram_chat_ids,
    )
    return KaspiPricingTelegramBotRunner(bot)


def start_kaspi_pricing_telegram_bot_if_configured(
    config: AppConfig | None = None,
) -> KaspiPricingTelegramBotRunner | None:
    global KASPI_PRICING_TELEGRAM_RUNNER
    if KASPI_PRICING_TELEGRAM_RUNNER and KASPI_PRICING_TELEGRAM_RUNNER.is_alive():
        return KASPI_PRICING_TELEGRAM_RUNNER
    runner = build_kaspi_pricing_telegram_bot(config)
    if runner is None:
        return None
    runner.start()
    KASPI_PRICING_TELEGRAM_RUNNER = runner
    return runner


def stop_kaspi_pricing_telegram_bot(timeout_seconds: float = 2.0) -> None:
    global KASPI_PRICING_TELEGRAM_RUNNER
    if KASPI_PRICING_TELEGRAM_RUNNER is not None:
        KASPI_PRICING_TELEGRAM_RUNNER.stop(timeout_seconds=timeout_seconds)
        KASPI_PRICING_TELEGRAM_RUNNER = None


def _split_command(text: str) -> tuple[str, str]:
    normalized = str(text or "").strip()
    if not normalized:
        return "", ""
    command, _, rest = normalized.partition(" ")
    command = command.split("@", 1)[0].strip().lower()
    return command, rest.strip()


def _is_bot_command(text: str) -> bool:
    return str(text or "").strip().startswith("/")


def _pipe_parts(text: str) -> list[str]:
    return [part.strip() for part in str(text or "").split("|") if part.strip()]


def _looks_like_public_card_url(text: str) -> bool:
    normalized = str(text or "").strip().lower()
    return normalized.startswith("https://kaspi.kz/shop/p/") or normalized.startswith(
        "https://l.kaspi.kz/shop/"
    )


def _contains_public_card_url(text: str) -> bool:
    normalized = str(text or "").lower()
    return "https://kaspi.kz/shop/p/" in normalized or "https://l.kaspi.kz/shop/" in normalized


def _looks_like_group_assignment_text(text: str) -> bool:
    normalized = str(text or "").strip()
    if not normalized:
        return False
    if _contains_public_card_url(normalized):
        return True
    tokens = [token for token in re.split(r"[\s,;\t]+", normalized) if token]
    if not tokens:
        return False
    return all(_looks_like_sku_or_article_token(token) for token in tokens)


def _looks_like_sku_or_article_token(token: str) -> bool:
    normalized = str(token or "").strip()
    if len(normalized) < 5 or not re.search(r"\d", normalized):
        return False
    return re.fullmatch(r"[A-Za-z0-9_-]+", normalized) is not None


def _parse_enabled(text: str) -> bool:
    normalized = str(text or "").strip().lower()
    if normalized in {"0", "false", "off", "no", "нет", "выкл", "disable", "disabled"}:
        return False
    if normalized in {"1", "true", "on", "yes", "да", "вкл", "enable", "enabled"}:
        return True
    raise ValueError("Последний параметр rules должен быть on/off.")


def _stable_groups_page_callback(page: int) -> str:
    return f"kpg:groups:{max(0, int(page))}"


def _stable_group_callback(action: str, group: str, page: int | None = None) -> str | None:
    normalized_action = str(action or "").strip()
    if normalized_action not in {
        "show",
        "check",
        "fix_links",
        "delete_confirm",
        "delete",
        "update",
        "auto_start",
    }:
        return None
    encoded_group = _encode_callback_text(group)
    if not encoded_group:
        return None
    parts = ["kpg", normalized_action, encoded_group]
    if page is not None:
        parts.append(str(max(0, int(page))))
    callback_data = ":".join(parts)
    if len(callback_data.encode("utf-8")) > 64:
        return None
    return callback_data


def _parse_stable_group_callback(callback_data: str) -> dict[str, Any] | None:
    parts = str(callback_data or "").split(":")
    if len(parts) < 3 or parts[0] != "kpg":
        return None
    action = parts[1]
    if action == "groups":
        return {"action": "groups_page", "group": "", "page": _parse_page(parts[2])}
    if action not in {
        "show",
        "check",
        "fix_links",
        "delete_confirm",
        "delete",
        "update",
        "auto_start",
    }:
        return None
    group = _decode_callback_text(parts[2])
    if not group:
        return None
    page = _parse_page(parts[3]) if len(parts) >= 4 else 0
    return {"action": action, "group": group, "page": page}


def _encode_callback_text(value: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        return ""
    return base64.urlsafe_b64encode(normalized.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_callback_text(value: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        return ""
    try:
        padded = normalized + ("=" * (-len(normalized) % 4))
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8").strip()
    except (ValueError, UnicodeDecodeError):
        return ""


def _parse_page(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _pending_change_count(payload: dict[str, Any]) -> int:
    pending = payload.get("pendingChangedCount")
    if isinstance(pending, int):
        return pending
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
    visible_pending = counts.get("visiblePendingChanged")
    if isinstance(visible_pending, int):
        return visible_pending
    changed = payload.get("changedCount")
    return int(changed) if isinstance(changed, int) else 0


def _page_count(total_count: int, page_size: int) -> int:
    normalized_page_size = max(1, int(page_size))
    return max(1, (max(0, int(total_count)) + normalized_page_size - 1) // normalized_page_size)


def _clamp_page(page: Any, total_count: int, page_size: int) -> int:
    try:
        parsed_page = int(page)
    except (TypeError, ValueError):
        parsed_page = 0
    return min(max(0, parsed_page), _page_count(total_count, page_size) - 1)


def _action_page(action: dict[str, Any]) -> int:
    try:
        return max(0, int(action.get("page", 0)))
    except (TypeError, ValueError):
        return 0


def _build_seller_api_via_configured_telegram_auth(
    *,
    intro_message: str,
    merchant_uid: str,
    city_id: str,
    store_id: str,
):
    try:
        from backend.kaspi_seller_browser_auth import (
            KaspiSellerBrowserAuthError,
            build_kaspi_seller_api_via_telegram_browser_auth,
            is_kaspi_seller_browser_auth_enabled,
        )

        if is_kaspi_seller_browser_auth_enabled():
            try:
                return build_kaspi_seller_api_via_telegram_browser_auth(
                    intro_message=intro_message,
                    merchant_uid=merchant_uid,
                    city_id=city_id,
                    store_id=store_id,
                )
            except KaspiSellerBrowserAuthError as exc:
                raise KaspiPricingPushError(str(exc)) from exc
    except KaspiPricingPushError:
        raise
    except Exception:
        pass

    from backend.kaspi_seller_http_auth import (
        KaspiSellerHttpAuthError,
        build_kaspi_seller_api_via_telegram_http_auth,
    )

    try:
        return build_kaspi_seller_api_via_telegram_http_auth(
            intro_message=intro_message,
            merchant_uid=merchant_uid,
            city_id=city_id,
            store_id=store_id,
        )
    except KaspiSellerHttpAuthError as exc:
        raise KaspiPricingPushError(str(exc)) from exc


def _should_notify_auto_status(auto_status: dict[str, Any]) -> bool:
    if not _is_auto_notification_group(auto_status):
        return False
    status = str(auto_status.get("status") or "").strip().lower()
    return status in {"waiting", "stopped", "error"}


def _should_notify_push_status(push_status: dict[str, Any]) -> bool:
    if not _is_auto_notification_group(push_status):
        return False
    status = str(push_status.get("status") or "").strip().lower()
    if status not in {"completed", "partial", "failed"}:
        return False
    return any(
        int(push_status.get(field) or 0) > 0
        for field in ("plannedCount", "pushedCount", "failedCount", "skippedCount")
    )


def _auto_notification_group_query() -> str:
    return str(KASPI_PRICING_TELEGRAM_AUTO_GROUP_QUERY or "").strip()


def _is_auto_notification_group(payload: dict[str, Any]) -> bool:
    target_group = _auto_notification_group_query().lower()
    if not target_group:
        return True
    payload_group = str(payload.get("groupQuery") or "").strip().lower()
    return payload_group == target_group


def _should_send_position_report(auto_status: dict[str, Any]) -> bool:
    if not _is_auto_notification_group(auto_status):
        return False
    if auto_status.get("enabled") is not True:
        return False
    group = str(auto_status.get("groupQuery") or "").strip()
    return bool(group)


def _format_position_report(
    group: str,
    payload: dict[str, Any],
    auto_status: dict[str, Any],
) -> str:
    raw_items = payload.get("items") if isinstance(payload.get("items"), list) else []
    items = [item for item in raw_items if isinstance(item, dict)]
    last_check_at = auto_status.get("lastRunAt") or payload.get("lastRepricedAt") or "-"
    first_count, lower_count, unknown_count = _position_report_counts(items)
    unknown_breakdown = _position_report_unknown_breakdown(items)
    lines = [
        "Позиции Kaspi",
        KASPI_PRICING_TELEGRAM_SEPARATOR,
        f"Группа: {group}",
        f"Последняя проверка: {last_check_at}",
        f"Товаров: {len(items)}",
        f"На 1 месте: {first_count}",
        f"Ниже 1 места: {lower_count}",
        f"Без позиции: {unknown_count}",
    ]
    if unknown_count:
        lines.append(
            "Причины без позиции: "
            f"нет ссылки {unknown_breakdown['noUrl']}, "
            f"ошибок проверки {unknown_breakdown['errors']}, "
            f"не проверялись {unknown_breakdown['notChecked']}, "
            f"наш магазин не найден {unknown_breakdown['ownOfferMissing']}."
        )
    last_error = str(auto_status.get("lastError") or "").strip()
    if last_error:
        lines.append(f"Ошибка: {_shorten(last_error, 180)}")
    if items:
        lines.append("Список товаров доступен по кнопке.")
    else:
        lines.append("В группе пока нет товаров.")
    return "\n".join(lines)


def _format_position_report_details(
    group: str,
    payload: dict[str, Any],
    auto_status: dict[str, Any],
) -> str:
    raw_items = payload.get("items") if isinstance(payload.get("items"), list) else []
    items = [item for item in raw_items if isinstance(item, dict)]
    last_check_at = auto_status.get("lastRunAt") or payload.get("lastRepricedAt") or "-"
    lines = [
        "Позиции Kaspi: детали",
        KASPI_PRICING_TELEGRAM_SEPARATOR,
        f"Группа: {group}",
        f"Последняя проверка: {last_check_at}",
        KASPI_PRICING_TELEGRAM_SEPARATOR,
        "Товар | Цена | Позиция",
    ]
    if not items:
        lines.append("В группе пока нет товаров.")
        return "\n".join(lines)

    visible_items = items[:KASPI_PRICING_TELEGRAM_POSITION_REPORT_MAX_ITEMS]
    lines.extend(
        _format_position_report_line(index, item)
        for index, item in enumerate(visible_items, start=1)
    )
    hidden_count = max(0, len(items) - len(visible_items))
    if hidden_count:
        lines.append(f"...и еще {hidden_count} товаров.")
    last_error = str(auto_status.get("lastError") or "").strip()
    if last_error:
        lines.extend([KASPI_PRICING_TELEGRAM_SEPARATOR, f"Ошибка: {_shorten(last_error, 180)}"])
    return "\n".join(lines)


def _position_report_counts(items: list[dict[str, Any]]) -> tuple[int, int, int]:
    first_count = 0
    lower_count = 0
    unknown_count = 0
    for item in items:
        position = item.get("ownOfferPosition")
        if isinstance(position, int):
            if position <= 1:
                first_count += 1
            else:
                lower_count += 1
        else:
            unknown_count += 1
    return first_count, lower_count, unknown_count


def _position_report_unknown_breakdown(items: list[dict[str, Any]]) -> dict[str, int]:
    result = {
        "noUrl": 0,
        "errors": 0,
        "notChecked": 0,
        "ownOfferMissing": 0,
    }
    for item in items:
        if isinstance(item.get("ownOfferPosition"), int):
            continue
        if not str(item.get("publicCardUrl") or "").strip():
            result["noUrl"] += 1
        elif str(item.get("monitorError") or "").strip():
            result["errors"] += 1
        elif not str(item.get("lastCheckAt") or "").strip():
            result["notChecked"] += 1
        else:
            result["ownOfferMissing"] += 1
    return result


def _format_position_report_line(index: int, item: dict[str, Any]) -> str:
    name = _shorten(str(item.get("model") or item.get("sku") or "Товар").strip(), 38)
    price = _format_price(item.get("currentPrice"))
    position = _format_group_item_position(item)
    return f"{index:02d}. {name} | {price} | {position}"


def _format_position_report_error(group: str, error: str) -> str:
    return (
        "Позиции Kaspi\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Группа: {group or '-'}\n"
        f"Ошибка: {_shorten(error, 180)}"
    )


def _format_group_items_payload(group: str, payload: dict[str, Any], page: int = 0) -> str:
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
    items = payload.get("items") if isinstance(payload.get("items"), list) else []
    visible_count = int(counts.get("visible") or len(items) or 0)
    enabled_count = int(counts.get("visibleEnabled") or 0)
    pending_count = int(counts.get("visiblePendingChanged") or 0)
    page_size = KASPI_PRICING_TELEGRAM_MAX_PRODUCT_LINES
    page = _clamp_page(page, len(items), page_size)
    page_count = _page_count(len(items), page_size)
    start = page * page_size
    page_items = items[start : start + page_size]
    lines = [
        f"Группа: {group}",
        KASPI_PRICING_TELEGRAM_SEPARATOR,
        f"Товаров: {visible_count}",
        f"Демпинг включен: {enabled_count}",
        f"К обновлению: {pending_count}",
    ]
    if not items:
        lines.append(KASPI_PRICING_TELEGRAM_SEPARATOR)
        lines.append("В группе пока нет товаров.")
        return "\n".join(lines)

    if page_count > 1:
        lines.append(f"Страница: {page + 1}/{page_count}")
        lines.append(f"Показаны: {start + 1}-{start + len(page_items)}")
    lines.append(KASPI_PRICING_TELEGRAM_SEPARATOR)
    lines.append("Товары ниже показаны кнопками-строками.")
    lines.append("Формат: номер | позиция | цена | товар")
    return "\n".join(lines)


def _format_fix_links_payload(group: str, payload: dict[str, Any]) -> str:
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
    visible_count = int(counts.get("visible") or 0)
    normalized_count = int(payload.get("normalizedCount") or 0)
    skipped_count = int(payload.get("skippedCount") or 0)
    lines = [
        "Ссылки группы проверены",
        KASPI_PRICING_TELEGRAM_SEPARATOR,
        f"Группа: {group}",
        f"Товаров: {visible_count}",
        f"Исправлено ссылок: {normalized_count}",
    ]
    if skipped_count > 0:
        lines.append(f"Не удалось разобрать ссылок: {skipped_count}")
    lines.append("Теперь бот хранит публичные карточки без привязки к магазину.")
    return "\n".join(lines)


def _format_delete_group_payload(group: str, payload: dict[str, Any]) -> str:
    lines = [
        "Группа удалена",
        KASPI_PRICING_TELEGRAM_SEPARATOR,
        f"Группа: {group}",
        f"Товаров снято с группы: {payload.get('deletedCount') or 0}",
    ]
    if payload.get("autoStopped") is True:
        lines.append("Автоцикл по этой группе остановлен.")
    return "\n".join(lines)


def _format_remove_group_items_payload(group: str, payload: dict[str, Any]) -> str:
    removed = payload.get("removedSkus") if isinstance(payload.get("removedSkus"), list) else []
    missing = payload.get("missingSkus") if isinstance(payload.get("missingSkus"), list) else []
    lines = [
        "SKU убраны из группы",
        KASPI_PRICING_TELEGRAM_SEPARATOR,
        f"Группа: {group}",
        f"Убрано: {payload.get('removedCount') or 0}",
    ]
    if removed:
        lines.append(f"SKU: {', '.join(str(item) for item in removed[:5])}")
    if missing:
        lines.append(f"Не найдены в группе: {', '.join(str(item) for item in missing[:5])}")
    return "\n".join(lines)


def _format_group_item_line(index: int, item: Any) -> str:
    if not isinstance(item, dict):
        return f"{index}. Некорректная строка товара"
    sku = str(item.get("sku") or "-").strip()
    model = _shorten(str(item.get("model") or "Без названия").strip(), 58)
    current_price = _format_price(item.get("currentPrice"))
    suggested_price = _format_price(item.get("suggestedPrice"))
    competitor_price = _format_price(item.get("competitorPrice"))
    position = item.get("ownOfferPosition")
    offer_count = item.get("offerCount")
    if isinstance(position, int) and isinstance(offer_count, int):
        position_text = f"{position} из {offer_count}"
    elif isinstance(position, int):
        position_text = str(position)
    else:
        position_text = "-"
    if suggested_price != "-" and suggested_price != current_price:
        price_text = f"{current_price} -> {suggested_price}"
    else:
        price_text = current_price
    return (
        f"{index:02d}. {model}\n"
        f"SKU: {sku}\n"
        f"Позиция: {position_text}\n"
        f"Цена: {price_text}\n"
        f"Конкурент: {competitor_price}"
    )


def _group_item_keyboard_button(index: int, item: Any) -> dict[str, str]:
    if not isinstance(item, dict):
        return {"text": f"{index:02d} | товар не распознан", "callback_data": "kp:noop"}
    button: dict[str, str] = {"text": _format_group_item_button_text(index, item)}
    public_url = str(item.get("publicCardUrl") or "").strip()
    if public_url.startswith(("https://kaspi.kz/shop/p/", "https://l.kaspi.kz/shop/")):
        button["url"] = public_url
    else:
        button["callback_data"] = "kp:noop"
    return button


def _group_item_sku(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    return str(item.get("sku") or "").strip()


def _format_group_item_button_text(index: int, item: dict[str, Any]) -> str:
    sku = str(item.get("sku") or "-").strip()
    model = str(item.get("model") or "").strip()
    label = _shorten(model or sku, 28)
    position = _format_group_item_position(item)
    price = _format_group_item_price_change(item)
    return _shorten(f"{index:02d} | {position} | {price} | {label}", 64)


def _format_group_item_position(item: dict[str, Any]) -> str:
    position = item.get("ownOfferPosition")
    offer_count = item.get("offerCount")
    if isinstance(position, int) and isinstance(offer_count, int):
        return f"{position}/{offer_count}"
    if isinstance(position, int):
        return str(position)
    return "-"


def _format_group_item_price_change(item: dict[str, Any]) -> str:
    current_price = _format_price(item.get("currentPrice"))
    suggested_price = _format_price(item.get("suggestedPrice"))
    if suggested_price != "-" and suggested_price != current_price:
        return f"{current_price}->{suggested_price}"
    return current_price


def _format_price(value: Any) -> str:
    return str(value) if isinstance(value, int) and value > 0 else "-"


def _shorten(value: str, max_length: int) -> str:
    normalized = " ".join(str(value or "").split())
    if len(normalized) <= max_length:
        return normalized
    return normalized[: max(0, max_length - 3)].rstrip() + "..."


def _format_check_payload(group: str, payload: dict[str, Any]) -> str:
    pending_count = _pending_change_count(payload)
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
    checked_count = int(payload.get("checkedCount") or 0)
    visible_enabled_count = int(counts.get("visibleEnabled") or 0)
    visible_with_card_url_count = int(counts.get("visibleWithCardUrl") or 0)
    note = ""
    if checked_count <= 0 and visible_enabled_count <= 0:
        note = "\n\nПричина:\nВ группе нет включенных SKU для демпинга."
    elif checked_count <= 0 and visible_with_card_url_count <= 0:
        note = "\n\nПричина:\nУ товаров группы нет публичных ссылок или SKU формата productCode_артикул."
    return (
        "Проверка группы завершена\n"
        f"Группа: {group}\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Проверено SKU: {checked_count}\n"
        f"Цен изменилось: {payload.get('changedCount') or 0}\n"
        f"К обновлению: {pending_count}{note}"
    )


def _format_push_payload(group: str, payload: dict[str, Any]) -> str:
    return (
        "Обновление цен\n"
        f"Группа: {group}\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Статус: {payload.get('status') or '-'}\n"
        f"Запланировано: {payload.get('plannedCount') or 0}\n"
        f"Отправлено: {payload.get('pushedCount') or 0}\n"
        f"Ошибок: {payload.get('failedCount') or 0}\n"
        f"Пропущено: {payload.get('skippedCount') or 0}"
    )


def _format_push_wait_payload(group: str, payload: dict[str, Any], reason: str) -> str:
    return (
        "Обновление цен уже выполняется\n"
        f"Группа: {group}\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Причина: {reason}.\n"
        f"Статус: {payload.get('status') or '-'}\n"
        f"Запланировано: {payload.get('plannedCount') or 0}\n"
        f"Отправлено: {payload.get('pushedCount') or 0}\n"
        f"Ошибок: {payload.get('failedCount') or 0}\n"
        f"Пропущено: {payload.get('skippedCount') or 0}"
    )


def _mirror_group_feed_to_cloud(group: str) -> dict[str, Any]:
    group_payload = list_kaspi_pricing_products(
        group_query=group,
        search_query="",
        include_items=False,
    )
    planned_count = _pending_change_count(group_payload)
    feed_payload = build_kaspi_pricing_feed()
    status = {
        "ok": True,
        "status": "manual_update",
        "trigger": "telegram",
        "groupQuery": group,
        "checkedAt": group_payload.get("lastRepricedAt") or "",
        "checkedCount": int(group_payload.get("checkedCount") or 0),
        "changedCount": planned_count,
        "errorCount": 0,
        "feedGeneratedAt": feed_payload.get("generatedAt"),
        "feedUrl": get_kaspi_pricing_cloud_feed_url(),
    }
    feed_text = KASPI_PRICING_FEED_PATH.read_text(encoding="utf-8")
    mirror_payload = mirror_kaspi_pricing_feed(feed_text, status)
    return {
        "status": "mirrored",
        "groupQuery": group,
        "plannedCount": planned_count,
        "pushedCount": planned_count,
        "failedCount": 0,
        "skippedCount": 0,
        "lastError": "",
        "feedUrl": mirror_payload.get("feedUrl") or get_kaspi_pricing_cloud_feed_url(),
        "items": [],
    }


def _format_auto_started_payload(payload: dict[str, Any]) -> str:
    return (
        "Автоцикл запущен\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Группа: {payload.get('groupQuery') or '-'}\n"
        f"Интервал: {payload.get('intervalMinutes') or KASPI_PRICING_AUTO_DEFAULT_INTERVAL_MINUTES} мин.\n"
        f"Следующий запуск: {payload.get('nextRunAt') or '-'}"
    )


def _format_auto_stopped_payload(payload: dict[str, Any]) -> str:
    return (
        "Автоцикл остановлен\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Группа: {payload.get('groupQuery') or '-'}\n"
        f"Последний запуск: {payload.get('lastRunAt') or '-'}\n"
        f"Ошибка: {payload.get('lastError') or '-'}"
    )


def _format_status_payload(auto_status: dict[str, Any], push_status: dict[str, Any]) -> str:
    return (
        "Статус Kaspi pricing\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Автоцикл: {auto_status.get('status') or '-'}\n"
        f"Группа: {auto_status.get('groupQuery') or '-'}\n"
        f"Последний запуск: {auto_status.get('lastRunAt') or '-'}\n"
        f"Проверено: {auto_status.get('lastCheckedCount') or 0}\n"
        f"Изменено: {auto_status.get('lastChangedCount') or 0}\n"
        f"Отправлено: {auto_status.get('lastPushedCount') or 0}\n"
        f"Ошибка: {auto_status.get('lastError') or '-'}\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Обновление цен: {push_status.get('status') or '-'}\n"
        f"Запланировано: {push_status.get('plannedCount') or 0}\n"
        f"Отправлено: {push_status.get('pushedCount') or 0}\n"
        f"Ошибок: {push_status.get('failedCount') or 0}\n"
        f"Пропущено: {push_status.get('skippedCount') or 0}"
    )


def _format_auto_notification(auto_status: dict[str, Any]) -> str:
    auth_text = (
        "\n\nТребуется авторизация Kaspi\nЕсли бот запросил номер и SMS-код, пройдите авторизацию; "
        "после успешной авторизации автоцикл продолжит на следующем запуске или запустите проверку вручную."
        if _has_auth_required_error(auto_status)
        else ""
    )
    return (
        "Автоцикл Kaspi завершил проверку\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Группа: {auto_status.get('groupQuery') or '-'}\n"
        f"Проверено: {auto_status.get('lastCheckedCount') or 0}\n"
        f"Изменено: {auto_status.get('lastChangedCount') or 0}\n"
        f"Отправлено: {auto_status.get('lastPushedCount') or 0}\n"
        f"Ошибка: {auto_status.get('lastError') or '-'}{auth_text}"
    )


def _format_push_status_notification(push_status: dict[str, Any]) -> str:
    items = push_status.get("items") if isinstance(push_status.get("items"), list) else []
    item_count = len([item for item in items if isinstance(item, dict)])
    auth_text = (
        "\n\nТребуется авторизация Kaspi\nЕсли бот запросил номер и SMS-код, пройдите авторизацию; "
        "после успешной авторизации нажмите \"Проверить группу\" или дождитесь следующего автоцикла."
        if _has_auth_required_error(push_status)
        else ""
    )
    details_text = "\nСписок товаров доступен по кнопке." if item_count else ""
    return (
        "Обновление цен Kaspi завершено\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Группа: {push_status.get('groupQuery') or '-'}\n"
        f"Статус: {push_status.get('status') or '-'}\n"
        f"Отправлено: {push_status.get('pushedCount') or 0}\n"
        f"Ошибок: {push_status.get('failedCount') or 0}\n"
        f"Пропущено: {push_status.get('skippedCount') or 0}\n"
        f"Товаров в ответе: {item_count}\n"
        f"Ошибка: {push_status.get('lastError') or '-'}{details_text}{auth_text}"
    )


def _format_push_status_notification_details(push_status: dict[str, Any]) -> str:
    item_lines = _format_push_status_item_lines(push_status)
    if not item_lines:
        item_lines = "Товаров в ответе нет."
    return (
        "Обновление цен Kaspi: детали\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Группа: {push_status.get('groupQuery') or '-'}\n"
        f"Статус: {push_status.get('status') or '-'}\n"
        f"{KASPI_PRICING_TELEGRAM_SEPARATOR}\n"
        f"Товары:\n{item_lines}"
    )


def _format_push_status_item_lines(push_status: dict[str, Any]) -> str:
    items = push_status.get("items") if isinstance(push_status.get("items"), list) else []
    visible_items = [
        item
        for item in items
        if isinstance(item, dict) and str(item.get("status") or "").strip().lower() != "skipped"
    ]
    if not visible_items:
        visible_items = [item for item in items if isinstance(item, dict)]
    lines = [_format_push_status_item_line(item) for item in visible_items[:5]]
    hidden_count = max(0, len(visible_items) - len(lines))
    if hidden_count:
        lines.append(f"...и еще {hidden_count} SKU.")
    return f"\n{KASPI_PRICING_TELEGRAM_SEPARATOR}\n".join(line for line in lines if line)


def _format_push_status_item_line(item: dict[str, Any]) -> str:
    sku = str(item.get("sku") or "-").strip()
    model = _shorten(str(item.get("model") or "").strip(), 42)
    current_price = _format_price(item.get("currentPrice"))
    suggested_price = _format_price(item.get("suggestedPrice"))
    status = str(item.get("status") or "-").strip()
    message = str(item.get("message") or "").strip()
    price_text = (
        f"{current_price} -> {suggested_price}"
        if suggested_price != "-" and suggested_price != current_price
        else suggested_price
    )
    model_text = f" {model}" if model else ""
    message_text = f". {message}" if message else ""
    return (
        f"SKU: {sku}{model_text}\n"
        f"Цена: {price_text}\n"
        f"Статус: {status}{message_text}"
    )


def _has_auth_required_error(payload: dict[str, Any]) -> bool:
    haystack = " ".join(
        [
            str(payload.get("lastError") or ""),
            *[
                str(item.get("message") or "")
                for item in payload.get("items") or []
                if isinstance(item, dict)
            ],
        ]
    ).lower()
    return "авторизац" in haystack or "auth" in haystack or "login" in haystack


def _seller_http_auth_active() -> bool:
    try:
        from backend.kaspi_seller_http_auth import is_kaspi_seller_http_auth_running

        return is_kaspi_seller_http_auth_running()
    except Exception:
        return False
