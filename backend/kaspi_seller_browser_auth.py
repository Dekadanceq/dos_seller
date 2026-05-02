from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
import json

from backend.kaspi_seller_api import KaspiSellerApi, KaspiSellerContext
from backend.kaspi_seller_http_auth import (
    DEFAULT_CITY_ID,
    IDMC_CONTINUE_URL,
    IDMC_LOGIN_API_URL,
    IDMC_LOGIN_URL,
    KaspiSellerHttpAuthError,
    _broadcast_phone_prompt,
    _get_next_update_offset,
    _wait_for_code_reply,
    _wait_for_phone_reply,
    build_code_prompt,
)
from backend.telegram_auth_bot import TelegramBotError, build_telegram_auth_bot


ROOT_DIR = Path(__file__).resolve().parent.parent
SELLER_PRODUCTS_URL = "https://kaspi.kz/mc/#/products"
LOCAL_CHROMIUM_LIB_ROOT = Path.home() / ".local" / "chromium-libs" / "root"
TRUTHY_VALUES = {"1", "true", "yes", "on", "y", "да"}


class KaspiSellerBrowserAuthError(KaspiSellerHttpAuthError):
    """Raised when browser-based Kaspi seller authorization cannot be completed."""


def is_kaspi_seller_browser_auth_enabled() -> bool:
    return (
        str(os.environ.get("KASPI_SELLER_BROWSER_AUTH_ENABLED") or "")
        .strip()
        .lower()
        in TRUTHY_VALUES
    )


def build_kaspi_seller_api_via_telegram_browser_auth(
    *,
    intro_message: str,
    merchant_uid: str,
    city_id: str = "",
    store_id: str = "",
) -> KaspiSellerApi | None:
    normalized_merchant_uid = str(merchant_uid or "").strip()
    if not normalized_merchant_uid:
        raise KaspiSellerBrowserAuthError("Не найден merchantId для авторизации Kaspi seller.")

    bot = build_telegram_auth_bot()
    if bot is None:
        return None

    try:
        browser_api = _build_browser_api_with_telegram_codes(
            bot=bot,
            intro_message=intro_message,
            merchant_uid=normalized_merchant_uid,
            city_id=city_id or DEFAULT_CITY_ID,
            store_id=store_id,
        )
    except TelegramBotError as exc:
        raise KaspiSellerBrowserAuthError(f"Telegram auth flow failed: {exc}") from exc
    return browser_api


def _build_browser_api_with_telegram_codes(
    *,
    bot: Any,
    intro_message: str,
    merchant_uid: str,
    city_id: str,
    store_id: str,
) -> KaspiSellerApi | None:
    _prepare_playwright_environment()
    sync_playwright = _import_sync_playwright()
    profile_dir = _browser_profile_dir()

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile_dir),
            headless=_browser_headless(),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            next_offset = _get_next_update_offset(bot)
            phone_prompt_ids = _broadcast_phone_prompt(bot, intro_message)
            phone_result = _wait_for_phone_reply(
                bot,
                prompt_message_ids=phone_prompt_ids,
                offset=next_offset,
            )
            if phone_result is None:
                return None

            phone_number, phone_message, next_offset = phone_result
            phone_submit_response = _submit_login_payload_response(
                page,
                {"_ph": phone_number},
                navigate=True,
            )
            phone_submit_status = int(phone_submit_response.get("status") or 0)
            if phone_submit_status != 200:
                bot.send_message(
                    phone_message.chat_id,
                    f"Не удалось запросить SMS для номера {phone_number}. Kaspi вернул {phone_submit_status}.",
                )
                return None

            code_prompt = bot.send_message(phone_message.chat_id, build_code_prompt(phone_number))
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
                    bot.send_message(
                        phone_message.chat_id,
                        "Время действия SMS-кода истекло. Запустите авторизацию еще раз.",
                    )
                    return None

                sms_code, _code_message, next_offset = code_result
                submit_response = _submit_login_payload_response(
                    page,
                    {"_c": sms_code},
                    navigate=False,
                )
                submit_status = int(submit_response.get("status") or 0)
                if submit_status == 200:
                    bot.send_message(
                        phone_message.chat_id,
                        "Код принят. Проверяю доступ к кабинету Kaspi seller.",
                    )
                    return _build_api_from_browser_context(
                        page=page,
                        context=context,
                        merchant_uid=merchant_uid,
                        city_id=city_id,
                        store_id=store_id,
                        redirect_url=_extract_redirect_url(submit_response),
                    )

                if submit_status == 401:
                    phone_retry_response = _submit_login_payload_response(
                        page,
                        {"_ph": phone_number},
                        navigate=True,
                    )
                    phone_retry_status = int(phone_retry_response.get("status") or 0)
                    if phone_retry_status != 200:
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

                bot.send_message(
                    phone_message.chat_id,
                    f"Не удалось подтвердить код в Kaspi. Kaspi вернул {submit_status}.",
                )
                return None
        finally:
            try:
                context.close()
            except Exception:
                pass


