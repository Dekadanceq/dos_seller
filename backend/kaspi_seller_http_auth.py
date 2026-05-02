from __future__ import annotations

from http.cookiejar import CookieJar
import json
import os
import re
import threading
import time
from typing import Any
import urllib.error
import urllib.request

from backend.kaspi_seller_api import KaspiSellerApi, KaspiSellerContext
from backend.telegram_auth_bot import (
    TelegramBotError,
    TelegramIncomingMessage,
    build_telegram_auth_bot,
    parse_text_message,
)


IDMC_LOGIN_URL = "https://idmc.shop.kaspi.kz/login"
IDMC_LOGIN_API_URL = "https://idmc.shop.kaspi.kz/api/p/login"
IDMC_CONTINUE_URL = "https://idmc.shop.kaspi.kz/?continue"
SELLER_API_COOKIE_HOST = "mc.shop.kaspi.kz"
DEFAULT_CITY_ID = "750000000"
PHONE_REPLY_TIMEOUT_SECONDS = 1800.0
CODE_TTL_SECONDS = 60
POLL_TIMEOUT_SECONDS = 30
POLL_INTERVAL_SECONDS = 1.0
POLL_DRAIN_SECONDS = 8.0
PHONE_DIGITS_PATTERN = re.compile(r"\d")
CODE_PATTERN = re.compile(r"(?<!\d)(\d{6})(?!\d)")
PHONE_PREFIX_PATTERN = re.compile(r"^\s*(номер|phone)\b", re.IGNORECASE)
CODE_PREFIX_PATTERN = re.compile(r"^\s*(код|code)\b", re.IGNORECASE)
RUNNING_AUTH_STATUSES = {
    "starting",
    "waiting_phone",
    "submitting_phone",
    "sms_requested",
    "waiting_code",
    "wrong_code_resending_sms",
}
KASPI_SELLER_HTTP_AUTH_LOCK = threading.RLock()
KASPI_SELLER_HTTP_AUTH_STATE: dict[str, Any] = {
    "status": "idle",
    "lastError": "",
}


class KaspiSellerHttpAuthError(RuntimeError):
    """Raised when Kaspi seller HTTP authorization cannot be completed."""


