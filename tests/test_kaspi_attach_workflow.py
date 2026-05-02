from __future__ import annotations

from datetime import datetime, timezone
import unittest
from unittest.mock import Mock
from unittest.mock import patch

from backend.kaspi_attach_workflow import (
    KaspiAttachPageErrorsPendingError,
    KaspiAttachWorkflowError,
    _attach_candidate,
    _average_duration,
    _build_completion_notification_message,
    _build_seller_api,
    _build_public_search_url,
    _build_progress_line,
    _build_run_summary,
    _build_hourly_status_message,
    _build_start_notification_message,
    _debug_chrome_user_data_dir,
    _collect_seller_product_links,
    _iterate_seller_product_pages,
    _fetch_seller_search_page,
    _build_seller_search_url,
    _extract_seller_search_links,
    _filter_search_product_links,
    _has_next_seller_search_page,
    _iterate_public_product_pages,
    _is_seller_api_timeout_error,
    _seller_search_failed_fetch_requires_authorization,
    _seller_search_requires_authorization,
    _limit_reached,
    _open_public_characteristics_tab,
    _resolve_merchant_uid,
    _round_duration,
    _search_results_ready,
    _resolve_resume_page,
    _wait_for_seller_authorization,
    _wait_for_debug_port,
    run_kaspi_attach_workflow,
)
from backend.kaspi_attach_rules import KaspiCandidateEvaluation, KaspiFilterRules
from backend.kaspi_seller_api import KaspiSellerApiAuthRequiredError