def _build_api_from_browser_context(
    *,
    page: Any,
    context: Any,
    merchant_uid: str,
    city_id: str,
    store_id: str,
    redirect_url: str = "",
) -> KaspiSellerApi:
    user_agent = _safe_page_user_agent(page)
    cookies = _safe_context_cookies(context)
    target_redirect_url = _normalize_redirect_url(redirect_url) or IDMC_CONTINUE_URL
    try:
        page.goto(target_redirect_url, wait_until="commit", timeout=30000)
    except Exception:
        pass
    redirected_cookies = _safe_context_cookies(context)
    if redirected_cookies:
        cookies = redirected_cookies
    if not cookies:
        raise KaspiSellerBrowserAuthError("Kaspi не вернул cookies после browser-авторизации.")
    api = KaspiSellerApi(
        KaspiSellerContext(
            merchant_uid=str(merchant_uid or "").strip(),
            city_id=str(city_id or DEFAULT_CITY_ID).strip(),
            store_id=str(store_id or "").strip(),
            user_agent=user_agent,
            cookies=cookies,
        )
    )
    resolved_city_id, resolved_store_id = api.resolve_default_store()
    api.context = KaspiSellerContext(
        merchant_uid=api.context.merchant_uid,
        city_id=str(resolved_city_id or api.context.city_id or "").strip(),
        store_id=str(resolved_store_id or api.context.store_id or "").strip(),
        user_agent=api.context.user_agent,
        cookies=api.context.cookies,
    )
    return api


def _safe_page_user_agent(page: Any) -> str:
    try:
        user_agent = str(page.evaluate("() => navigator.userAgent") or "").strip()
    except Exception:
        user_agent = ""
    return user_agent or "Mozilla/5.0 dos-seller-kaspi-seller-browser-auth"


def _safe_context_cookies(context: Any) -> tuple[dict[str, Any], ...]:
    try:
        raw_cookies = context.cookies()
    except Exception:
        return ()
    return _seller_api_cookies_from_browser_cookies(raw_cookies)


def _seller_api_cookies_from_browser_cookies(
    raw_cookies: list[dict[str, Any]],
) -> tuple[dict[str, Any], ...]:
    cookies: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for cookie in raw_cookies:
        if not isinstance(cookie, dict):
            continue
        normalized = _normalize_playwright_cookie(cookie)
        _append_cookie_once(cookies, seen, normalized)
        if not _cookie_domain_matches_host(normalized["domain"], "mc.shop.kaspi.kz"):
            _append_cookie_once(
                cookies,
                seen,
                {
                    **normalized,
                    "domain": "mc.shop.kaspi.kz",
                    "path": "/",
                },
            )
    return tuple(cookies)


def _append_cookie_once(
    cookies: list[dict[str, Any]],
    seen: set[tuple[str, str, str]],
    payload: dict[str, Any],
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


def _submit_login_payload_response(
    page: Any,
    payload: dict[str, Any],
    *,
    navigate: bool,
) -> dict[str, Any]:
    if navigate:
        page.goto(IDMC_LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
    result = page.evaluate(
        """
        async ({url, payload}) => {
          try {
            const response = await fetch(url, {
              method: 'POST',
              credentials: 'include',
              headers: {'Content-Type': 'application/json;charset=UTF-8'},
              body: JSON.stringify(payload),
            });
            return {status: response.status, text: await response.text()};
          } catch (error) {
            return {status: 0, error: String(error)};
          }
        }
        """,
        {"url": IDMC_LOGIN_API_URL, "payload": payload},
    )
    if not isinstance(result, dict):
        raise KaspiSellerBrowserAuthError("Kaspi login returned an unexpected browser response.")
    text = str(result.get("text") or "")
    try:
        parsed = json.loads(text) if text else {}
    except json.JSONDecodeError:
        parsed = {}
    result["json"] = parsed if isinstance(parsed, dict) else {}
    return result


def _extract_redirect_url(response: dict[str, Any]) -> str:
    payload = response.get("json")
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("redirectUrl") or "").strip()


def _normalize_redirect_url(value: str) -> str:
    raw_value = str(value or "").strip()
    if not raw_value:
        return ""
    return urljoin(IDMC_LOGIN_URL, raw_value)


def _normalize_playwright_cookie(cookie: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(cookie.get("name") or ""),
        "value": str(cookie.get("value") or ""),
        "domain": str(cookie.get("domain") or ""),
        "path": str(cookie.get("path") or "/"),
    }


def _prepare_playwright_environment() -> None:
    lib_paths = [
        LOCAL_CHROMIUM_LIB_ROOT / "usr" / "lib" / "x86_64-linux-gnu",
        LOCAL_CHROMIUM_LIB_ROOT / "lib" / "x86_64-linux-gnu",
    ]
    existing_paths = [str(path) for path in lib_paths if path.exists()]
    explicit_path = str(os.environ.get("KASPI_PLAYWRIGHT_LD_LIBRARY_PATH") or "").strip()
    if explicit_path:
        existing_paths.insert(0, explicit_path)
    if not existing_paths:
        return
    current = str(os.environ.get("LD_LIBRARY_PATH") or "")
    parts = [*existing_paths, *[item for item in current.split(":") if item]]
    deduped: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if part in seen:
            continue
        seen.add(part)
        deduped.append(part)
    os.environ["LD_LIBRARY_PATH"] = ":".join(deduped)


def _import_sync_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise KaspiSellerBrowserAuthError(
            "Playwright не установлен на VM. Установите python3 -m pip install --user playwright."
        ) from exc
    return sync_playwright


def _browser_profile_dir() -> Path:
    raw_path = str(os.environ.get("KASPI_SELLER_BROWSER_PROFILE_DIR") or "").strip()
    profile_dir = Path(raw_path) if raw_path else ROOT_DIR / "output" / "kaspi_seller_browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    return profile_dir


def _browser_headless() -> bool:
    raw_value = str(os.environ.get("KASPI_SELLER_BROWSER_HEADLESS") or "true").strip().lower()
    return raw_value not in {"0", "false", "no", "off", "нет"}