def build_kaspi_seller_api_via_telegram_http_auth(
    *,
    intro_message: str,
    merchant_uid: str,
    city_id: str = "",
    store_id: str = "",
) -> KaspiSellerApi | None:
    normalized_merchant_uid = str(merchant_uid or "").strip()
    if not normalized_merchant_uid:
        raise KaspiSellerHttpAuthError("Не найден merchantId для авторизации Kaspi seller.")

    _set_auth_state(status="starting", lastError="")
    pricing_polling_was_running = _pause_kaspi_pricing_telegram_polling()
    try:
        bot = build_telegram_auth_bot()
        if bot is None:
            _set_auth_state(status="disabled")
            return None

        time.sleep(_poll_drain_seconds())
        next_offset = _get_next_update_offset(bot)
        phone_prompt_ids = _broadcast_phone_prompt(bot, intro_message)
        _set_auth_state(status="waiting_phone")
        phone_result = _wait_for_phone_reply(
            bot,
            prompt_message_ids=phone_prompt_ids,
            offset=next_offset,
        )
        if phone_result is None:
            _set_auth_state(status="phone_timeout")
            return None
        phone_number, phone_message, next_offset = phone_result

        login_session = KaspiSellerHttpLoginSession()
        _set_auth_state(status="submitting_phone")
        phone_submit_status = login_session.submit_phone(phone_number)
        if phone_submit_status != 200:
            _set_auth_state(status="phone_submit_failed", lastError=str(phone_submit_status))
            bot.send_message(
                phone_message.chat_id,
                f"Не удалось запросить SMS для номера {phone_number}. Kaspi вернул {phone_submit_status}.",
            )
            return None

        _set_auth_state(status="sms_requested")
        code_prompt = bot.send_message(phone_message.chat_id, build_code_prompt(phone_number))
        code_prompt_ids = {phone_message.chat_id: int(code_prompt["message_id"])}

        while True:
            _set_auth_state(status="waiting_code")
            code_result = _wait_for_code_reply(
                bot,
                prompt_message_ids=code_prompt_ids,
                offset=next_offset,
                expected_chat_id=phone_message.chat_id,
                expected_user_id=phone_message.user_id,
            )
            if code_result is None:
                _set_auth_state(status="code_timeout")
                bot.send_message(
                    phone_message.chat_id,
                    "Время действия SMS-кода истекло. Автоцикл запросит авторизацию заново.",
                )
                return None

            sms_code, _code_message, next_offset = code_result
            submit_status = login_session.submit_code(sms_code)
            if submit_status == 200:
                login_session.complete_login_redirect()
                context = login_session.build_context(
                    merchant_uid=normalized_merchant_uid,
                    city_id=city_id or DEFAULT_CITY_ID,
                    store_id=store_id,
                )
                api = KaspiSellerApi(context)
                bot.send_message(
                    phone_message.chat_id,
                    "Код принят. Проверяю доступ к кабинету Kaspi seller.",
                )
                _set_auth_state(status="code_accepted", lastError="")
                return api

            if submit_status == 401:
                _set_auth_state(status="wrong_code_resending_sms")
                phone_retry_status = login_session.submit_phone(phone_number)
                if phone_retry_status != 200:
                    _set_auth_state(status="sms_resend_failed", lastError=str(phone_retry_status))
                    bot.send_message(
                        phone_message.chat_id,
                        "Код не подошел, и Kaspi не выслал новый SMS. Повторите авторизацию позже.",
                    )
                    return None
                retry_prompt = bot.send_message(
                    phone_message.chat_id,
                    build_code_prompt(
                        phone_number,
                        intro="Код не подошел. Запросил новый SMS на тот же номер.",
                    ),
                )
                code_prompt_ids[phone_message.chat_id] = int(retry_prompt["message_id"])
                continue

            _set_auth_state(status="code_submit_failed", lastError=str(submit_status))
            bot.send_message(
                phone_message.chat_id,
                f"Не удалось подтвердить код в Kaspi. Kaspi вернул {submit_status}.",
            )
            return None
    except TelegramBotError as exc:
        _set_auth_state(status="telegram_error", lastError=str(exc))
        raise KaspiSellerHttpAuthError(f"Telegram auth flow failed: {exc}") from exc
    finally:
        if pricing_polling_was_running:
            _resume_kaspi_pricing_telegram_polling()