class KaspiAttachWorkflowTimingTests(unittest.TestCase):
    def test_round_duration(self) -> None:
        self.assertEqual(_round_duration(1.236), 1.24)
        self.assertEqual(_round_duration(-5), 0.0)

    def test_average_duration(self) -> None:
        self.assertEqual(_average_duration(10.0, 4), 2.5)
        self.assertIsNone(_average_duration(10.0, 0))

    def test_build_run_summary_contains_timing_counters(self) -> None:
        started_at = datetime(2026, 4, 12, 21, 0, tzinfo=timezone.utc)
        finished_at = datetime(2026, 4, 12, 21, 1, tzinfo=timezone.utc)
        summary = _build_run_summary(
            search_query="цепь золото 585",
            max_pages=1,
            max_products=8,
            dry_run=False,
            scanned_count=8,
            eligible_count=3,
            attached_count=2,
            skipped_restricted_count=1,
            skipped_processed_count=4,
            started_at=started_at,
            finished_at=finished_at,
            total_duration_seconds=60.0,
            results=[{"status": "attached"}],
        )
        self.assertEqual(summary["loadedCount"], 2)
        self.assertEqual(summary["skippedProcessedCount"], 4)
        self.assertEqual(summary["totalDurationSeconds"], 60.0)
        self.assertEqual(summary["averageSecondsPerScannedCard"], 7.5)
        self.assertEqual(summary["averageSecondsPerAttachedCard"], 30.0)

    def test_is_seller_api_timeout_error_detects_validate_timeout(self) -> None:
        self.assertTrue(
            _is_seller_api_timeout_error(
                "Kaspi seller API did not respond for POST https://mc.shop.kaspi.kz/offer-validation-api/merchant/offer/validate/v2 after 3 attempts."
            )
        )
        self.assertFalse(_is_seller_api_timeout_error("Kaspi не разрешил привязку карточки."))

    def test_build_progress_line_contains_loaded_counter(self) -> None:
        line = _build_progress_line(
            scanned_count=3,
            max_products=8,
            status="attached",
            elapsed_seconds=4.567,
            attached_count=2,
            skipped_restricted_count=1,
        )
        self.assertIn("[3/8]", line)
        self.assertIn("status=attached", line)
        self.assertIn("elapsed=4.57s", line)
        self.assertIn("loaded=2", line)
        self.assertIn("restricted=1", line)

    def test_build_progress_line_uses_all_for_unlimited_mode(self) -> None:
        line = _build_progress_line(
            scanned_count=3,
            max_products=0,
            status="attached",
            elapsed_seconds=4.567,
            attached_count=2,
            skipped_restricted_count=1,
        )
        self.assertIn("[3/all]", line)

    def test_limit_reached_treats_zero_as_unlimited(self) -> None:
        self.assertFalse(_limit_reached(5, 0))
        self.assertTrue(_limit_reached(5, 5))

    def test_filter_search_product_links_skips_processed_before_opening_card(self) -> None:
        links, skipped, items = _filter_search_product_links(
            raw_links=[
                "https://kaspi.kz/shop/p/test-a-116404266/?c=750000000",
                "https://kaspi.kz/shop/p/test-b-162664100/?c=750000000",
                "https://kaspi.kz/shop/p/test-b-162664100/?c=750000000",
            ],
            seen_links=set(),
            processed_master_skus={"116404266"},
        )
        self.assertEqual(
            links,
            ["https://kaspi.kz/shop/p/test-b-162664100/?c=750000000"],
        )
        self.assertEqual(skipped, 1)
        self.assertEqual(
            items,
            [
                {
                    "masterSku": "116404266",
                    "sourceUrl": "https://kaspi.kz/shop/p/test-a-116404266/?c=750000000",
                }
            ],
        )

    def test_build_public_search_url_contains_kaspi_facets(self) -> None:
        url = _build_public_search_url(KaspiFilterRules(search_query="цепь"))
        self.assertIn("text=%D1%86%D0%B5%D0%BF%D1%8C", url)
        self.assertIn("category%3ANecklaces", url)
        self.assertIn("Jewelry%2AMetal%20stamp%3A585", url)
        self.assertIn(
            "%D0%B6%D0%B5%D0%BB%D1%82%D0%BE%D0%B5%20%D0%B7%D0%BE%D0%BB%D0%BE%D1%82%D0%BE",
            url,
        )
        self.assertIn(
            "%D0%BA%D1%80%D0%B0%D1%81%D0%BD%D0%BE%D0%B5%20%D0%B7%D0%BE%D0%BB%D0%BE%D1%82%D0%BE",
            url,
        )

    def test_build_public_search_url_accepts_price_facet_label(self) -> None:
        url = _build_public_search_url(
            KaspiFilterRules(search_query="цепь"),
            price_facet="200 000 - 499 999 т",
        )
        self.assertIn("price%3A200%20000%20-%20499%20999%20%D1%82", url)

    def test_build_seller_search_url_uses_page_suffix_only_after_first_page(self) -> None:
        self.assertEqual(
            _build_seller_search_url("цепь золотая", 0),
            "https://kaspi.kz/yml/product-view/mc/products?text=%D1%86%D0%B5%D0%BF%D1%8C%20%D0%B7%D0%BE%D0%BB%D0%BE%D1%82%D0%B0%D1%8F",
        )
        self.assertEqual(
            _build_seller_search_url("цепь золотая", 2),
            "https://kaspi.kz/yml/product-view/mc/products?text=%D1%86%D0%B5%D0%BF%D1%8C%20%D0%B7%D0%BE%D0%BB%D0%BE%D1%82%D0%B0%D1%8F&page=2",
        )

    def test_extract_seller_search_links_builds_public_urls(self) -> None:
        links = _extract_seller_search_links(
            {
                "products": [
                    {"shopLink": "/p/test-a-116404266/?c=750000000"},
                    {"shopLink": "https://kaspi.kz/shop/p/test-b-162664100/?c=750000000"},
                    {},
                ]
            }
        )
        self.assertEqual(
            links,
            [
                "https://kaspi.kz/shop/p/test-a-116404266/?c=750000000",
                "https://kaspi.kz/shop/p/test-b-162664100/?c=750000000",
            ],
        )

    def test_has_next_seller_search_page_uses_total_and_page_size(self) -> None:
        self.assertTrue(
            _has_next_seller_search_page({"products": [1], "pageSize": 12, "total": 25}, 0)
        )
        self.assertFalse(
            _has_next_seller_search_page({"products": [1], "pageSize": 12, "total": 24}, 1)
        )

    def test_fetch_seller_search_page_treats_400_after_first_page_as_end_of_range(self) -> None:
        driver = Mock()
        driver.execute_async_script.return_value = {
            "status": 400,
            "text": '{"timestamp":"2026-04-13T18:21:08.620+00:00","status":400,"error":"Bad Request","path":"/mc/products"}',
        }

        payload = _fetch_seller_search_page(driver, "цепь золотая", 301)

        self.assertIsNone(payload)

    @patch("backend.kaspi_attach_workflow.time.sleep")
    def test_fetch_seller_search_page_retries_temporary_503_then_succeeds(self, mocked_sleep: Mock) -> None:
        driver = Mock()
        driver.execute_async_script.side_effect = [
            {"status": 503, "text": "temporary"},
            {"status": 200, "text": '{"products":[],"pageSize":12,"total":0}'},
        ]

        payload = _fetch_seller_search_page(driver, "цепь золотая", 1)

        self.assertEqual(payload, {"products": [], "pageSize": 12, "total": 0})
        mocked_sleep.assert_called_once()

    @patch("backend.kaspi_attach_workflow._append_result_log")
    @patch("backend.kaspi_attach_workflow.WebDriverWait")
    @patch("backend.kaspi_attach_workflow._fetch_seller_search_page")
    def test_iterate_seller_product_pages_raises_after_consecutive_page_errors(
        self,
        mocked_fetch: Mock,
        mocked_wait: Mock,
        mocked_append_log: Mock,
    ) -> None:
        driver = Mock()
        mocked_wait.return_value.until.return_value = True
        mocked_fetch.side_effect = [
            KaspiAttachWorkflowError("temporary-1"),
            KaspiAttachWorkflowError("temporary-2"),
            KaspiAttachWorkflowError("temporary-3"),
        ]

        with self.assertRaises(KaspiAttachPageErrorsPendingError) as error:
            list(
                _iterate_seller_product_pages(
                    driver,
                    KaspiFilterRules(),
                    start_page=2,
                    max_pages=0,
                    processed_master_skus=set(),
                    skip_report={
                        "filteredOut": [],
                        "restricted": [],
                        "processed": [],
                        "duplicate": [],
                        "searchPageErrors": [],
                    },
                )
            )

        self.assertEqual(error.exception.page_number, 2)
        self.assertEqual(mocked_append_log.call_count, 3)

    def test_seller_search_requires_authorization_for_403_login_response(self) -> None:
        self.assertTrue(
            _seller_search_requires_authorization(
                {"status": 403, "text": "https://idmc.shop.kaspi.kz/login"}
            )
        )
        self.assertFalse(
            _seller_search_requires_authorization(
                {"status": 200, "text": '{"products":[],"pageSize":12,"total":0}'}
            )
        )

    def test_seller_search_failed_fetch_requires_authorization_when_login_page_open(self) -> None:
        driver = Mock()
        driver.current_url = "https://idmc.shop.kaspi.kz/login"
        self.assertTrue(
            _seller_search_failed_fetch_requires_authorization(
                driver,
                {"status": 0, "error": "TypeError: Failed to fetch"},
            )
        )

    @patch("backend.kaspi_attach_workflow._wait_for_seller_authorization")
    def test_fetch_seller_search_page_failed_fetch_triggers_auth_pause_and_retries(
        self,
        mocked_wait_for_authorization: Mock,
    ) -> None:
        driver = Mock()
        driver.current_url = "https://idmc.shop.kaspi.kz/login"
        driver.execute_async_script.side_effect = [
            {"status": 0, "error": "TypeError: Failed to fetch"},
            {"status": 200, "text": '{"products":[],"pageSize":12,"total":0}'},
        ]

        payload = _fetch_seller_search_page(driver, "цепь золотая", 2)

        self.assertEqual(payload, {"products": [], "pageSize": 12, "total": 0})
        mocked_wait_for_authorization.assert_called_once()

    @patch("backend.kaspi_attach_workflow._append_result_log")
    @patch("backend.kaspi_attach_workflow._has_next_seller_search_page")
    @patch("backend.kaspi_attach_workflow._filter_search_product_links")
    @patch("backend.kaspi_attach_workflow._extract_seller_search_links")
    @patch("backend.kaspi_attach_workflow._fetch_seller_search_page")
    @patch("backend.kaspi_attach_workflow.WebDriverWait")
    def test_collect_seller_product_links_skips_transient_page_error_and_continues(
        self,
        mocked_wait: Mock,
        mocked_fetch: Mock,
        mocked_extract_links: Mock,
        mocked_filter_links: Mock,
        mocked_has_next: Mock,
        mocked_append_log: Mock,
    ) -> None:
        driver = Mock()
        mocked_wait.return_value.until.return_value = True
        mocked_fetch.side_effect = [
            {"products": [{"shopLink": "/p/a-1/?c=750000000"}], "pageSize": 12, "total": 36},
            KaspiAttachWorkflowError("temporary seller search failure"),
            {"products": [{"shopLink": "/p/b-2/?c=750000000"}], "pageSize": 12, "total": 36},
            None,
        ]
        mocked_extract_links.side_effect = [["a"], ["b"]]
        mocked_filter_links.side_effect = [(["a"], 0, []), (["b"], 0, [])]
        mocked_has_next.side_effect = [True, False]

        links, skipped = _collect_seller_product_links(
            driver,
            KaspiFilterRules(),
            max_pages=0,
            processed_master_skus=set(),
            skip_report={
                "filteredOut": [],
                "restricted": [],
                "processed": [],
                "duplicate": [],
                "searchPageErrors": [],
            },
        )

        self.assertEqual(links, ["a", "b"])
        self.assertEqual(skipped, 0)
        mocked_append_log.assert_called_once()
        self.assertEqual(
            mocked_append_log.call_args.args[0]["status"],
            "search_page_error",
        )

    @patch("backend.kaspi_attach_workflow._filter_search_product_links")
    @patch("backend.kaspi_attach_workflow._extract_seller_search_links")
    @patch("backend.kaspi_attach_workflow._fetch_seller_search_page")
    @patch("backend.kaspi_attach_workflow.WebDriverWait")
    def test_iterate_seller_product_pages_continues_until_server_end_not_total_hint(
        self,
        mocked_wait: Mock,
        mocked_fetch: Mock,
        mocked_extract_links: Mock,
        mocked_filter_links: Mock,
    ) -> None:
        driver = Mock()
        mocked_wait.return_value.until.return_value = True
        mocked_fetch.side_effect = [
            {"products": [{"shopLink": "/p/a-1/?c=750000000"}], "pageSize": 12, "total": 12},
            {"products": [{"shopLink": "/p/b-2/?c=750000000"}], "pageSize": 12, "total": 12},
            None,
        ]
        mocked_extract_links.side_effect = [["a"], ["b"]]
        mocked_filter_links.side_effect = [(["a"], 0, []), (["b"], 0, [])]

        pages = list(
            _iterate_seller_product_pages(
                driver,
                KaspiFilterRules(),
                start_page=0,
                max_pages=0,
                processed_master_skus=set(),
                skip_report={
                    "filteredOut": [],
                    "restricted": [],
                    "processed": [],
                    "duplicate": [],
                    "searchPageErrors": [],
                },
            )
        )

        self.assertEqual([page[0] for page in pages], [0, 1])
        self.assertEqual(mocked_fetch.call_args_list[0].args[2], 0)
        self.assertEqual(mocked_fetch.call_args_list[1].args[2], 1)
        self.assertEqual(mocked_fetch.call_args_list[2].args[2], 2)

    @patch("backend.kaspi_attach_workflow._go_to_next_search_page")
    @patch("backend.kaspi_attach_workflow._filter_search_product_links")
    @patch("backend.kaspi_attach_workflow._extract_search_links")
    @patch("backend.kaspi_attach_workflow._wait_for_search_results")
    @patch("backend.kaspi_attach_workflow._build_public_search_url")
    def test_iterate_public_product_pages_uses_multiple_price_facets_and_resume(
        self,
        mocked_build_public_search_url: Mock,
        mocked_wait_for_search_results: Mock,
        mocked_extract_search_links: Mock,
        mocked_filter_search_product_links: Mock,
        mocked_go_to_next_search_page: Mock,
    ) -> None:
        driver = Mock()
        mocked_build_public_search_url.side_effect = ["https://kaspi.kz/public-band-1", "https://kaspi.kz/public-band-2"]
        mocked_extract_search_links.side_effect = [["a"], ["b"], ["c"]]
        mocked_filter_search_product_links.side_effect = [
            (["a"], 0, []),
            (["b"], 1, [{"masterSku": "111"}]),
            (["c"], 0, []),
        ]
        mocked_go_to_next_search_page.side_effect = [True, False, False]

        pages = list(
            _iterate_public_product_pages(
                driver,
                KaspiFilterRules(
                    use_public_search_discovery=True,
                    public_price_facets=("200 000 - 499 999 т", "более 500 000 т"),
                ),
                start_page=1,
                max_pages=0,
                processed_master_skus=set(),
            )
        )

        self.assertEqual([page[0] for page in pages], [1, 2])
        self.assertEqual(pages[0][1], ["b"])
        self.assertEqual(pages[0][2], 1)
        self.assertEqual(pages[1][1], ["c"])
        self.assertEqual(
            [call.args[0] for call in driver.get.call_args_list],
            ["https://kaspi.kz/public-band-1", "https://kaspi.kz/public-band-2"],
        )
        self.assertEqual(mocked_wait_for_search_results.call_count, 2)

    @patch("backend.kaspi_attach_workflow._has_next_seller_search_page")
    @patch("backend.kaspi_attach_workflow._filter_search_product_links")
    @patch("backend.kaspi_attach_workflow._extract_seller_search_links")
    @patch("backend.kaspi_attach_workflow._fetch_seller_search_page")
    @patch("backend.kaspi_attach_workflow.WebDriverWait")
    def test_iterate_seller_product_pages_respects_resume_page(
        self,
        mocked_wait: Mock,
        mocked_fetch: Mock,
        mocked_extract_links: Mock,
        mocked_filter_links: Mock,
        mocked_has_next: Mock,
    ) -> None:
        driver = Mock()
        mocked_wait.return_value.until.return_value = True
        mocked_fetch.side_effect = [
            {"products": [{"shopLink": "/p/a-1/?c=750000000"}], "pageSize": 12, "total": 400},
            {"products": [{"shopLink": "/p/b-2/?c=750000000"}], "pageSize": 12, "total": 400},
            None,
        ]
        mocked_extract_links.side_effect = [["a"], ["b"]]
        mocked_filter_links.side_effect = [(["a"], 1, [{"masterSku": "111"}]), (["b"], 0, [])]
        mocked_has_next.side_effect = [True, False]

        pages = list(
            _iterate_seller_product_pages(
                driver,
                KaspiFilterRules(),
                start_page=10,
                max_pages=0,
                processed_master_skus=set(),
                skip_report={
                    "filteredOut": [],
                    "restricted": [],
                    "processed": [],
                    "duplicate": [],
                    "searchPageErrors": [],
                },
            )
        )

        self.assertEqual(pages[0][0], 10)
        self.assertEqual(pages[0][1], ["a"])
        self.assertEqual(pages[0][2], 1)
        self.assertEqual(pages[1][0], 11)
        self.assertEqual(mocked_fetch.call_args_list[0].args[2], 10)
        self.assertEqual(mocked_fetch.call_args_list[1].args[2], 11)

    def test_wait_for_debug_port_succeeds_after_retry(self) -> None:
        with patch(
            "backend.kaspi_attach_workflow._debug_port_ready",
            side_effect=[False, False, True],
        ):
            self.assertTrue(_wait_for_debug_port(9222, timeout_seconds=5))

    def test_wait_for_debug_port_times_out(self) -> None:
        with patch(
            "backend.kaspi_attach_workflow._debug_port_ready",
            return_value=False,
        ):
            self.assertFalse(_wait_for_debug_port(9222, timeout_seconds=0.01))

    def test_debug_chrome_user_data_dir_uses_repo_output_profile(self) -> None:
        profile_dir = _debug_chrome_user_data_dir().replace("\\", "/")
        self.assertTrue(profile_dir.endswith("/output/kaspi_debug_profile"))

    def test_search_results_ready_accepts_product_links_without_ready_text(self) -> None:
        driver = Mock()
        body = Mock()
        body.text = "Выберите ваш город"
        driver.find_element.return_value = body
        driver.execute_script.return_value = 30
        driver.current_url = "https://kaspi.kz/shop/search/?text=test"
        driver.title = "Поиск test | Kaspi Магазин"
        self.assertTrue(_search_results_ready(driver))

    def test_search_results_ready_accepts_empty_results_text(self) -> None:
        driver = Mock()
        body = Mock()
        body.text = "По вашему запросу ничего не найдено"
        driver.find_element.return_value = body
        driver.execute_script.return_value = 0
        driver.current_url = "https://kaspi.kz/shop/search/?text=test"
        driver.title = "Поиск test | Kaspi Магазин"
        self.assertTrue(_search_results_ready(driver))

    def test_resolve_merchant_uid_uses_body_text_first(self) -> None:
        driver = Mock()
        self.assertEqual(_resolve_merchant_uid(driver, "ID - 30413341"), "30413341")

    def test_resolve_merchant_uid_falls_back_to_local_storage(self) -> None:
        driver = Mock()
        driver.execute_script.return_value = "30413341"
        self.assertEqual(_resolve_merchant_uid(driver, "Кабинет продавца"), "30413341")

    @patch("backend.kaspi_attach_workflow._append_result_log")
    def test_attach_candidate_treats_brand_restricted_as_skipped(self, mocked_append_log: Mock) -> None:
        seller_api = Mock()
        seller_api.validate_link_candidate.return_value = {
            "valid": False,
            "errorOffers": [
                {
                    "errorType": "BRAND_RESTRICTED",
                    "errorParams": {"BRAND_NAME": "Qulan"},
                }
            ],
        }
        evaluation = KaspiCandidateEvaluation(
            eligible=True,
            master_sku="108202211",
            title="Цепь Qulan 320575QZ",
            brand="Qulan",
            category="Цепи ювелирные",
            description="Описание",
            weight_grams=4.55,
            price=364000,
            detected_gold_colors=("красное золото",),
            reasons=(),
            source_url="https://kaspi.kz/shop/p/test-108202211/",
        )

        result = _attach_candidate(seller_api, evaluation, KaspiFilterRules())

        self.assertEqual(result["status"], "skipped_restricted")
        self.assertEqual(result["reason"], "BRAND_RESTRICTED")
        self.assertEqual(result["brand"], "Qulan")
        mocked_append_log.assert_called_once()

    @patch("backend.kaspi_attach_workflow.try_restore_kaspi_authorization_via_telegram")
    @patch("backend.kaspi_attach_workflow.time.sleep")
    @patch("backend.kaspi_attach_workflow.WebDriverWait")
    @patch(
        "backend.kaspi_attach_workflow._resolve_merchant_uid",
        side_effect=[None, "30413341"],
    )
    def test_wait_for_seller_authorization_sends_telegram_messages(
        self,
        mocked_resolve_merchant_uid: Mock,
        mocked_wait_class: Mock,
        mocked_sleep: Mock,
        mocked_try_restore_authorization: Mock,
    ) -> None:
        driver = Mock()
        driver.current_url = "https://idmc.shop.kaspi.kz/login"
        mocked_wait_class.return_value.until.return_value = True
        mocked_try_restore_authorization.return_value = False

        def _sleep_side_effect(_seconds: float) -> None:
            driver.current_url = "https://kaspi.kz/mc/#/products"

        mocked_sleep.side_effect = _sleep_side_effect

        _wait_for_seller_authorization(
            driver,
            "Kaspi seller требует повторную авторизацию. Войдите в Chrome, процесс на паузе.",
        )

        self.assertEqual(mocked_resolve_merchant_uid.call_count, 2)
        self.assertEqual(
            mocked_try_restore_authorization.call_args_list[0].args[1],
            "Kaspi seller требует повторную авторизацию. Войдите в Chrome, процесс на паузе.",
        )

    @patch("backend.kaspi_attach_workflow.WebDriverWait")
    def test_open_public_characteristics_tab_clicks_first_matching_tab(self, wait_class: Mock) -> None:
        driver = Mock()
        tab = Mock()
        driver.find_elements.return_value = [tab]
        waiter = wait_class.return_value
        waiter.until.return_value = True

        _open_public_characteristics_tab(driver)

        driver.execute_script.assert_called_once_with("arguments[0].click();", tab)
        waiter.until.assert_called_once()

    def test_open_public_characteristics_tab_is_noop_without_tabs(self) -> None:
        driver = Mock()
        driver.find_elements.return_value = []

        _open_public_characteristics_tab(driver)

        driver.execute_script.assert_not_called()

    def test_resolve_resume_page_uses_saved_page_for_paused_run(self) -> None:
        self.assertEqual(
            _resolve_resume_page(
                {
                    "status": "paused",
                    "nextPage": 7,
                    "stopReason": "page_errors_pending",
                }
            ),
            7,
        )

    def test_resolve_resume_page_resets_completed_run_to_first_page(self) -> None:
        self.assertEqual(
            _resolve_resume_page(
                {
                    "status": "completed",
                    "nextPage": 7,
                }
            ),
            0,
        )

    def test_build_start_notification_message_mentions_resume_page_and_reason(self) -> None:
        message = _build_start_notification_message(
            "цепь золотая",
            5,
            {
                "status": "paused",
                "nextPage": 5,
                "stopReason": "page_errors_pending",
            },
        )
        self.assertIn("Продолжаю с page 5", message)
        self.assertIn("цепь золотая", message)
        self.assertIn("page_errors_pending", message)

    def test_build_start_notification_message_mentions_first_page_for_fresh_run(self) -> None:
        message = _build_start_notification_message("цепь золотая", 0, None)
        self.assertIn("Начинаю с первой страницы", message)
        self.assertIn("цепь золотая", message)

    def test_build_hourly_status_message_contains_compact_progress(self) -> None:
        message = _build_hourly_status_message(
            search_query="цепь золотая",
            resume_page=2,
            scanned_count=15,
            eligible_count=7,
            attached_count=3,
            skipped_restricted_count=2,
            skipped_processed_count=20,
            average_seconds_per_scanned_card=4.67,
        )
        self.assertIn("Kaspi attach статус", message)
        self.assertIn("Запрос: цепь золотая", message)
        self.assertIn("Среднее время на карточку: 4.67 сек", message)
        self.assertIn("Добавлено: 3", message)
        self.assertIn("Закрытых пропущено: 2", message)

    def test_build_completion_notification_message_contains_final_totals(self) -> None:
        message = _build_completion_notification_message(
            {
                "searchQuery": "браслет золотой",
                "scannedCount": 100,
                "eligibleCount": 70,
                "attachedCount": 55,
                "skippedRestrictedCount": 10,
                "skippedProcessedCount": 20,
                "totalDurationSeconds": 400.0,
            }
        )
        self.assertIn("Kaspi attach завершен", message)
        self.assertIn("Запрос: браслет золотой", message)
        self.assertIn("Среднее время на карточку: 4.00 сек", message)
        self.assertIn("Добавлено: 55", message)

    @patch("backend.kaspi_attach_workflow._wait_for_seller_authorization")
    @patch("backend.kaspi_attach_workflow.KaspiSellerApi.resolve_default_store")
    @patch("backend.kaspi_attach_workflow._resolve_merchant_uid")
    @patch("backend.kaspi_attach_workflow.WebDriverWait")
    def test_build_seller_api_retries_after_auth_required(
        self,
        mocked_wait: Mock,
        mocked_resolve_merchant_uid: Mock,
        mocked_resolve_default_store: Mock,
        mocked_wait_for_authorization: Mock,
    ) -> None:
        driver = Mock()
        mocked_wait.return_value.until.return_value = True
        mocked_resolve_merchant_uid.return_value = "30413341"
        mocked_resolve_default_store.side_effect = [
            KaspiSellerApiAuthRequiredError("auth"),
            ("750000000", "30413341_PP5"),
        ]
        driver.execute_script.side_effect = [
            "ID - 30413341",
            "Mozilla/5.0",
            "ID - 30413341",
            "Mozilla/5.0",
        ]
        driver.execute_cdp_cmd.side_effect = [
            {},
            {"cookies": []},
            {},
            {"cookies": []},
        ]

        api = _build_seller_api(driver)

        self.assertEqual(api.context.merchant_uid, "30413341")
        self.assertEqual(api.context.city_id, "750000000")
        self.assertEqual(api.context.store_id, "30413341_PP5")
        mocked_wait_for_authorization.assert_called_once()

    @patch("backend.kaspi_attach_workflow._append_result_log")
    @patch("backend.kaspi_attach_workflow.write_kaspi_attach_skip_report")
    @patch("backend.kaspi_attach_workflow.save_kaspi_attach_state")
    @patch("backend.kaspi_attach_workflow.load_kaspi_attach_state")
    @patch("backend.kaspi_attach_workflow.collect_processed_master_skus")
    @patch("backend.kaspi_attach_workflow._iterate_seller_product_pages")
    @patch("backend.kaspi_attach_workflow._build_seller_driver")
    @patch("backend.kaspi_attach_workflow._build_public_driver")
    @patch("backend.kaspi_attach_workflow._send_telegram_notification")
    def test_run_workflow_sends_start_notification_and_resumes_from_saved_page(
        self,
        mocked_send_telegram_notification: Mock,
        mocked_build_public_driver: Mock,
        mocked_build_seller_driver: Mock,
        mocked_iterate_pages: Mock,
        mocked_collect_processed: Mock,
        mocked_load_state: Mock,
        mocked_save_state: Mock,
        mocked_write_skip_report: Mock,
        mocked_append_log: Mock,
    ) -> None:
        public_driver = Mock()
        seller_driver = Mock()
        mocked_build_public_driver.return_value = public_driver
        mocked_build_seller_driver.return_value = seller_driver
        mocked_iterate_pages.return_value = []
        mocked_collect_processed.return_value = set()
        mocked_load_state.return_value = {
            "status": "paused",
            "nextPage": 9,
            "stopReason": "page_errors_pending",
        }
        mocked_write_skip_report.return_value = "C:/tmp/skip-report.json"

        summary = run_kaspi_attach_workflow(
            rules=KaspiFilterRules(),
            max_pages=0,
            max_products=0,
            dry_run=False,
        )

        self.assertEqual(summary["startedFromPage"], 9)
        self.assertEqual(summary["resumeFromPage"], 9)
        self.assertEqual(summary["statePath"].replace("\\", "/").split("/")[-1], "kaspi_attach_state.json")
        self.assertIn("Kaspi attach статус", mocked_send_telegram_notification.call_args_list[0].args[0])
        self.assertIn("Текущая страница старта: 9", mocked_send_telegram_notification.call_args_list[0].args[0])
        self.assertIn("Среднее время на карточку: —", mocked_send_telegram_notification.call_args_list[0].args[0])
        self.assertIn("Добавлено: 0", mocked_send_telegram_notification.call_args_list[0].args[0])
        self.assertIn("Kaspi attach завершен", mocked_send_telegram_notification.call_args_list[-1].args[0])
        self.assertEqual(mocked_iterate_pages.call_args.kwargs["start_page"], 9)
        self.assertGreaterEqual(mocked_save_state.call_count, 1)
        public_driver.quit.assert_called_once()
        seller_driver.quit.assert_called_once()
        mocked_append_log.assert_called_once()

    @patch("backend.kaspi_attach_workflow._append_result_log")
    @patch("backend.kaspi_attach_workflow.write_kaspi_attach_skip_report")
    @patch("backend.kaspi_attach_workflow.save_kaspi_attach_state")
    @patch("backend.kaspi_attach_workflow.load_kaspi_attach_state")
    @patch("backend.kaspi_attach_workflow.collect_processed_master_skus")
    @patch("backend.kaspi_attach_workflow._iterate_seller_product_pages")
    @patch("backend.kaspi_attach_workflow._build_seller_driver")
    @patch("backend.kaspi_attach_workflow._build_public_driver")
    @patch("backend.kaspi_attach_workflow._send_telegram_notification")
    def test_run_workflow_pauses_when_seller_search_page_errors_persist(
        self,
        mocked_send_telegram_notification: Mock,
        mocked_build_public_driver: Mock,
        mocked_build_seller_driver: Mock,
        mocked_iterate_pages: Mock,
        mocked_collect_processed: Mock,
        mocked_load_state: Mock,
        mocked_save_state: Mock,
        mocked_write_skip_report: Mock,
        mocked_append_log: Mock,
    ) -> None:
        public_driver = Mock()
        seller_driver = Mock()
        mocked_build_public_driver.return_value = public_driver
        mocked_build_seller_driver.return_value = seller_driver
        mocked_iterate_pages.side_effect = KaspiAttachPageErrorsPendingError(2)
        mocked_collect_processed.return_value = set()
        mocked_load_state.return_value = {
            "status": "paused",
            "nextPage": 2,
            "stopReason": "page_errors_pending",
        }
        mocked_write_skip_report.return_value = "C:/tmp/skip-report.json"

        summary = run_kaspi_attach_workflow(
            rules=KaspiFilterRules(),
            max_pages=0,
            max_products=0,
            dry_run=False,
        )

        self.assertEqual(summary["startedFromPage"], 2)
        self.assertEqual(summary["resumeFromPage"], 2)
        self.assertEqual(summary["stopReason"], "page_errors_pending")
        self.assertEqual(mocked_save_state.call_args.kwargs["status"], "paused")
        self.assertEqual(mocked_save_state.call_args.kwargs["next_page"], 2)
        self.assertIn("Kaspi attach статус", mocked_send_telegram_notification.call_args_list[0].args[0])
        self.assertIn("Текущая страница старта: 2", mocked_send_telegram_notification.call_args_list[0].args[0])
        self.assertEqual(len(mocked_send_telegram_notification.call_args_list), 1)
        public_driver.quit.assert_called_once()
        seller_driver.quit.assert_called_once()
        mocked_append_log.assert_called_once()

    @patch("backend.kaspi_attach_workflow._append_result_log")
    @patch("backend.kaspi_attach_workflow.write_kaspi_attach_skip_report")
    @patch("backend.kaspi_attach_workflow.save_kaspi_attach_state")
    @patch("backend.kaspi_attach_workflow.load_kaspi_attach_state")
    @patch("backend.kaspi_attach_workflow.collect_processed_master_skus")
    @patch("backend.kaspi_attach_workflow._attach_candidate")
    @patch("backend.kaspi_attach_workflow._build_seller_api")
    @patch("backend.kaspi_attach_workflow._inspect_public_product")
    @patch("backend.kaspi_attach_workflow._iterate_seller_product_pages")
    @patch("backend.kaspi_attach_workflow._build_seller_driver")
    @patch("backend.kaspi_attach_workflow._build_public_driver")
    @patch("backend.kaspi_attach_workflow._send_telegram_notification")
    def test_run_workflow_does_not_pause_on_card_level_errors(
        self,
        mocked_send_telegram_notification: Mock,
        mocked_build_public_driver: Mock,
        mocked_build_seller_driver: Mock,
        mocked_iterate_pages: Mock,
        mocked_inspect_public_product: Mock,
        mocked_build_seller_api: Mock,
        mocked_attach_candidate: Mock,
        mocked_collect_processed: Mock,
        mocked_load_state: Mock,
        mocked_save_state: Mock,
        mocked_write_skip_report: Mock,
        mocked_append_log: Mock,
    ) -> None:
        public_driver = Mock()
        seller_driver = Mock()
        mocked_build_public_driver.return_value = public_driver
        mocked_build_seller_driver.return_value = seller_driver
        mocked_iterate_pages.return_value = [(12, ["https://kaspi.kz/shop/p/test-1/"], 0, [])]
        mocked_inspect_public_product.return_value = KaspiCandidateEvaluation(
            eligible=True,
            master_sku="116570236",
            title="Цепь ALIM GOLD 84843864",
            brand="ALIM GOLD",
            category="Цепи ювелирные",
            description="Описание",
            weight_grams=4.0,
            price=320000,
            detected_gold_colors=("желтое золото",),
            reasons=(),
            source_url="https://kaspi.kz/shop/p/test-1/",
        )
        mocked_attach_candidate.return_value = {
            "status": "error",
            "masterSku": "116570236",
            "title": "Цепь ALIM GOLD 84843864",
            "error": "Kaspi seller API did not respond for POST https://mc.shop.kaspi.kz/pricefeed/upload/merchant/process after 3 attempts.",
            "attachSeconds": 4.32,
        }
        mocked_build_seller_api.return_value = Mock()
        mocked_collect_processed.return_value = set()
        mocked_load_state.return_value = {
            "status": "paused",
            "nextPage": 12,
            "stopReason": "page_errors_pending",
        }
        mocked_write_skip_report.return_value = "C:/tmp/skip-report.json"

        summary = run_kaspi_attach_workflow(
            rules=KaspiFilterRules(),
            max_pages=0,
            max_products=0,
            dry_run=False,
        )

        self.assertEqual(summary["startedFromPage"], 12)
        self.assertEqual(summary["resumeFromPage"], 13)
        self.assertIsNone(summary["stopReason"])
        self.assertEqual(mocked_save_state.call_args.kwargs["status"], "completed")
        self.assertEqual(mocked_save_state.call_args.kwargs["next_page"], 13)
        self.assertIn("Kaspi attach статус", mocked_send_telegram_notification.call_args_list[0].args[0])
        self.assertIn("Kaspi attach завершен", mocked_send_telegram_notification.call_args_list[-1].args[0])
        public_driver.quit.assert_called_once()
        seller_driver.quit.assert_called_once()
        mocked_append_log.assert_called_once()

    @patch("backend.kaspi_attach_workflow._append_result_log")
    @patch("backend.kaspi_attach_workflow.write_kaspi_attach_skip_report")
    @patch("backend.kaspi_attach_workflow._iterate_public_product_pages")
    @patch("backend.kaspi_attach_workflow._iterate_seller_product_pages")
    @patch("backend.kaspi_attach_workflow._build_seller_driver")
    @patch("backend.kaspi_attach_workflow._build_public_driver")
    def test_run_workflow_uses_public_discovery_when_enabled(
        self,
        mocked_build_public_driver: Mock,
        mocked_build_seller_driver: Mock,
        mocked_iterate_seller_pages: Mock,
        mocked_iterate_public_pages: Mock,
        mocked_write_skip_report: Mock,
        mocked_append_log: Mock,
    ) -> None:
        public_driver = Mock()
        seller_driver = Mock()
        mocked_build_public_driver.return_value = public_driver
        mocked_build_seller_driver.return_value = seller_driver
        mocked_iterate_public_pages.return_value = []
        mocked_iterate_seller_pages.return_value = []
        mocked_write_skip_report.return_value = "C:/tmp/skip-report.json"

        summary = run_kaspi_attach_workflow(
            rules=KaspiFilterRules(
                use_public_search_discovery=True,
                public_price_facets=("200 000 - 499 999 т",),
            ),
            max_pages=0,
            max_products=0,
            dry_run=True,
        )

        self.assertEqual(summary["scannedCount"], 0)
        mocked_iterate_public_pages.assert_called_once()
        mocked_iterate_seller_pages.assert_not_called()
        public_driver.quit.assert_called_once()
        seller_driver.quit.assert_called_once()
        mocked_append_log.assert_called_once()


if __name__ == "__main__":
    unittest.main()
