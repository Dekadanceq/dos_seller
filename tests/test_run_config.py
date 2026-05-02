from __future__ import annotations

import unittest
from unittest.mock import patch

import run


class RunConfigTests(unittest.TestCase):
    def test_defaults_to_localhost_without_deploy_port(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(run.resolve_host(), "127.0.0.1")
            self.assertEqual(run.resolve_port(), 8000)

    def test_uses_public_host_when_platform_port_is_set(self) -> None:
        with patch.dict("os.environ", {"PORT": "10000"}, clear=True):
            self.assertEqual(run.resolve_host(), "0.0.0.0")
            self.assertEqual(run.resolve_port(), 10000)

    def test_host_overrides_platform_default(self) -> None:
        with patch.dict("os.environ", {"HOST": "127.0.0.1", "PORT": "10000"}, clear=True):
            self.assertEqual(run.resolve_host(), "127.0.0.1")

    def test_invalid_port_exits(self) -> None:
        with patch.dict("os.environ", {"PORT": "not-a-port"}, clear=True):
            with self.assertRaises(SystemExit):
                run.resolve_port()


if __name__ == "__main__":
    unittest.main()
