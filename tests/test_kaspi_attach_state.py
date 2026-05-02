from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.kaspi_attach_rules import KaspiFilterRules
from backend.kaspi_attach_state import (
    build_kaspi_attach_state_key,
    load_kaspi_attach_state,
    save_kaspi_attach_state,
)


class KaspiAttachStateTests(unittest.TestCase):
    def test_build_state_key_changes_with_rules(self) -> None:
        first = build_kaspi_attach_state_key(KaspiFilterRules(search_query="браслет золотой"))
        second = build_kaspi_attach_state_key(
            KaspiFilterRules(
                search_query="браслет золотой",
                allowed_insert_markers=("фианит",),
            )
        )
        self.assertNotEqual(first, second)

    def test_build_state_key_changes_with_public_discovery_price_facet(self) -> None:
        first = build_kaspi_attach_state_key(KaspiFilterRules(search_query="цепь золотая"))
        second = build_kaspi_attach_state_key(
            KaspiFilterRules(
                search_query="цепь золотая",
                use_public_search_discovery=True,
                public_price_facets=("200 000 - 499 999 т",),
            )
        )
        self.assertNotEqual(first, second)

    def test_save_and_load_state_round_trip(self) -> None:
        rules = KaspiFilterRules(search_query="браслет золотой")
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_attach_state.json"
            with patch("backend.kaspi_attach_state.KASPI_ATTACH_STATE_PATH", state_path):
                saved_path = save_kaspi_attach_state(
                    rules,
                    next_page=123,
                    status="paused",
                    stop_reason="seller_api_timeout_streak",
                )
                loaded = load_kaspi_attach_state(rules)

            self.assertEqual(str(state_path), saved_path)
            self.assertEqual(loaded["nextPage"], 123)
            self.assertEqual(loaded["status"], "paused")
            self.assertEqual(loaded["stopReason"], "seller_api_timeout_streak")

            persisted = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(len(persisted), 1)


if __name__ == "__main__":
    unittest.main()
