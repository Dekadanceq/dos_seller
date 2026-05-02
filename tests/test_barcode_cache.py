import unittest
from unittest.mock import patch

from backend.barcode_cache import reserve_barcodes


class BarcodeCacheTests(unittest.TestCase):
    @patch("backend.barcode_cache._save_cache")
    @patch("backend.barcode_cache._load_cache", return_value={})
    @patch("backend.barcode_cache.generate_barcodes", return_value=["1", "2"])
    def test_reserve_barcodes_uses_generated_values(
        self,
        generate_mock,
        load_mock,
        save_mock,
    ) -> None:
        barcodes = reserve_barcodes("key", 2)
        self.assertEqual(barcodes, ["1", "2"])
        generate_mock.assert_called_once_with(2)
        load_mock.assert_called_once()
        save_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
