import unittest

from backend.wb_requirements import get_publication_requirements


class WBRequirementsTests(unittest.TestCase):
    def test_requirements_payload_has_expected_sections(self) -> None:
        payload = get_publication_requirements()
        self.assertIn("requirements", payload)
        self.assertIn("automationCoverage", payload)
        self.assertIn("pendingAutomation", payload)
        self.assertGreater(len(payload["requirements"]), 0)


if __name__ == "__main__":
    unittest.main()
