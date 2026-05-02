from __future__ import annotations

from datetime import datetime, timezone
import os
import subprocess
import time
from typing import Any
from urllib.request import urlopen
from urllib.parse import quote
import json

from selenium import webdriver
from selenium.common.exceptions import SessionNotCreatedException, TimeoutException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from backend.kaspi_attach_log import (
    CURRENT_KASPI_FILTER_EVALUATION_VERSION,
    append_kaspi_attach_log,
    collect_processed_master_skus,
    write_kaspi_attach_skip_report,
)
from backend.kaspi_attach_rules import (
    KaspiCandidateEvaluation,
    KaspiFilterRules,
    build_candidate_evaluation,
    build_kaspi_filter_signature,
    extract_brand_restriction,
    extract_merchant_uid,
    extract_personal_brand_name,
    extract_product_code_from_url,
)
from backend.kaspi_attach_state import (
    KASPI_ATTACH_STATE_PATH,
    load_kaspi_attach_state,
    save_kaspi_attach_state,
)
from backend.kaspi_seller_api import (
    KaspiSellerApi,
    KaspiSellerApiAuthRequiredError,
    KaspiSellerApiError,
    KaspiSellerContext,
)
from backend.kaspi_telegram_auth import KaspiTelegramAuthError, try_restore_kaspi_authorization_via_telegram
from backend.telegram_auth_bot import TelegramBotError, build_telegram_auth_bot


SELLER_PRODUCTS_URL = "https://kaspi.kz/mc/#/products"
SELLER_ADD_PRODUCT_URL = "https://kaspi.kz/mc/#/add-product/v2"
PUBLIC_SEARCH_URL_TEMPLATE = (
    "https://kaspi.kz/shop/search/?text={query}&q={filters}&sort=relevance&filteredByCategory=false&sc="
)
SELLER_SEARCH_URL_TEMPLATE = "https://kaspi.kz/yml/product-view/mc/products?text={query}{page_suffix}"
SEARCH_READY_TEXT = "найдено:"
SEARCH_EMPTY_TEXT = "ничего не найдено"
DEFAULT_CITY_ID = "750000000"
SELLER_DEBUG_PORT = 9222
KASPI_CATEGORY_FACET = "category:Necklaces"
KASPI_AVAILABILITY_FACET = "availableInZones:Magnum_ZONE1"
KASPI_PRICE_FACET_PREFIX = "price:"
KASPI_PROOF_FACET_PREFIX = "Jewelry*Metal stamp:"
KASPI_COLOR_FACET_PREFIX = "Jewelry*Metal color:"
SELLER_SEARCH_REQUEST_ATTEMPTS = 3
SELLER_SEARCH_RETRY_DELAY_SECONDS = 2.0
SELLER_SEARCH_TRANSIENT_STATUSES = {0, 408, 425, 429, 500, 502, 503, 504}
SELLER_SEARCH_MAX_CONSECUTIVE_PAGE_ERRORS = 3
SELLER_SEARCH_AUTH_STATUSES = {401, 403}
AUTH_POLL_INTERVAL_SECONDS = 5.0
ATTACH_TIMEOUT_STREAK_LIMIT = 20
DEBUG_PROFILE_DIR_NAME = "kaspi_debug_profile"
STATUS_NOTIFICATION_INTERVAL_SECONDS = 3600.0


class KaspiAttachWorkflowError(RuntimeError):
    """Raised when the one-off Kaspi attach workflow cannot continue."""


class KaspiAttachPageErrorsPendingError(KaspiAttachWorkflowError):
    """Raised when seller search cannot continue from a page due to repeated errors."""

    def __init__(self, page_number: int):
        self.page_number = max(0, int(page_number))
        super().__init__(f"Kaspi seller search page {self.page_number} has unresolved errors.")