class KaspiSellerHttpLoginSession:
    def __init__(self) -> None:
        self.cookie_jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookie_jar))
        self.user_agent = "Mozilla/5.0 dos-seller-kaspi-seller-auth"

    def submit_phone(self, phone_number: str) -> int:
        self._request_text("GET", IDMC_LOGIN_URL)
        return self._submit_login_payload({"_ph": phone_number})

    def submit_code(self, sms_code: str) -> int:
        return self._submit_login_payload({"_c": sms_code})

    def complete_login_redirect(self) -> None:
        self._request_text("GET", IDMC_CONTINUE_URL)

    def build_context(
        self,
        *,
        merchant_uid: str,
        city_id: str,
        store_id: str,
    ) -> KaspiSellerContext:
        cookies = _seller_api_cookies_from_cookie_jar(self.cookie_jar)
        if not cookies:
            raise KaspiSellerHttpAuthError("Kaspi не вернул cookies после авторизации.")
        return KaspiSellerContext(
            merchant_uid=str(merchant_uid or "").strip(),
            city_id=str(city_id or DEFAULT_CITY_ID).strip(),
            store_id=str(store_id or "").strip(),
            user_agent=self.user_agent,
            cookies=cookies,
        )

    def _submit_login_payload(self, payload: dict[str, Any]) -> int:
        try:
            _body, status = self._request_text("POST", IDMC_LOGIN_API_URL, payload)
        except urllib.error.HTTPError as exc:
            return int(exc.code or 0)
        return status

    def _request_text(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[str, int]:
        data = None
        headers = {
            "Accept": "application/json, text/plain, */*",
            "User-Agent": self.user_agent,
            "Origin": "https://idmc.shop.kaspi.kz",
            "Referer": IDMC_LOGIN_URL,
        }
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json;charset=UTF-8"
        request = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with self.opener.open(request, timeout=30) as response:
                body = response.read().decode("utf-8", errors="replace")
                return body, int(response.status or 0)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise KaspiSellerHttpAuthError("Kaspi seller auth endpoint не ответил вовремя.") from exc


def _seller_api_cookies_from_cookie_jar(cookie_jar: CookieJar) -> tuple[dict[str, str], ...]:
    cookies: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for cookie in cookie_jar:
        if not cookie.name:
            continue
        payload = {
            "name": str(cookie.name),
            "value": str(cookie.value),
            "domain": str(cookie.domain or ""),
            "path": str(cookie.path or "/"),
        }
        _append_cookie_once(cookies, seen, payload)
        if not _cookie_domain_matches_host(payload["domain"], SELLER_API_COOKIE_HOST):
            seller_cookie = {
                **payload,
                "domain": SELLER_API_COOKIE_HOST,
                "path": "/",
            }
            _append_cookie_once(cookies, seen, seller_cookie)
    return tuple(cookies)


def _append_cookie_once(
    cookies: list[dict[str, str]],
    seen: set[tuple[str, str, str]],
    payload: dict[str, str],
) -> None:
    key = (
        str(payload.get("name") or ""),
        str(payload.get("domain") or "").lower(),
        str(payload.get("path") or "/"),
    )
    if not key[0] or key in seen:
        return
    seen.add(key)
    cookies.append(payload)


def _cookie_domain_matches_host(domain: str, host: str) -> bool:
    normalized_domain = str(domain or "").lstrip(".").lower()
    normalized_host = str(host or "").lower()
    if not normalized_domain or not normalized_host:
        return False
    return normalized_host == normalized_domain or normalized_host.endswith(f".{normalized_domain}")


def get_kaspi_seller_http_auth_status() -> dict[str, Any]:
    with KASPI_SELLER_HTTP_AUTH_LOCK:
        return dict(KASPI_SELLER_HTTP_AUTH_STATE)


def is_kaspi_seller_http_auth_running() -> bool:
    with KASPI_SELLER_HTTP_AUTH_LOCK:
        return str(KASPI_SELLER_HTTP_AUTH_STATE.get("status") or "") in RUNNING_AUTH_STATUSES


def _set_auth_state(**updates: Any) -> None:
    with KASPI_SELLER_HTTP_AUTH_LOCK:
        KASPI_SELLER_HTTP_AUTH_STATE.update(updates)


def _poll_drain_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("KASPI_SELLER_HTTP_AUTH_POLL_DRAIN_SECONDS") or POLL_DRAIN_SECONDS))
    except (TypeError, ValueError):
        return POLL_DRAIN_SECONDS


def build_code_prompt(phone_number: str, intro: str = "") -> str:
    intro_text = f"{str(intro).strip()}\n\n" if str(intro or "").strip() else ""
    return (
        f"{intro_text}"
        f"Номер {phone_number} принят.\n\n"
        f"Таймер: {CODE_TTL_SECONDS} секунд с момента отправки SMS.\n"
        "Ответьте на это сообщение SMS-кодом из 6 цифр.\n\n"
        "Или отправьте отдельным сообщением в этот чат:\n"
        "код 123456"
    )


def normalize_kz_phone_number(raw_text: str) -> str | None:
    digits = "".join(PHONE_DIGITS_PATTERN.findall(str(raw_text or "")))
    if len(digits) == 10:
        digits = f"7{digits}"
    if len(digits) != 11 or digits[0] not in {"7", "8"}:
        return None
    digits = f"7{digits[1:]}"
    return f"+7 ({digits[1:4]}) {digits[4:7]}-{digits[7:9]}-{digits[9:11]}"


def extract_sms_code(raw_text: str) -> str | None:
    match = CODE_PATTERN.search(str(raw_text or ""))
    return match.group(1) if match else None


def _broadcast_phone_prompt(bot, intro_message: str) -> dict[int, int]:
    text = (
        f"{str(intro_message or '').strip()}\n\n"
        "Ответьте номером в формате:\n"
        "+7 777 777 77 77\n\n"
        "Или отправьте отдельным сообщением:\n"
        "номер +7 777 777 77 77"
    ).strip()
    responses = bot.broadcast_message(text)
    result: dict[int, int] = {}
    for item in responses:
        chat = item.get("chat") or {}
        chat_id = chat.get("id")
        message_id = item.get("message_id")
        if isinstance(chat_id, int) and isinstance(message_id, int):
            result[chat_id] = message_id
    return result


