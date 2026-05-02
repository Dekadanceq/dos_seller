from __future__ import annotations

from argparse import Namespace
import io
import unittest
from unittest.mock import Mock, patch

import run_kaspi_attach


class RunKaspiAttachTests(unittest.TestCase):
    def test_build_parser_defaults_match_necklace_rules(self) -> None:
        parser = run_kaspi_attach.build_parser()
        args = parser.parse_args([])

        self.assertEqual(args.query, "колье золотое")
        self.assertEqual(args.min_weight, 2.0)
        self.assertEqual(args.price_per_gram, 80000)
        self.assertEqual(args.required_proof, "585")
        self.assertFalse(args.public_discovery)
        self.assertIsNone(args.public_price_facets)
        self.assertIsNone(args.required_product_terms)
        self.assertIsNone(args.allowed_insert_markers)

    def test_build_parser_accepts_public_facets_and_product_rules(self) -> None:
        parser = run_kaspi_attach.build_parser()
        args = parser.parse_args(
            [
                "--query",
                "цепь золотая",
                "--min-weight",
                "3",
                "--public-discovery",
                "--public-price-facet",
                "200 000 - 499 999 т",
                "--public-price-facet",
                "более 500 000 т",
                "--required-product-term",
                "цепь",
                "--allowed-insert-marker",
                "фианит",
                "--allowed-insert-marker",
                "без вставки",
            ]
        )

        self.assertEqual(args.query, "цепь золотая")
        self.assertEqual(args.min_weight, 3.0)
        self.assertTrue(args.public_discovery)
        self.assertEqual(args.public_price_facets, ["200 000 - 499 999 т", "более 500 000 т"])
        self.assertEqual(args.required_product_terms, ["цепь"])
        self.assertEqual(args.allowed_insert_markers, ["фианит", "без вставки"])

    def test_should_resume_after_summary_for_retryable_stop_reason(self) -> None:
        self.assertTrue(
            run_kaspi_attach._should_resume_after_summary(
                {"stopReason": "page_errors_pending"},
                dry_run=False,
            )
        )
        self.assertTrue(
            run_kaspi_attach._should_resume_after_summary(
                {"stopReason": "seller_api_timeout_streak"},
                dry_run=False,
            )
        )
        self.assertFalse(
            run_kaspi_attach._should_resume_after_summary(
                {"stopReason": None},
                dry_run=False,
            )
        )
        self.assertFalse(
            run_kaspi_attach._should_resume_after_summary(
                {"stopReason": "page_errors_pending"},
                dry_run=True,
            )
        )

    def test_build_pause_message_contains_reason_and_resume_page(self) -> None:
        message = run_kaspi_attach._build_pause_message(
            {"stopReason": "page_errors_pending", "resumeFromPage": 12},
            15.0,
        )
        self.assertIn("page_errors_pending", message)
        self.assertIn("page 12", message)
        self.assertIn("15 сек", message)

    @patch("run_kaspi_attach.time.sleep")
    @patch("run_kaspi_attach.run_kaspi_attach_workflow")
    @patch("run_kaspi_attach.build_parser")
    def test_main_restarts_workflow_until_completed(
        self,
        mocked_build_parser: Mock,
        mocked_run_workflow: Mock,
        mocked_sleep: Mock,
    ) -> None:
        parser = Mock()
        parser.parse_args.return_value = Namespace(
            query="цепь золотая",
            max_pages=0,
            max_products=0,
            min_weight=3.0,
            price_per_gram=80000,
            stock_count=10,
            required_proof="585",
            allowed_colors=None,
            required_product_terms=None,
            allowed_insert_markers=None,
            dry_run=False,
            public_discovery=False,
            public_price_facets=None,
        )
        mocked_build_parser.return_value = parser
        mocked_run_workflow.side_effect = [
            {
                "workflow": "kaspi_attach",
                "stopReason": "page_errors_pending",
                "resumeFromPage": 12,
            },
            {
                "workflow": "kaspi_attach",
                "stopReason": None,
                "resumeFromPage": 13,
            },
        ]

        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            exit_code = run_kaspi_attach.main()

        self.assertEqual(exit_code, 0)
        self.assertEqual(mocked_run_workflow.call_count, 2)
        mocked_sleep.assert_called_once_with(15.0)
        self.assertIn("Kaspi attach paused: page_errors_pending", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
