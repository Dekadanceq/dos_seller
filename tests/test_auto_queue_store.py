from pathlib import Path
import tempfile
import unittest

from backend import auto_queue_store


class AutoQueueStoreTests(unittest.TestCase):
    def test_save_and_load_auto_queue_jobs_roundtrip(self) -> None:
        original_path = auto_queue_store.AUTO_QUEUE_STATE_PATH
        original_output_dir = auto_queue_store.OUTPUT_DIR

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_root = Path(tmp_dir)
            auto_queue_store.OUTPUT_DIR = temp_root
            auto_queue_store.AUTO_QUEUE_STATE_PATH = temp_root / "auto_queue_state.json"
            try:
                auto_queue_store.save_auto_queue_jobs(
                    {
                        "auto-1": {
                            "jobId": "auto-1",
                            "status": "running",
                            "items": [{"url": "https://global.wildberries.ru/catalog/1/detail.aspx"}],
                        }
                    }
                )
                loaded = auto_queue_store.load_auto_queue_jobs()
                self.assertIn("auto-1", loaded)
                self.assertEqual(loaded["auto-1"]["status"], "running")
            finally:
                auto_queue_store.OUTPUT_DIR = original_output_dir
                auto_queue_store.AUTO_QUEUE_STATE_PATH = original_path


if __name__ == "__main__":
    unittest.main()