def _wait_for_phone_reply(
    bot,
    *,
    prompt_message_ids: dict[int, int],
    offset: int | None,
) -> tuple[str, TelegramIncomingMessage, int] | None:
    return _wait_for_typed_reply(
        bot,
        prompt_message_ids=prompt_message_ids,
        offset=offset,
        timeout_seconds=PHONE_REPLY_TIMEOUT_SECONDS,
        normalizer=normalize_kz_phone_number,
        invalid_reply_template="Не понял номер. Ответьте номером в формате:\n+7 777 777 77 77",
    )


def _wait_for_code_reply(
    bot,
    *,
    prompt_message_ids: dict[int, int],
    offset: int | None,
    expected_chat_id: int,
    expected_user_id: int | None,
) -> tuple[str, TelegramIncomingMessage, int] | None:
    return _wait_for_typed_reply(
        bot,
        prompt_message_ids=prompt_message_ids,
        offset=offset,
        timeout_seconds=float(CODE_TTL_SECONDS),
        normalizer=extract_sms_code,
        invalid_reply_template="Не понял код. Ответьте SMS-кодом из 6 цифр.",
        expected_chat_id=expected_chat_id,
        expected_user_id=expected_user_id,
    )


def _wait_for_typed_reply(
    bot,
    *,
    prompt_message_ids: dict[int, int],
    offset: int | None,
    timeout_seconds: float,
    normalizer,
    invalid_reply_template: str,
    expected_chat_id: int | None = None,
    expected_user_id: int | None = None,
) -> tuple[str, TelegramIncomingMessage, int] | None:
    deadline = time.perf_counter() + max(0.0, timeout_seconds)
    next_offset = offset
    prompt_ids = dict(prompt_message_ids)

    while time.perf_counter() < deadline:
        updates = _get_updates_with_conflict_retry(
            bot,
            offset=next_offset,
            timeout_seconds=POLL_TIMEOUT_SECONDS,
        )
        for update in updates:
            update_id = int(update.get("update_id") or 0)
            next_offset = update_id + 1
            message = parse_text_message(update)
            if message is None:
                continue
            if expected_chat_id is not None and message.chat_id != expected_chat_id:
                continue
            if expected_user_id is not None and message.user_id != expected_user_id:
                continue
            expected_reply_id = prompt_ids.get(message.chat_id)
            if expected_reply_id is None:
                continue
            if message.reply_to_message_id != expected_reply_id and not _is_direct_auth_message(message.text):
                continue

            normalized = normalizer(message.text)
            if normalized:
                return normalized, message, next_offset

            reminder = bot.send_message(message.chat_id, invalid_reply_template)
            reminder_message_id = reminder.get("message_id")
            if isinstance(reminder_message_id, int):
                prompt_ids[message.chat_id] = reminder_message_id
        time.sleep(POLL_INTERVAL_SECONDS)
    return None


def _is_direct_auth_message(text: str) -> bool:
    normalized = str(text or "").strip()
    if not normalized:
        return False
    return bool(
        PHONE_PREFIX_PATTERN.search(normalized)
        or CODE_PREFIX_PATTERN.search(normalized)
        or normalize_kz_phone_number(normalized)
        or extract_sms_code(normalized)
    )


def _get_next_update_offset(bot) -> int | None:
    updates = _get_updates_with_conflict_retry(bot, offset=None, timeout_seconds=0)
    if not updates:
        return None
    return max(int(item.get("update_id") or 0) for item in updates) + 1


def _get_updates_with_conflict_retry(
    bot,
    *,
    offset: int | None,
    timeout_seconds: int,
) -> list[dict[str, Any]]:
    for attempt in range(1, 6):
        try:
            return bot.get_updates(offset=offset, timeout_seconds=timeout_seconds)
        except TelegramBotError as exc:
            if "409" not in str(exc) or attempt >= 5:
                raise
            time.sleep(3.0)
    return []


def _pause_kaspi_pricing_telegram_polling() -> bool:
    return False


def _resume_kaspi_pricing_telegram_polling() -> None:
    return