def run_kaspi_attach_workflow(
    rules: KaspiFilterRules,
    max_pages: int,
    max_products: int,
    dry_run: bool,
) -> dict[str, Any]:
    started_at = datetime.now(tz=timezone.utc)
    started_timer = time.perf_counter()
    results: list[dict[str, Any]] = []
    scanned_count = 0
    eligible_count = 0
    attached_count = 0
    skipped_restricted_count = 0
    skipped_processed_count = 0
    skip_report: dict[str, list[dict[str, Any]]] = {
        "filteredOut": [],
        "restricted": [],
        "processed": [],
        "duplicate": [],
        "searchPageErrors": [],
    }

    public_driver = _build_public_driver()
    seller_api: KaspiSellerApi | None = None
    seller_driver: webdriver.Chrome | None = _build_seller_driver()
    seen_master_skus: set[str] = set()
    processed_master_skus = collect_processed_master_skus(rules)
    filter_signature = build_kaspi_filter_signature(rules)
    attach_state = None if dry_run else load_kaspi_attach_state(rules)
    resume_page = _resolve_resume_page(attach_state)
    unresolved_page: int | None = None
    stop_reason: str | None = None
    consecutive_attach_timeout_errors = 0
    last_saved_resume_page = resume_page
    last_status_notification_monotonic: float | None = None
    if not dry_run:
        last_status_notification_monotonic = _maybe_send_hourly_status_notification(
            search_query=rules.search_query,
            resume_page=resume_page,
            scanned_count=scanned_count,
            eligible_count=eligible_count,
            attached_count=attached_count,
            skipped_restricted_count=skipped_restricted_count,
            skipped_processed_count=skipped_processed_count,
            elapsed_seconds=0.0,
            force=True,
            last_sent_monotonic=None,
        )

    try:
        page_iterator = (
            _iterate_public_product_pages(
                public_driver,
                rules,
                start_page=resume_page,
                max_pages=max_pages,
                processed_master_skus=processed_master_skus,
            )
            if rules.use_public_search_discovery
            else _iterate_seller_product_pages(
                seller_driver,
                rules,
                start_page=resume_page,
                max_pages=max_pages,
                processed_master_skus=processed_master_skus,
                skip_report=skip_report,
            )
        )
        for page_number, page_links, page_skipped_processed, page_skipped_items in page_iterator:
            page_interrupted = False
            skipped_processed_count += page_skipped_processed
            skip_report["processed"].extend(page_skipped_items)
            for product_link in page_links:
                if _limit_reached(scanned_count, max_products):
                    stop_reason = "max_products_reached"
                    page_interrupted = True
                    break

                card_started = time.perf_counter()
                evaluation = _inspect_public_product(public_driver, product_link, rules)
                scanned_count += 1
                if evaluation.master_sku and evaluation.master_sku in seen_master_skus:
                    elapsed_seconds = _round_duration(time.perf_counter() - card_started)
                    payload = {
                        "workflow": "kaspi_attach",
                        "status": "skipped_duplicate",
                        "sourceUrl": evaluation.source_url,
                        "masterSku": evaluation.master_sku,
                        "reasons": ["duplicate_master_sku"],
                        "elapsedSeconds": elapsed_seconds,
                    }
                    skip_report["duplicate"].append(
                        {
                            "masterSku": evaluation.master_sku,
                            "title": evaluation.title,
                            "sourceUrl": evaluation.source_url,
                        }
                    )
                    _append_result_log(payload)
                    _emit_progress(
                        scanned_count,
                        max_products,
                        "skipped_duplicate",
                        elapsed_seconds,
                        attached_count,
                        skipped_restricted_count,
                    )
                    continue
                if evaluation.master_sku:
                    seen_master_skus.add(evaluation.master_sku)

                if evaluation.master_sku and evaluation.master_sku in processed_master_skus:
                    elapsed_seconds = _round_duration(time.perf_counter() - card_started)
                    payload = {
                        "workflow": "kaspi_attach",
                        "status": "skipped_processed",
                        "sourceUrl": evaluation.source_url,
                        "masterSku": evaluation.master_sku,
                        "title": evaluation.title,
                        "brand": evaluation.brand,
                        "elapsedSeconds": elapsed_seconds,
                    }
                    skip_report["processed"].append(
                        {
                            "masterSku": evaluation.master_sku,
                            "title": evaluation.title,
                            "brand": evaluation.brand,
                            "sourceUrl": evaluation.source_url,
                        }
                    )
                    _append_result_log(payload)
                    skipped_processed_count += 1
                    _emit_progress(
                        scanned_count,
                        max_products,
                        "skipped_processed",
                        elapsed_seconds,
                        attached_count,
                        skipped_restricted_count,
                    )
                    continue

                if not evaluation.eligible:
                    elapsed_seconds = _round_duration(time.perf_counter() - card_started)
                    payload = {
                        "workflow": "kaspi_attach",
                        "status": "filtered_out",
                        "evaluationVersion": CURRENT_KASPI_FILTER_EVALUATION_VERSION,
                        "filterSignature": filter_signature,
                        "sourceUrl": evaluation.source_url,
                        "masterSku": evaluation.master_sku,
                        "title": evaluation.title,
                        "brand": evaluation.brand,
                        "weightGrams": evaluation.weight_grams,
                        "price": evaluation.price,
                        "reasons": list(evaluation.reasons),
                        "elapsedSeconds": elapsed_seconds,
                    }
                    skip_report["filteredOut"].append(
                        {
                            "masterSku": evaluation.master_sku,
                            "title": evaluation.title,
                            "brand": evaluation.brand,
                            "sourceUrl": evaluation.source_url,
                            "reasons": list(evaluation.reasons),
                        }
                    )
                    _append_result_log(payload)
                    _emit_progress(
                        scanned_count,
                        max_products,
                        "filtered_out",
                        elapsed_seconds,
                        attached_count,
                        skipped_restricted_count,
                    )
                    continue

                eligible_count += 1
                if dry_run:
                    elapsed_seconds = _round_duration(time.perf_counter() - card_started)
                    results.append(
                        {
                            "status": "eligible",
                            "masterSku": evaluation.master_sku,
                            "title": evaluation.title,
                            "brand": evaluation.brand,
                            "weightGrams": evaluation.weight_grams,
                            "price": evaluation.price,
                            "sourceUrl": evaluation.source_url,
                            "elapsedSeconds": elapsed_seconds,
                        }
                    )
                    _emit_progress(
                        scanned_count,
                        max_products,
                        "eligible",
                        elapsed_seconds,
                        attached_count,
                        skipped_restricted_count,
                    )
                    continue

                if seller_api is None:
                    seller_api = _build_seller_api(seller_driver)

                inspect_seconds = _round_duration(time.perf_counter() - card_started)
                while True:
                    try:
                        attach_result = _attach_candidate(seller_api, evaluation, rules)
                        break
                    except KaspiSellerApiAuthRequiredError:
                        _wait_for_seller_authorization(
                            seller_driver,
                            "Kaspi seller требует повторную авторизацию. Войдите в Chrome, процесс на паузе.",
                        )
                        seller_api = _build_seller_api(seller_driver)

                attach_result["inspectSeconds"] = inspect_seconds
                attach_result["elapsedSeconds"] = _round_duration(time.perf_counter() - card_started)
                results.append(attach_result)
                if attach_result["status"] == "attached":
                    attached_count += 1
                    consecutive_attach_timeout_errors = 0
                elif attach_result["status"] == "skipped_restricted":
                    skipped_restricted_count += 1
                    consecutive_attach_timeout_errors = 0
                    skip_report["restricted"].append(
                        {
                            "masterSku": attach_result.get("masterSku"),
                            "title": attach_result.get("title"),
                            "brand": attach_result.get("brand"),
                            "reason": attach_result.get("reason"),
                        }
                    )
                elif attach_result["status"] == "error":
                    if _is_seller_api_timeout_error(str(attach_result.get("error") or "")):
                        consecutive_attach_timeout_errors += 1
                    else:
                        consecutive_attach_timeout_errors = 0
                    if consecutive_attach_timeout_errors >= ATTACH_TIMEOUT_STREAK_LIMIT:
                        stop_reason = "seller_api_timeout_streak"
                        page_interrupted = True
                else:
                    consecutive_attach_timeout_errors = 0
                _emit_progress(
                    scanned_count,
                    max_products,
                    str(attach_result.get("status") or "unknown"),
                    float(attach_result.get("elapsedSeconds") or 0.0),
                    attached_count,
                    skipped_restricted_count,
                )
                if not dry_run:
                    last_status_notification_monotonic = _maybe_send_hourly_status_notification(
                        search_query=rules.search_query,
                        resume_page=resume_page,
                        scanned_count=scanned_count,
                        eligible_count=eligible_count,
                        attached_count=attached_count,
                        skipped_restricted_count=skipped_restricted_count,
                        skipped_processed_count=skipped_processed_count,
                        elapsed_seconds=time.perf_counter() - started_timer,
                        force=False,
                        last_sent_monotonic=last_status_notification_monotonic,
                    )
                if stop_reason:
                    break

            if page_interrupted and unresolved_page is None:
                unresolved_page = page_number
            if not dry_run:
                last_saved_resume_page = unresolved_page if unresolved_page is not None else page_number + 1
                save_kaspi_attach_state(
                    rules,
                    next_page=last_saved_resume_page,
                    status="paused" if stop_reason else "running",
                    stop_reason=stop_reason,
                )
            if stop_reason:
                break
    except KaspiAttachPageErrorsPendingError as exc:
        unresolved_page = exc.page_number
        stop_reason = "page_errors_pending"
    finally:
        public_driver.quit()
        if seller_driver is not None:
            seller_driver.quit()

    if not dry_run:
        final_resume_page = unresolved_page if unresolved_page is not None else last_saved_resume_page
        final_stop_reason = stop_reason or ("page_errors_pending" if unresolved_page is not None else None)
        final_state_status = "paused" if final_stop_reason else "completed"
        save_kaspi_attach_state(
            rules,
            next_page=final_resume_page,
            status=final_state_status,
            stop_reason=final_stop_reason,
        )
        last_saved_resume_page = final_resume_page

    total_duration_seconds = _round_duration(time.perf_counter() - started_timer)
    skip_report_payload = {
        "workflow": "kaspi_attach_skip_report",
        "searchQuery": rules.search_query,
        "startedAt": started_at.isoformat(),
        "finishedAt": datetime.now(tz=timezone.utc).isoformat(),
        "counts": {
            "filteredOut": len(skip_report["filteredOut"]),
            "restricted": len(skip_report["restricted"]),
            "processed": len(skip_report["processed"]),
            "duplicate": len(skip_report["duplicate"]),
            "searchPageErrors": len(skip_report["searchPageErrors"]),
        },
        "items": skip_report,
    }
    skip_report_path = write_kaspi_attach_skip_report(started_at, skip_report_payload)
    summary = _build_run_summary(
        search_query=rules.search_query,
        max_pages=max_pages,
        max_products=max_products,
        dry_run=dry_run,
        scanned_count=scanned_count,
        eligible_count=eligible_count,
        attached_count=attached_count,
        skipped_restricted_count=skipped_restricted_count,
        skipped_processed_count=skipped_processed_count,
        started_at=started_at,
        finished_at=datetime.now(tz=timezone.utc),
        total_duration_seconds=total_duration_seconds,
        results=results,
    )
    summary["startedFromPage"] = resume_page
    summary["resumeFromPage"] = last_saved_resume_page
    summary["stopReason"] = stop_reason or ("page_errors_pending" if unresolved_page is not None else None)
    summary["statePath"] = str(KASPI_ATTACH_STATE_PATH)
    summary["skipReportPath"] = skip_report_path
    summary["skipReportCounts"] = skip_report_payload["counts"]
    _append_result_log(summary)
    if not dry_run and summary["stopReason"] is None:
        _send_telegram_notification(_build_completion_notification_message(summary))
    return summary


