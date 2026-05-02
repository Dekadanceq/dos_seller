from __future__ import annotations

from datetime import datetime, timezone
import re
import time
from typing import Any

from selenium.webdriver.remote.webdriver import WebDriver

from backend.telegram_auth_bot import TelegramBotError, TelegramIncomingMessage, build_telegram_auth_bot


IDMC_LOGIN_URL = "https://idmc.shop.kaspi.kz/login"
IDMC_LOGIN_API_URL = "https://idmc.shop.kaspi.kz/api/p/login"
IDMC_CONTINUE_URL = "https://idmc.shop.kaspi.kz/?continue"
PHONE_REPLY_TIMEOUT_SECONDS = 1800.0
CODE_TTL_SECONDS = 60
CODE_REPLY_TIMEOUT_SECONDS = float(CODE_TTL_SECONDS)
POLL_TIMEOUT_SECONDS = 30
POLL_INTERVAL_SECONDS = 1.0
PHONE_DIGITS_PATTERN = re.compile(r"\d")
CODE_PATTERN = re.compile(r"(?<!\d)(\d{6})(?!\d)")
PHONE_PREFIX_PATTERN = re.compile(r"^\s*(номер|phone)\b", re.IGNORECASE)
CODE_PREFIX_PATTERN = re.compile(r"^\s*(код|code)\b", re.IGNORECASE)
KASPI_TELEGRAM_AUTH_STATE: dict[str, Any] = {
    "status": "idle",
    "startedAt": None,
    "phoneSubmittedAt": None,
    "smsRequestedAt": None,
    "codePromptAt": None,
    "finishedAt": None,
    "lastError": "",
}


class KaspiTelegramAuthError(RuntimeError):
    """Raised when Telegram-driven Kaspi authorization cannot proceed."""


