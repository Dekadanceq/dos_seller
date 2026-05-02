from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from backend.config import AppConfig, load_config


class TelegramBotError(RuntimeError):
    """Raised when Telegram Bot API interaction fails."""


@dataclass(frozen=True)
class TelegramIncomingMessage:
    update_id: int
    chat_id: int
    text: str
    user_id: int | None
    username: str | None
    first_name: str | None
    reply_to_message_id: int | None


@dataclass(frozen=True)
class TelegramCallbackQuery:
    update_id: int
    callback_query_id: str
    chat_id: int
    message_id: int | None
    data: str
    user_id: int | None
    username: str | None
    first_name: str | None


class TelegramAuthBot:
    def __init__(self, token: str, allowed_chat_ids: tuple[int, ...] = ()) -> None:
        cleaned_token = (token or "").strip()
        if not cleaned_token:
            raise TelegramBotError("Пустой Telegram bot token.")
        self.token = cleaned_token
        self.allowed_chat_ids = tuple(int(chat_id) for chat_id in allowed_chat_ids)

    def broadcast_message(self, text: str) -> list[dict[str, Any]]:
        if not self.allowed_chat_ids:
            raise TelegramBotError("Не настроены TELEGRAM_CHAT_IDS для уведомлений.")
        return [self.send_message(chat_id, text) for chat_id in self.allowed_chat_ids]

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {"chat_id": int(chat_id), "text": str(text)}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._request_json("sendMessage", payload)

    def answer_callback_query(self, callback_query_id: str, text: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {"callback_query_id": str(callback_query_id)}
        if str(text or "").strip():
            payload["text"] = str(text).strip()
        return self._request_json("answerCallbackQuery", payload)

    def delete_message(self, chat_id: int, message_id: int) -> dict[str, Any]:
        payload = {"chat_id": int(chat_id), "message_id": int(message_id)}
        return self._request_json("deleteMessage", payload)

    def get_updates(self, offset: int | None = None, timeout_seconds: int = 0) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {}
        if offset is not None:
            payload["offset"] = int(offset)
        if timeout_seconds > 0:
            payload["timeout"] = int(timeout_seconds)
        response = self._request_json("getUpdates", payload)
        if not isinstance(response, list):
            raise TelegramBotError("Telegram getUpdates вернул неожиданный формат.")
        return [item for item in response if isinstance(item, dict)]

    def wait_for_allowed_text_message(
        self,
        *,
        offset: int | None = None,
        timeout_seconds: float = 300.0,
        poll_timeout_seconds: int = 30,
        poll_interval_seconds: float = 1.0,
    ) -> TelegramIncomingMessage | None:
        deadline = time.perf_counter() + max(0.0, timeout_seconds)
        current_offset = offset

        while time.perf_counter() < deadline:
            updates = self.get_updates(
                offset=current_offset,
                timeout_seconds=max(0, int(poll_timeout_seconds)),
            )
            for update in updates:
                update_id = int(update.get("update_id") or 0)
                current_offset = update_id + 1
                parsed = parse_text_message(update)
                if parsed is None:
                    continue
                if self.allowed_chat_ids and parsed.chat_id not in self.allowed_chat_ids:
                    continue
                return parsed
            if poll_interval_seconds > 0:
                time.sleep(poll_interval_seconds)
        return None

    def _request_json(self, method: str, payload: dict[str, Any]) -> Any:
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        request = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=60) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            raise TelegramBotError(
                f"Telegram API error {exc.code} for {method}: {body or exc.reason}"
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise TelegramBotError(f"Telegram API did not respond for {method}.") from exc

        try:
            payload_json = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TelegramBotError(f"Telegram API returned invalid JSON for {method}.") from exc

        if not isinstance(payload_json, dict) or not payload_json.get("ok"):
            raise TelegramBotError(f"Telegram API returned unsuccessful response for {method}.")
        return payload_json.get("result")


def build_telegram_auth_bot(config: AppConfig | None = None) -> TelegramAuthBot | None:
    resolved_config = config or load_config()
    if not resolved_config.telegram_bot_token:
        return None
    return TelegramAuthBot(
        resolved_config.telegram_bot_token,
        allowed_chat_ids=resolved_config.telegram_chat_ids,
    )


def parse_text_message(update: dict[str, Any]) -> TelegramIncomingMessage | None:
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    text = str(message.get("text") or "").strip()
    if not text:
        return None
    chat = message.get("chat")
    if not isinstance(chat, dict):
        return None
    chat_id = chat.get("id")
    if not isinstance(chat_id, int):
        return None
    sender = message.get("from")
    sender_dict = sender if isinstance(sender, dict) else {}
    sender_id = sender_dict.get("id")
    reply_to_message = message.get("reply_to_message")
    reply_to_message_id: int | None = None
    if isinstance(reply_to_message, dict):
        raw_message_id = reply_to_message.get("message_id")
        if isinstance(raw_message_id, int):
            reply_to_message_id = raw_message_id
    return TelegramIncomingMessage(
        update_id=int(update.get("update_id") or 0),
        chat_id=chat_id,
        text=text,
        user_id=sender_id if isinstance(sender_id, int) else None,
        username=_string_or_none(sender_dict.get("username")),
        first_name=_string_or_none(sender_dict.get("first_name")),
        reply_to_message_id=reply_to_message_id,
    )


def parse_callback_query(update: dict[str, Any]) -> TelegramCallbackQuery | None:
    callback_query = update.get("callback_query")
    if not isinstance(callback_query, dict):
        return None
    callback_query_id = _string_or_none(callback_query.get("id"))
    data = _string_or_none(callback_query.get("data"))
    if not callback_query_id or not data:
        return None
    message = callback_query.get("message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat")
    if not isinstance(chat, dict):
        return None
    chat_id = chat.get("id")
    if not isinstance(chat_id, int):
        return None
    raw_message_id = message.get("message_id")
    sender = callback_query.get("from")
    sender_dict = sender if isinstance(sender, dict) else {}
    sender_id = sender_dict.get("id")
    return TelegramCallbackQuery(
        update_id=int(update.get("update_id") or 0),
        callback_query_id=callback_query_id,
        chat_id=chat_id,
        message_id=raw_message_id if isinstance(raw_message_id, int) else None,
        data=data,
        user_id=sender_id if isinstance(sender_id, int) else None,
        username=_string_or_none(sender_dict.get("username")),
        first_name=_string_or_none(sender_dict.get("first_name")),
    )


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