def _build_public_driver() -> webdriver.Chrome:
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--window-size=1600,2200")
    return webdriver.Chrome(options=options)


def _build_seller_driver() -> webdriver.Chrome:
    options = Options()
    options.add_argument("--window-size=1600,2200")
    options.add_argument(f"--user-data-dir={_chrome_user_data_dir()}")
    options.add_argument("--profile-directory=Default")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    try:
        return webdriver.Chrome(options=options)
    except SessionNotCreatedException as exc:
        return _build_seller_driver_via_debug_port(exc)


def _chrome_user_data_dir() -> str:
    return os.path.join(os.environ["LOCALAPPDATA"], "Google", "Chrome", "User Data")


def _debug_chrome_user_data_dir() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "output", DEBUG_PROFILE_DIR_NAME)


def _build_seller_driver_via_debug_port(original_error: Exception) -> webdriver.Chrome:
    if not _debug_port_ready(SELLER_DEBUG_PORT):
        _launch_debug_chrome(SELLER_DEBUG_PORT)
        if not _wait_for_debug_port(SELLER_DEBUG_PORT, timeout_seconds=20):
            raise KaspiAttachWorkflowError(
                "Не удалось запустить Chrome с текущим профилем для Kaspi seller."
            ) from original_error

    options = Options()
    options.add_experimental_option("debuggerAddress", f"127.0.0.1:{SELLER_DEBUG_PORT}")
    try:
        return webdriver.Chrome(options=options)
    except SessionNotCreatedException as exc:
        raise KaspiAttachWorkflowError(
            "Не удалось подключиться к текущему Chrome-профилю для Kaspi seller."
        ) from exc