def try_restore_kaspi_authorization_via_telegram(
    driver: WebDriver,
    intro_message: str,
) -> bool:
    _set_auth_state(status="starting", startedAt=_now_monotonic_marker(), lastError="")
    pricing_polling_was_running = _pause_kaspi_pricing_telegram_polling()
    try:
        bot = build_telegram_auth_bot()
        if bot is None:
            _set_auth_state(status="disabled", finishedAt=_now_monotonic_marker())
            return False

        next_offset = _get_next_update_offset(bot)
        phone_prompt_ids = _broadcast_phone_prompt(bot, intro_message)
        _set_auth_state(status="waiting_phone")
        phone_result = _wait_for_phone_reply(
            bot,
            prompt_message_ids=phone_prompt_ids,
            offset=next_offset,
        )
        if phone_result is None:
            _set_auth_state(status="phone_timeout", finishedAt=_now_monotonic_marker())
            return False
        phone_number, phone_message, next_offset = phone_result

        _set_auth_state(status="submitting_phone", phoneSubmittedAt=_now_monotonic_marker())
        phone_submit_status = _submit_login_phone(driver, phone_number)
        if phone_submit_status != 200:
            _set_auth_state(
                status="phone_submit_failed",
                finishedAt=_now_monotonic_marker(),
                lastError=f"Kaspi phone submit returned {phone_submit_status}",
            )
            bot.send_message(
                phone_message.chat_id,
                f"Не удалось запросить SMS для номера {phone_number}. Повторите позже.",
            )
            return False
        _set_auth_state(status="sms_requested", smsRequestedAt=_now_monotonic_marker())

        code_prompt = bot.send_message(
            phone_message.chat_id,
            build_code_prompt(phone_number),
        )
        _set_auth_state(status="waiting_code", codePromptAt=_now_monotonic_marker())
        code_prompt_ids = {phone_message.chat_id: int(code_prompt["message_id"])}

        while True:
            code_result = _wait_for_code_reply(
                bot,
                prompt_message_ids=code_prompt_ids,
                offset=next_offset,
                expected_chat_id=phone_message.chat_id,
                expected_user_id=phone_message.user_id,
            )
            if code_result is None:
                _set_auth_state(status="code_timeout", finishedAt=_now_monotonic_marker())
                bot.send_message(
                    phone_message.chat_id,
                    "Время действия SMS-кода истекло. Запустите авторизацию еще раз.",
                )
                return False
            sms_code, _code_message, next_offset = code_result
            submit_status = _submit_login_code(driver, sms_code)
            if submit_status == 200:
                _complete_login_redirect(driver)
                _set_auth_state(status="authorized", finishedAt=_now_monotonic_marker())
                bot.send_message(
                    phone_message.chat_id,
                    "Авторизация Kaspi успешно пройдена. Можно продолжать обновление цен.",
                )
                return True
            if submit_status == 401:
                _set_auth_state(status="wrong_code_resending_sms")
                phone_retry_status = _submit_login_phone(driver, phone_number)
                if phone_retry_status != 200:
                    _set_auth_state(
                        status="sms_resend_failed",
                        finishedAt=_now_monotonic_marker(),
                        lastError=f"Kaspi phone resubmit returned {phone_retry_status}",
                    )
                    bot.send_message(
                        phone_message.chat_id,
                        "Код не подошел, и Kaspi не выслал новый SMS. Повторите авторизацию позже.",
                    )
                    return False
                _set_auth_state(status="sms_requested", smsRequestedAt=_now_monotonic_marker())
                retry_prompt = bot.send_message(
                    phone_message.chat_id,
                    build_code_prompt(
                        phone_number,
                        intro=(
                            "Код не подошел. Запросил новый SMS на тот же номер."
                        ),
                    ),
                )
                _set_auth_state(status="waiting_code", codePromptAt=_now_monotonic_marker())
                code_prompt_ids[phone_message.chat_id] = int(retry_prompt["message_id"])
                continue

            _set_auth_state(
                status="code_submit_failed",
                finishedAt=_now_monotonic_marker(),
                lastError=f"Kaspi code submit returned {submit_status}",
            )
            bot.send_message(
                phone_message.chat_id,
                "Не удалось подтвердить код в Kaspi. Повторите авторизацию позже.",
            )
            return False
    except TelegramBotError as exc:
        _set_auth_state(
            status="telegram_error",
            finishedAt=_now_monotonic_marker(),
            lastError=str(exc),
        )
        raise KaspiTelegramAuthError(f"Telegram auth flow failed: {exc}") from exc
    finally:
        if pricing_polling_was_running:
            _resume_kaspi_pricing_telegram_polling()


def get_kaspi_telegram_auth_status() -> dict[str, Any]:
    return dict(KASPI_TELEGRAM_AUTH_STATE)


def build_phone_prompt(intro_message: str) -> str:
    normalized_intro = str(intro_message or "").strip()
    return (
        f"{normalized_intro}\n\n"
        "Ответьте на это сообщение номером в формате:\n"
        "+7 777 777 77 77\n\n"
        "Или отправьте отдельным сообщением в этот чат:\n"
        "номер +7 777 777 77 77"
    )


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
    if not match:
        return None
    return match.group(1)


def _broadcast_phone_prompt(bot, intro_message: str) -> dict[int, int]:
    responses = bot.broadcast_message(build_phone_prompt(intro_message))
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
        invalid_reply_template=(
            "Не понял номер. Ответьте на это сообщение номером в формате:\n+7 777 777 77 77"
        ),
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
        timeout_seconds=CODE_REPLY_TIMEOUT_SECONDS,
        normalizer=extract_sms_code,
        invalid_reply_template=(
            "Не понял код. Ответьте на это сообщение SMS-кодом из 6 цифр."
        ),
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
    allow_direct_messages: bool = True,
) -> tuple[str, TelegramIncomingMessage, int] | None:
    deadline = time.perf_counter() + max(0.0, timeout_seconds)
    next_offset = offset
    prompt_ids = dict(prompt_message_ids)

    while time.perf_counter() < deadline:
        updates = bot.get_updates(offset=next_offset, timeout_seconds=POLL_TIMEOUT_SECONDS)
        for update in updates:
            update_id = int(update.get("update_id") or 0)
            next_offset = update_id + 1
            message = _parse_allowed_reply(update)
            if message is None:
                continue
            if expected_chat_id is not None and message.chat_id != expected_chat_id:
                continue
            if expected_user_id is not None and message.user_id != expected_user_id:
                continue
            expected_reply_id = prompt_ids.get(message.chat_id)
            if expected_reply_id is None:
                continue
            if message.reply_to_message_id != expected_reply_id:
                if not allow_direct_messages:
                    continue
                if not _is_direct_auth_message(message.text):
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


