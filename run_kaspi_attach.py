from __future__ import annotations

import argparse
import json
import sys
import time

from backend.kaspi_attach_rules import KaspiFilterRules
from backend.kaspi_attach_workflow import run_kaspi_attach_workflow


RETRYABLE_STOP_REASONS = {
    "page_errors_pending",
    "seller_api_timeout_streak",
}
STOP_REASON_RETRY_DELAYS_SECONDS = {
    "page_errors_pending": 15.0,
    "seller_api_timeout_streak": 60.0,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="One-off Kaspi jewelry attach workflow.",
    )
    parser.add_argument("--query", default="колье золотое")
    parser.add_argument("--max-pages", type=int, default=0, help="0 = scan all result pages.")
    parser.add_argument(
        "--max-products",
        type=int,
        default=0,
        help="0 = process all found products.",
    )
    parser.add_argument("--min-weight", type=float, default=2.0)
    parser.add_argument("--price-per-gram", type=int, default=80000)
    parser.add_argument("--stock-count", type=int, default=10)
    parser.add_argument("--required-proof", default="585")
    parser.add_argument(
        "--allowed-color",
        action="append",
        dest="allowed_colors",
        help="Allowed gold color phrase. Can be passed multiple times.",
    )
    parser.add_argument(
        "--required-product-term",
        action="append",
        dest="required_product_terms",
        help="Required product term. Can be passed multiple times.",
    )
    parser.add_argument(
        "--allowed-insert-marker",
        action="append",
        dest="allowed_insert_markers",
        help="Allowed insert marker phrase. Can be passed multiple times.",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--public-discovery",
        action="store_true",
        help="Use public Kaspi catalog search instead of seller add-product search.",
    )
    parser.add_argument(
        "--public-price-facet",
        action="append",
        dest="public_price_facets",
        help="Exact public Kaspi price filter label, for example '200 000 - 499 999 т'. Can be passed multiple times.",
    )
    return parser


def _normalized_stop_reason(summary: dict[str, object]) -> str:
    return str(summary.get("stopReason") or "").strip()


def _should_resume_after_summary(summary: dict[str, object], *, dry_run: bool) -> bool:
    if dry_run:
        return False
    return _normalized_stop_reason(summary) in RETRYABLE_STOP_REASONS


def _retry_delay_seconds(summary: dict[str, object]) -> float:
    return STOP_REASON_RETRY_DELAYS_SECONDS.get(_normalized_stop_reason(summary), 15.0)


def _build_pause_message(summary: dict[str, object], delay_seconds: float) -> str:
    stop_reason = _normalized_stop_reason(summary) or "unknown"
    resume_page = int(summary.get("resumeFromPage") or 0)
    return (
        f"Kaspi attach paused: {stop_reason}. "
        f"Повторный запуск с page {resume_page} через {int(delay_seconds)} сек."
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args()
    allowed_colors = tuple(args.allowed_colors or ("желтое золото", "красное золото"))
    required_product_terms = tuple(args.required_product_terms or ("колье",))
    allowed_insert_markers = tuple(args.allowed_insert_markers or ("фианит", "без вставки", "без вставок"))
    rules = KaspiFilterRules(
        search_query=args.query,
        min_weight_grams=args.min_weight,
        required_proof=args.required_proof,
        price_per_gram=args.price_per_gram,
        stock_count=args.stock_count,
        allowed_gold_colors=allowed_colors,
        required_product_terms=required_product_terms,
        allowed_insert_markers=allowed_insert_markers,
        use_public_search_discovery=bool(args.public_discovery or args.public_price_facets),
        public_price_facets=tuple(args.public_price_facets or ()),
    )
    while True:
        result = run_kaspi_attach_workflow(
            rules=rules,
            max_pages=args.max_pages,
            max_products=args.max_products,
            dry_run=args.dry_run,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not _should_resume_after_summary(result, dry_run=args.dry_run):
            break
        delay_seconds = _retry_delay_seconds(result)
        print(_build_pause_message(result, delay_seconds), flush=True)
        time.sleep(delay_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