def _launch_debug_chrome(debug_port: int) -> None:
    os.makedirs(_debug_chrome_user_data_dir(), exist_ok=True)
    subprocess.Popen(
        [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            f"--remote-debugging-port={debug_port}",
            f"--user-data-dir={_debug_chrome_user_data_dir()}",
            SELLER_PRODUCTS_URL,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _debug_port_ready(debug_port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{debug_port}/json/version", timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def _wait_for_debug_port(debug_port: int, timeout_seconds: float) -> bool:
    deadline = time.perf_counter() + timeout_seconds
    while time.perf_counter() < deadline:
        if _debug_port_ready(debug_port):
            return True
        time.sleep(1)
    return False


def _collect_public_product_links(
    driver: webdriver.Chrome,
    rules: KaspiFilterRules,
    max_pages: int,
    processed_master_skus: set[str],
) -> tuple[list[str], int]:
    url = _build_public_search_url(rules)
    driver.get(url)
    _wait_for_search_results(driver)
    product_links: list[str] = []
    seen_links: set[str] = set()
    skipped_processed_count = 0

    page_number = 1
    while True:
        page_links, page_skipped_processed = _filter_search_product_links(
            _extract_search_links(driver),
            seen_links,
            processed_master_skus,
        )
        product_links.extend(page_links)
        skipped_processed_count += page_skipped_processed
        if _limit_reached(page_number, max_pages):
            break
        if not _go_to_next_search_page(driver):
            break
        page_number += 1
    return product_links, skipped_processed_count


def _iterate_public_product_pages(
    driver: webdriver.Chrome,
    rules: KaspiFilterRules,
    *,
    start_page: int,
    max_pages: int,
    processed_master_skus: set[str],
):
    seen_links: set[str] = set()
    page_number = 0
    visited_pages = 0

    for price_facet in _iter_public_price_facets(rules):
        driver.get(_build_public_search_url(rules, price_facet=price_facet))
        _wait_for_search_results(driver)
        while True:
            raw_links = _extract_search_links(driver)
            if not raw_links:
                break
            page_links, page_skipped_processed, page_skipped_items = _filter_search_product_links(
                raw_links,
                seen_links,
                processed_master_skus,
            )
            current_page_number = page_number
            page_number += 1

            if current_page_number >= start_page:
                if _limit_reached(visited_pages, max_pages):
                    return
                yield current_page_number, page_links, page_skipped_processed, page_skipped_items
                visited_pages += 1
                if _limit_reached(visited_pages, max_pages):
                    return

            if not _go_to_next_search_page(driver):
                break


def _collect_seller_product_links(
    driver: webdriver.Chrome,
    rules: KaspiFilterRules,
    max_pages: int,
    processed_master_skus: set[str],
    skip_report: dict[str, list[dict[str, Any]]],
) -> tuple[list[str], int]:
    driver.get(SELLER_ADD_PRODUCT_URL)
    try:
        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    except TimeoutException as exc:
        raise KaspiAttachWorkflowError("Не удалось открыть страницу добавления товара Kaspi.") from exc

    product_links: list[str] = []
    seen_links: set[str] = set()
    skipped_processed_count = 0
    page_number = 0
    consecutive_page_errors = 0

    while True:
        try:
            payload = _fetch_seller_search_page(driver, rules.search_query, page_number)
        except KaspiAttachWorkflowError as exc:
            if page_number <= 0:
                raise
            consecutive_page_errors += 1
            skip_report["searchPageErrors"].append(
                {
                    "query": rules.search_query,
                    "page": page_number,
                    "error": str(exc),
                }
            )
            _append_result_log(
                {
                    "workflow": "kaspi_attach",
                    "status": "search_page_error",
                    "query": rules.search_query,
                    "page": page_number,
                    "error": str(exc),
                }
            )
            if consecutive_page_errors >= SELLER_SEARCH_MAX_CONSECUTIVE_PAGE_ERRORS:
                raise KaspiAttachPageErrorsPendingError(page_number)
            page_number += 1
            continue
        if payload is None:
            break
        consecutive_page_errors = 0
        raw_links = _extract_seller_search_links(payload)
        if not raw_links:
            break

        page_links, page_skipped_processed, page_skipped_items = _filter_search_product_links(
            raw_links,
            seen_links,
            processed_master_skus,
        )
        product_links.extend(page_links)
        skipped_processed_count += page_skipped_processed
        skip_report["processed"].extend(page_skipped_items)

        if _limit_reached(page_number + 1, max_pages):
            break
        page_number += 1

    return product_links, skipped_processed_count


def _iterate_seller_product_pages(
    driver: webdriver.Chrome,
    rules: KaspiFilterRules,
    *,
    start_page: int,
    max_pages: int,
    processed_master_skus: set[str],
    skip_report: dict[str, list[dict[str, Any]]],
):
    driver.get(SELLER_ADD_PRODUCT_URL)
    try:
        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    except TimeoutException as exc:
        raise KaspiAttachWorkflowError("Не удалось открыть страницу добавления товара Kaspi.") from exc

    seen_links: set[str] = set()
    page_number = max(0, int(start_page))
    visited_pages = 0
    consecutive_page_errors = 0
    first_page_error_number: int | None = None

    while True:
        if _limit_reached(visited_pages, max_pages):
            break
        try:
            payload = _fetch_seller_search_page(driver, rules.search_query, page_number)
        except KaspiAttachWorkflowError as exc:
            consecutive_page_errors += 1
            if first_page_error_number is None:
                first_page_error_number = page_number
            skip_report["searchPageErrors"].append(
                {
                    "query": rules.search_query,
                    "page": page_number,
                    "error": str(exc),
                }
            )
            _append_result_log(
                {
                    "workflow": "kaspi_attach",
                    "status": "search_page_error",
                    "query": rules.search_query,
                    "page": page_number,
                    "error": str(exc),
                }
            )
            if consecutive_page_errors >= SELLER_SEARCH_MAX_CONSECUTIVE_PAGE_ERRORS:
                raise KaspiAttachPageErrorsPendingError(first_page_error_number)
            page_number += 1
            continue

        if payload is None:
            break

        consecutive_page_errors = 0
        first_page_error_number = None
        raw_links = _extract_seller_search_links(payload)
        if not raw_links:
            break

        page_links, page_skipped_processed, page_skipped_items = _filter_search_product_links(
            raw_links,
            seen_links,
            processed_master_skus,
        )
        yield page_number, page_links, page_skipped_processed, page_skipped_items
        visited_pages += 1
        page_number += 1


def _build_seller_search_url(search_query: str, page_number: int) -> str:
    page_suffix = "" if page_number <= 0 else f"&page={page_number}"
    return SELLER_SEARCH_URL_TEMPLATE.format(
        query=quote(search_query, safe=""),
        page_suffix=page_suffix,
    )


def _fetch_seller_search_page(
    driver: webdriver.Chrome,
    search_query: str,
    page_number: int,
) -> dict[str, Any] | None:
    search_url = _build_seller_search_url(search_query, page_number)
    script = """
const url = arguments[0];
const done = arguments[1];
fetch(url, {credentials: 'include'})
  .then(async (response) => done({status: response.status, text: await response.text()}))
  .catch((error) => done({status: 0, error: String(error)}));
"""
    payload: dict[str, Any] | None = None
    for attempt in range(1, SELLER_SEARCH_REQUEST_ATTEMPTS + 1):
        payload = driver.execute_async_script(script, search_url)
        if isinstance(payload, dict):
            status = int(payload.get("status") or 0)
            if _seller_search_failed_fetch_requires_authorization(driver, payload):
                _wait_for_seller_authorization(
                    driver,
                    "Kaspi seller требует повторную авторизацию. Войдите в Chrome, процесс на паузе.",
                )
                continue
            if _seller_search_requires_authorization(payload):
                _wait_for_seller_authorization(
                    driver,
                    "Kaspi seller требует повторную авторизацию. Войдите в Chrome, процесс на паузе.",
                )
                continue
            if status == 200:
                break
            if status == 400 and page_number > 0:
                return None
            if (
                status in SELLER_SEARCH_TRANSIENT_STATUSES
                and attempt < SELLER_SEARCH_REQUEST_ATTEMPTS
            ):
                time.sleep(SELLER_SEARCH_RETRY_DELAY_SECONDS)
                continue
        elif attempt < SELLER_SEARCH_REQUEST_ATTEMPTS:
            time.sleep(SELLER_SEARCH_RETRY_DELAY_SECONDS)
            continue
        break

    if not isinstance(payload, dict):
        raise KaspiAttachWorkflowError("Kaspi seller search returned an unexpected response.")

    status = int(payload.get("status") or 0)
    if status == 400 and page_number > 0:
        return None
    if status != 200:
        error_text = str(payload.get("error") or payload.get("text") or "").strip()
        raise KaspiAttachWorkflowError(
            f"Kaspi seller search failed. status={status} query={search_query} page={page_number} {error_text}"
        )

    try:
        return json.loads(str(payload.get("text") or ""))
    except json.JSONDecodeError as exc:
        raise KaspiAttachWorkflowError(
            f"Kaspi seller search returned invalid JSON. query={search_query} page={page_number}"
        ) from exc


def _seller_search_requires_authorization(payload: dict[str, Any]) -> bool:
    status = int(payload.get("status") or 0)
    text = str(payload.get("text") or payload.get("error") or "")
    text_lower = text.lower()
    return (
        status in SELLER_SEARCH_AUTH_STATUSES
        or "idmc.shop.kaspi.kz/login" in text_lower
        or "/login" in text_lower and "kaspi" in text_lower
    )


def _seller_search_failed_fetch_requires_authorization(
    driver: webdriver.Chrome,
    payload: dict[str, Any],
) -> bool:
    status = int(payload.get("status") or 0)
    error_text = str(payload.get("error") or payload.get("text") or "").lower()
    if status != 0 or "failed to fetch" not in error_text:
        return False

    current_url = str(getattr(driver, "current_url", "") or "").lower()
    if "/login" in current_url and "kaspi" in current_url:
        return True

    try:
        page_text = driver.execute_script("return document.body.innerText")
    except Exception:
        page_text = ""
    merchant_uid = _resolve_merchant_uid(driver, str(page_text or ""))
    return not bool(merchant_uid)


def _extract_seller_search_links(payload: dict[str, Any]) -> list[str]:
    products = payload.get("products") or []
    if not isinstance(products, list):
        return []

    links: list[str] = []
    for product in products:
        if not isinstance(product, dict):
            continue
        shop_link = str(product.get("shopLink") or "").strip()
        if not shop_link:
            continue
        if shop_link.startswith("http://") or shop_link.startswith("https://"):
            links.append(shop_link)
            continue
        links.append(f"https://kaspi.kz/shop{shop_link}")
    return links


def _has_next_seller_search_page(payload: dict[str, Any], page_number: int) -> bool:
    products = payload.get("products") or []
    if not isinstance(products, list) or not products:
        return False

    total = int(payload.get("total") or 0)
    page_size = int(payload.get("pageSize") or len(products) or 0)
    if total <= 0 or page_size <= 0:
        return False
    return (page_number + 1) * page_size < total


def _iter_public_price_facets(rules: KaspiFilterRules) -> tuple[str | None, ...]:
    normalized = tuple(
        facet
        for facet in (str(raw or "").strip() for raw in rules.public_price_facets)
        if facet
    )
    if not normalized:
        return (None,)
    return normalized


def _build_public_search_url(rules: KaspiFilterRules, price_facet: str | None = None) -> str:
    filters = [
        KASPI_AVAILABILITY_FACET,
        KASPI_CATEGORY_FACET,
    ]
    normalized_price_facet = str(price_facet or "").strip()
    if normalized_price_facet:
        filters.append(f"{KASPI_PRICE_FACET_PREFIX}{normalized_price_facet}")
    if rules.required_proof:
        filters.append(f"{KASPI_PROOF_FACET_PREFIX}{rules.required_proof}")
    for color in rules.allowed_gold_colors:
        filters.append(f"{KASPI_COLOR_FACET_PREFIX}{color}")
    q_value = ":" + ":".join(filters)
    return PUBLIC_SEARCH_URL_TEMPLATE.format(
        query=quote(rules.search_query, safe=""),
        filters=quote(q_value, safe=""),
    )


def _filter_search_product_links(
    raw_links: list[str],
    seen_links: set[str],
    processed_master_skus: set[str],
) -> tuple[list[str], int, list[dict[str, Any]]]:
    filtered_links: list[str] = []
    skipped_processed_count = 0
    skipped_processed_items: list[dict[str, Any]] = []
    for href in raw_links:
        normalized = _normalize_product_url(href)
        if not normalized or normalized in seen_links:
            continue
        seen_links.add(normalized)
        master_sku = extract_product_code_from_url(normalized)
        if master_sku and master_sku in processed_master_skus:
            skipped_processed_count += 1
            skipped_processed_items.append(
                {
                    "masterSku": master_sku,
                    "sourceUrl": normalized,
                }
            )
            continue
        filtered_links.append(normalized)
    return filtered_links, skipped_processed_count, skipped_processed_items


def _wait_for_search_results(driver: webdriver.Chrome) -> None:
    try:
        WebDriverWait(driver, 35).until(_search_results_ready)
    except TimeoutException as exc:
        if _search_results_ready(driver):
            return
        raise KaspiAttachWorkflowError(
            f"Kaspi search page did not become ready. url={driver.current_url} title={driver.title}"
        ) from exc


def _search_results_ready(driver: webdriver.Chrome) -> bool:
    body_text = ""
    try:
        body_text = driver.find_element(By.TAG_NAME, "body").text.lower()
    except Exception:
        body_text = ""

    if SEARCH_READY_TEXT in body_text or SEARCH_EMPTY_TEXT in body_text:
        return True

    try:
        product_link_count = int(
            driver.execute_script(
                "return document.querySelectorAll(\"a[href*='/shop/p/']\").length || 0"
            )
            or 0
        )
    except Exception:
        product_link_count = 0
    if product_link_count > 0:
        return True
    return False


def _extract_search_links(driver: webdriver.Chrome) -> list[str]:
    script = (
        "return Array.from(document.querySelectorAll(\"a[href*='/shop/p/']\"))"
        ".map(a => a.href)"
    )
    return [str(item) for item in driver.execute_script(script) or []]


def _go_to_next_search_page(driver: webdriver.Chrome) -> bool:
    try:
        next_button = driver.find_element(
            By.XPATH,
            "//li[contains(@class,'pagination__el') and contains(normalize-space(.), 'Следующая')]",
        )
    except Exception:
        return False
    if "_disabled" in (next_button.get_attribute("class") or ""):
        return False
    previous_first = _first_search_product_href(driver)
    driver.execute_script("arguments[0].click();", next_button)
    WebDriverWait(driver, 20).until(
        lambda current: _first_search_product_href(current) != previous_first
    )
    time.sleep(1)
    return True


def _first_search_product_href(driver: webdriver.Chrome) -> str:
    links = _extract_search_links(driver)
    return links[0] if links else ""


def _inspect_public_product(
    driver: webdriver.Chrome,
    product_url: str,
    rules: KaspiFilterRules,
) -> KaspiCandidateEvaluation:
    driver.execute_script("window.open(arguments[0], '_blank');", product_url)
    driver.switch_to.window(driver.window_handles[-1])
    try:
        WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        time.sleep(2)
        _open_public_characteristics_tab(driver)
        page_text = driver.execute_script("return document.body.innerText")
        page_source = driver.page_source
        return build_candidate_evaluation(page_text, page_source, product_url, rules)
    finally:
        driver.close()
        driver.switch_to.window(driver.window_handles[0])


def _open_public_characteristics_tab(driver: webdriver.Chrome) -> None:
    try:
        tabs = driver.find_elements(
            By.XPATH,
            "//*[self::li or self::button or self::a][normalize-space(text())='Характеристики']",
        )
    except Exception:
        tabs = []
    if not tabs:
        return

    for tab in tabs:
        try:
            driver.execute_script("arguments[0].click();", tab)
            WebDriverWait(driver, 5).until(
                lambda current: any(
                    token in current.find_element(By.TAG_NAME, "body").text
                    for token in ("Проба", "Цвет металла", "Вес изделия")
                )
            )
            return
        except Exception:
            continue


def _build_seller_api(
    driver: webdriver.Chrome,
    *,
    allow_manual_auth_wait: bool = True,
) -> KaspiSellerApi:
    while True:
        driver.get(SELLER_PRODUCTS_URL)
        try:
            WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        except TimeoutException as exc:
            raise KaspiAttachWorkflowError("Не удалось открыть кабинет продавца Kaspi.") from exc

        page_text = driver.execute_script("return document.body.innerText")
        merchant_uid = _resolve_merchant_uid(driver, page_text)
        if not merchant_uid:
            _wait_for_seller_authorization(
                driver,
                "Kaspi seller требует повторную авторизацию. Войдите в Chrome, процесс на паузе.",
                allow_manual_wait=allow_manual_auth_wait,
            )
            page_text = driver.execute_script("return document.body.innerText")
            merchant_uid = _resolve_merchant_uid(driver, page_text)
        if not merchant_uid:
            raise KaspiAttachWorkflowError(
                "Не удалось определить ID продавца Kaspi. Проверьте, что в текущем Chrome открыт и авторизован кабинет продавца."
            )

        driver.execute_cdp_cmd("Network.enable", {})
        cookie_payload = driver.execute_cdp_cmd("Network.getAllCookies", {})
        all_cookies = tuple(cookie_payload.get("cookies") or [])
        user_agent = driver.execute_script("return navigator.userAgent")
        bootstrap_context = KaspiSellerContext(
            merchant_uid=merchant_uid,
            city_id=DEFAULT_CITY_ID,
            store_id="",
            user_agent=user_agent,
            cookies=all_cookies,
        )
        bootstrap_api = KaspiSellerApi(bootstrap_context)
        try:
            city_id, store_id = bootstrap_api.resolve_default_store()
        except KaspiSellerApiAuthRequiredError:
            _wait_for_seller_authorization(
                driver,
                "Kaspi seller требует повторную авторизацию. Войдите в Chrome, процесс на паузе.",
                allow_manual_wait=allow_manual_auth_wait,
            )
            continue
        final_context = KaspiSellerContext(
            merchant_uid=merchant_uid,
            city_id=city_id,
            store_id=store_id,
            user_agent=user_agent,
            cookies=all_cookies,
        )
        return KaspiSellerApi(final_context)


def _wait_for_seller_authorization(
    driver: webdriver.Chrome,
    message: str,
    *,
    allow_manual_wait: bool = True,
) -> None:
    print(message, flush=True)
    try:
        if try_restore_kaspi_authorization_via_telegram(driver, message):
            print("Kaspi seller авторизация восстановлена, скрипт продолжает работу.", flush=True)
            return
    except KaspiTelegramAuthError as exc:
        print(f"Telegram авторизация Kaspi не выполнена: {exc}", flush=True)
    if not allow_manual_wait:
        raise KaspiAttachWorkflowError(
            "Авторизация Kaspi не выполнена. Отправка цен остановлена."
        )
    try:
        driver.get(SELLER_PRODUCTS_URL)
    except Exception:
        pass

    while True:
        try:
            WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            page_text = driver.execute_script("return document.body.innerText")
            merchant_uid = _resolve_merchant_uid(driver, page_text)
            current_url = (driver.current_url or "").lower()
            if merchant_uid and "/login" not in current_url:
                restored_message = "Kaspi seller авторизация восстановлена, скрипт продолжает работу."
                print(restored_message, flush=True)
                return
        except Exception:
            pass
        time.sleep(AUTH_POLL_INTERVAL_SECONDS)


def _send_telegram_notification(message: str) -> None:
    normalized = str(message or "").strip()
    if not normalized:
        return
    try:
        bot = build_telegram_auth_bot()
        if bot is None:
            return
        bot.broadcast_message(normalized)
    except TelegramBotError as exc:
        print(f"Telegram уведомление не отправлено: {exc}", flush=True)


def _resolve_merchant_uid(driver: webdriver.Chrome, page_text: str) -> str | None:
    merchant_uid = extract_merchant_uid(page_text)
    if merchant_uid:
        return merchant_uid

    try:
        storage_merchant_uid = str(
            driver.execute_script(
                "return window.localStorage.getItem('merchantUid') || "
                "window.localStorage.getItem('lastSuccessUid') || '';"
            )
            or ""
        ).strip()
    except Exception:
        storage_merchant_uid = ""
    if storage_merchant_uid.isdigit():
        return storage_merchant_uid

    try:
        page_source = driver.page_source
    except Exception:
        page_source = ""
    return extract_merchant_uid(page_source)


def _resolve_resume_page(attach_state: dict[str, Any] | None) -> int:
    if not isinstance(attach_state, dict):
        return 0
    status = str(attach_state.get("status") or "").strip().lower()
    if status == "completed":
        return 0
    return max(0, int(attach_state.get("nextPage") or 0))


def _build_start_notification_message(
    search_query: str,
    resume_page: int,
    attach_state: dict[str, Any] | None,
) -> str:
    if resume_page > 0:
        reason = str((attach_state or {}).get("stopReason") or "").strip()
        reason_suffix = f" Причина прошлого стопа: {reason}." if reason else ""
        return (
            f"Kaspi attach запущен. Продолжаю с page {resume_page} по запросу "
            f"«{search_query}».{reason_suffix}"
        )
    return f"Kaspi attach запущен. Начинаю с первой страницы по запросу «{search_query}»."


def _build_hourly_status_message(
    *,
    search_query: str,
    resume_page: int,
    scanned_count: int,
    eligible_count: int,
    attached_count: int,
    skipped_restricted_count: int,
    skipped_processed_count: int,
    average_seconds_per_scanned_card: float | None,
) -> str:
    average_label = "—"
    if average_seconds_per_scanned_card is not None:
        average_label = f"{average_seconds_per_scanned_card:.2f} сек"
    return (
        "Kaspi attach статус:\n"
        f"Запрос: {search_query}\n"
        f"Текущая страница старта: {resume_page}\n"
        f"Проверено карточек: {scanned_count}\n"
        f"Среднее время на карточку: {average_label}\n"
        f"Подходящих: {eligible_count}\n"
        f"Добавлено: {attached_count}\n"
        f"Закрытых пропущено: {skipped_restricted_count}\n"
        f"Уже обработанных пропущено: {skipped_processed_count}"
    )


def _build_completion_notification_message(summary: dict[str, Any]) -> str:
    average_seconds_per_scanned_card = _average_duration(
        float(summary.get("totalDurationSeconds") or 0.0),
        int(summary.get("scannedCount") or 0),
    )
    average_label = "—"
    if average_seconds_per_scanned_card is not None:
        average_label = f"{average_seconds_per_scanned_card:.2f} сек"
    return (
        "Kaspi attach завершен.\n"
        f"Запрос: {summary.get('searchQuery')}\n"
        f"Проверено карточек: {summary.get('scannedCount', 0)}\n"
        f"Среднее время на карточку: {average_label}\n"
        f"Подходящих: {summary.get('eligibleCount', 0)}\n"
        f"Добавлено: {summary.get('attachedCount', 0)}\n"
        f"Закрытых пропущено: {summary.get('skippedRestrictedCount', 0)}\n"
        f"Уже обработанных пропущено: {summary.get('skippedProcessedCount', 0)}"
    )


def _maybe_send_hourly_status_notification(
    *,
    search_query: str,
    resume_page: int,
    scanned_count: int,
    eligible_count: int,
    attached_count: int,
    skipped_restricted_count: int,
    skipped_processed_count: int,
    elapsed_seconds: float,
    force: bool,
    last_sent_monotonic: float | None,
) -> float | None:
    now = time.perf_counter()
    if not force and last_sent_monotonic is not None:
        if now - last_sent_monotonic < STATUS_NOTIFICATION_INTERVAL_SECONDS:
            return last_sent_monotonic
    average_seconds_per_scanned_card = _average_duration(elapsed_seconds, scanned_count)
    _send_telegram_notification(
        _build_hourly_status_message(
            search_query=search_query,
            resume_page=resume_page,
            scanned_count=scanned_count,
            eligible_count=eligible_count,
            attached_count=attached_count,
            skipped_restricted_count=skipped_restricted_count,
            skipped_processed_count=skipped_processed_count,
            average_seconds_per_scanned_card=average_seconds_per_scanned_card,
        )
    )
    return now


def _attach_candidate(
    seller_api: KaspiSellerApi,
    evaluation: KaspiCandidateEvaluation,
    rules: KaspiFilterRules,
) -> dict[str, Any]:
    attach_started = time.perf_counter()
    if not evaluation.master_sku or evaluation.price is None:
        return {
            "status": "error",
            "masterSku": evaluation.master_sku,
            "title": evaluation.title,
            "error": "Не хватает masterSku или цены для привязки.",
            "attachSeconds": _round_duration(time.perf_counter() - attach_started),
        }

    try:
        validation = seller_api.validate_link_candidate(evaluation.master_sku)
        restriction_type = extract_brand_restriction(validation)
        if restriction_type:
            restricted_brand = extract_personal_brand_name(validation)
            result = {
                "status": "skipped_restricted",
                "masterSku": evaluation.master_sku,
                "title": evaluation.title,
                "brand": restricted_brand or evaluation.brand,
                "reason": restriction_type,
                "attachSeconds": _round_duration(time.perf_counter() - attach_started),
            }
            _append_result_log({"workflow": "kaspi_attach", **result})
            return result
        if validation.get("valid") is not True:
            result = {
                "status": "error",
                "masterSku": evaluation.master_sku,
                "title": evaluation.title,
                "error": "Kaspi не разрешил привязку карточки.",
                "validation": validation,
                "attachSeconds": _round_duration(time.perf_counter() - attach_started),
            }
            _append_result_log({"workflow": "kaspi_attach", **result})
            return result

        new_code = seller_api.create_new_code()
        merchant_product_code = f"{evaluation.master_sku}_{new_code}"
        seller_api.link_to_master(evaluation.master_sku, merchant_product_code)
        seller_api.upload_price_and_stock(
            sku=merchant_product_code,
            model=evaluation.title,
            price=evaluation.price,
            stock_count=rules.stock_count,
        )
        protocol_status = _poll_protocol_status(seller_api, merchant_product_code)
        result = {
            "status": "attached",
            "masterSku": evaluation.master_sku,
            "merchantSku": merchant_product_code,
            "title": evaluation.title,
            "price": evaluation.price,
            "weightGrams": evaluation.weight_grams,
            "protocol": protocol_status,
            "attachSeconds": _round_duration(time.perf_counter() - attach_started),
        }
        _append_result_log({"workflow": "kaspi_attach", **result})
        return result
    except KaspiSellerApiAuthRequiredError:
        raise
    except KaspiSellerApiError as exc:
        result = {
            "status": "error",
            "masterSku": evaluation.master_sku,
            "title": evaluation.title,
            "error": str(exc),
            "attachSeconds": _round_duration(time.perf_counter() - attach_started),
        }
        _append_result_log({"workflow": "kaspi_attach", **result})
        return result


def _poll_protocol_status(
    seller_api: KaspiSellerApi,
    merchant_sku: str,
    attempts: int = 5,
    delay_seconds: float = 2.0,
) -> dict[str, Any]:
    latest: dict[str, Any] = {}
    for _ in range(attempts):
        statuses = seller_api.fetch_protocol_status([merchant_sku])
        latest = statuses[0] if statuses else {}
        if not isinstance(latest, dict):
            latest = {}
        if latest.get("operationType") != "IN_PROGRESS":
            return latest
        time.sleep(delay_seconds)
    return latest


def _normalize_product_url(url: str) -> str:
    normalized = (url or "").split("&tab=", 1)[0]
    return normalized.strip()


def _is_seller_api_timeout_error(error_text: str) -> bool:
    normalized = (error_text or "").lower()
    return "did not respond" in normalized and "validate/v2" in normalized


def _round_duration(value: float) -> float:
    return round(max(0.0, float(value)), 2)


def _average_duration(total_duration_seconds: float, count: int) -> float | None:
    if count <= 0:
        return None
    return _round_duration(total_duration_seconds / count)


def _limit_reached(count: int, limit: int) -> bool:
    return limit > 0 and count >= limit


def _build_run_summary(
    *,
    search_query: str,
    max_pages: int,
    max_products: int,
    dry_run: bool,
    scanned_count: int,
    eligible_count: int,
    attached_count: int,
    skipped_restricted_count: int,
    skipped_processed_count: int,
    started_at: datetime,
    finished_at: datetime,
    total_duration_seconds: float,
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "workflow": "kaspi_attach",
        "searchQuery": search_query,
        "maxPages": max_pages,
        "maxProducts": max_products,
        "dryRun": dry_run,
        "startedAt": started_at.isoformat(),
        "finishedAt": finished_at.isoformat(),
        "totalDurationSeconds": total_duration_seconds,
        "scannedCount": scanned_count,
        "eligibleCount": eligible_count,
        "attachedCount": attached_count,
        "loadedCount": attached_count,
        "skippedRestrictedCount": skipped_restricted_count,
        "skippedProcessedCount": skipped_processed_count,
        "averageSecondsPerScannedCard": _average_duration(total_duration_seconds, scanned_count),
        "averageSecondsPerEligibleCard": _average_duration(total_duration_seconds, eligible_count),
        "averageSecondsPerAttachedCard": _average_duration(total_duration_seconds, attached_count),
        "results": results,
    }


def _build_progress_line(
    scanned_count: int,
    max_products: int,
    status: str,
    elapsed_seconds: float,
    attached_count: int,
    skipped_restricted_count: int,
) -> str:
    limit_label = "all" if max_products <= 0 else str(max_products)
    return (
        f"[{scanned_count}/{limit_label}] "
        f"status={status} "
        f"elapsed={_round_duration(elapsed_seconds):.2f}s "
        f"loaded={attached_count} "
        f"restricted={skipped_restricted_count}"
    )


def _emit_progress(
    scanned_count: int,
    max_products: int,
    status: str,
    elapsed_seconds: float,
    attached_count: int,
    skipped_restricted_count: int,
) -> None:
    print(
        _build_progress_line(
            scanned_count=scanned_count,
            max_products=max_products,
            status=status,
            elapsed_seconds=elapsed_seconds,
            attached_count=attached_count,
            skipped_restricted_count=skipped_restricted_count,
        ),
        flush=True,
    )


def _append_result_log(payload: dict[str, Any]) -> None:
    append_kaspi_attach_log(payload)