def _get_next_update_offset(bot) -> int | None:
    updates = bot.get_updates(offset=None, timeout_seconds=0)
    if not updates:
        return None
    latest_update_id = max(int(item.get("update_id") or 0) for item in updates)
    return latest_update_id + 1


def _pause_kaspi_pricing_telegram_polling() -> bool:
    try:
        from backend import kaspi_pricing_telegram_bot
    except Exception:
        return False

    runner = kaspi_pricing_telegram_bot.KASPI_PRICING_TELEGRAM_RUNNER
    was_running = bool(runner and runner.is_alive())
    if was_running:
        timeout_seconds = max(10.0, float(runner.poll_timeout_seconds) + 10.0)
        kaspi_pricing_telegram_bot.stop_kaspi_pricing_telegram_bot(
            timeout_seconds=timeout_seconds,
        )
    return was_running


def _resume_kaspi_pricing_telegram_polling() -> None:
    try:
        from backend.kaspi_pricing_telegram_bot import start_kaspi_pricing_telegram_bot_if_configured

        start_kaspi_pricing_telegram_bot_if_configured()
    except Exception:
        return


def _parse_allowed_reply(update: dict[str, Any]) -> TelegramIncomingMessage | None:
    from backend.telegram_auth_bot import parse_text_message

    return parse_text_message(update)


def _set_auth_state(**updates: Any) -> None:
    KASPI_TELEGRAM_AUTH_STATE.update(updates)


def _now_monotonic_marker() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _is_direct_auth_message(text: str) -> bool:
    normalized = str(text or "").strip()
    if not normalized:
        return False
    if PHONE_PREFIX_PATTERN.search(normalized) or CODE_PREFIX_PATTERN.search(normalized):
        return True
    if normalize_kz_phone_number(normalized):
        return True
    if extract_sms_code(normalized):
        return True
    return False


def _submit_login_phone(driver: WebDriver, phone_number: str) -> int:
    return _submit_login_payload(driver, {"_ph": phone_number}, navigate_to_login=True)


def _submit_login_code(driver: WebDriver, sms_code: str) -> int:
    return _submit_login_payload(driver, {"_c": sms_code}, navigate_to_login=False)


def _submit_login_payload(driver: WebDriver, payload: dict[str, Any], *, navigate_to_login: bool) -> int:
    if navigate_to_login:
        driver.get(IDMC_LOGIN_URL)
    script = """
const url = arguments[0];
const payload = arguments[1];
const done = arguments[2];
fetch(url, {
  method: 'POST',
  credentials: 'include',
  headers: {'Content-Type': 'application/json;charset=UTF-8'},
  body: JSON.stringify(payload),
})
  .then(async (response) => done({status: response.status, text: await response.text()}))
  .catch((error) => done({status: 0, error: String(error)}));
"""
    result = driver.execute_async_script(script, IDMC_LOGIN_API_URL, payload)
    if not isinstance(result, dict):
        raise KaspiTelegramAuthError("Kaspi login returned an unexpected response.")
    return int(result.get("status") or 0)


def _complete_login_redirect(driver: WebDriver) -> None:
    driver.get(IDMC_CONTINUE_URL)
