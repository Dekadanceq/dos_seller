from __future__ import annotations

import signal
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.kaspi_pricing_service import (
    restore_kaspi_pricing_auto_cycle_if_configured,
)
from backend.kaspi_pricing_telegram_bot import (
    start_kaspi_pricing_telegram_bot_if_configured,
    stop_kaspi_pricing_telegram_bot,
)
from backend.kaspi_seller_http_auth import is_kaspi_seller_http_auth_running


def main() -> int:
    stop_requested = False

    def request_stop(_signum, _frame) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    auto_status = restore_kaspi_pricing_auto_cycle_if_configured()
    runner = start_kaspi_pricing_telegram_bot_if_configured()
    if runner is None:
        print("Kaspi Telegram bot is disabled or not configured.", flush=True)
        return 1
    print(
        "Kaspi Telegram runner started. "
        f"auto_status={auto_status.get('status')} group={auto_status.get('groupQuery')}",
        flush=True,
    )
    try:
        while not stop_requested:
            if not runner.is_alive():
                if is_kaspi_seller_http_auth_running():
                    time.sleep(5.0)
                    continue
                restarted_runner = start_kaspi_pricing_telegram_bot_if_configured()
                if restarted_runner is not None and restarted_runner.is_alive():
                    runner = restarted_runner
                    print("Kaspi Telegram runner restarted.", flush=True)
                    continue
                print("Kaspi Telegram runner stopped unexpectedly.", flush=True)
                time.sleep(5.0)
                continue
            time.sleep(5.0)
    finally:
        stop_kaspi_pricing_telegram_bot(timeout_seconds=10.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
