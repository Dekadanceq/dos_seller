from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.kaspi_order_notification_service import (
    collect_kaspi_order_notifications,
    format_kaspi_order_notification_message,
)


class KaspiOrderNotificationServiceTests(unittest.TestCase):
    def test_collect_seeds_existing_orders_then_returns_only_new_orders(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "kaspi_order_notifications_state.json"
            with (
                patch(
                    "backend.kaspi_order_notification_service.KASPI_ORDER_NOTIFICATION_STATE_PATH",
                    state_path,
                ),
                patch(
                    "backend.kaspi_order_notification_service.fetch_kaspi_order_notification_bundles"
                ) as mocked_fetch,
                patch(
                    "backend.kaspi_order_notification_service.build_kaspi_order_notification_item"
                ) as mocked_build_item,
            ):
                mocked_fetch.return_value = [{"id": "order-1"}]
                mocked_build_item.return_value = {
                    "orderId": "order-1",
                    "orderCode": "1001",
                    "status": "APPROVED_BY_BANK",
                }

                first_result = collect_kaspi_order_notifications()

                self.assertEqual(first_result["status"], "seeded")
                self.assertEqual(first_result["notifiedCount"], 0)
                self.assertEqual(first_result["orders"], [])

                mocked_fetch.return_value = [{"id": "order-1"}, {"id": "order-2"}]
                mocked_build_item.side_effect = [
                    {
                        "orderId": "order-1",
                        "orderCode": "1001",
                        "status": "APPROVED_BY_BANK",
                    },
                    {
                        "orderId": "order-2",
                        "orderCode": "1002",
                        "status": "APPROVED_BY_BANK",
                    },
                ]

                second_result = collect_kaspi_order_notifications()

                self.assertEqual(second_result["status"], "ok")
                self.assertEqual(second_result["notifiedCount"], 1)
                self.assertEqual(second_result["orders"][0]["orderId"], "order-2")

                mocked_build_item.side_effect = [
                    {
                        "orderId": "order-1",
                        "orderCode": "1001",
                        "status": "APPROVED_BY_BANK",
                    },
                    {
                        "orderId": "order-2",
                        "orderCode": "1002",
                        "status": "APPROVED_BY_BANK",
                    },
                ]

                third_result = collect_kaspi_order_notifications()

                self.assertEqual(third_result["notifiedCount"], 0)
                self.assertEqual(third_result["orders"], [])

    def test_format_order_notification_message_keeps_order_details(self) -> None:
        text = format_kaspi_order_notification_message(
            [
                {
                    "orderId": "order-1",
                    "orderCode": "1001",
                    "status": "APPROVED_BY_BANK",
                    "price": 25000,
                    "phone": "+7 707 000 00 01",
                    "city": "Алматы",
                    "deliveryMethod": "Kaspi Доставка",
                    "productLines": [
                        {"title": "Велосипед BMX", "quantity": 1},
                    ],
                }
            ]
        )

        self.assertIn("Новые заказы Kaspi: 1", text)
        self.assertIn("------------------------------", text)
        self.assertIn("Заказ: 1001", text)
        self.assertIn("новый, нужно обработать", text)
        self.assertIn("25 000 тг", text)
        self.assertIn("Телефон: +7 707 000 00 01", text)
        self.assertIn("Велосипед BMX x 1", text)

    def test_format_order_notification_message_marks_missing_phone_as_unavailable(self) -> None:
        text = format_kaspi_order_notification_message(
            [
                {
                    "orderId": "order-1",
                    "orderCode": "1001",
                    "status": "APPROVED_BY_BANK",
                    "price": 25000,
                    "phone": "",
                    "city": "Алматы",
                    "deliveryMethod": "Kaspi Доставка",
                    "productLines": [],
                }
            ]
        )

        self.assertIn("Телефон: недоступен через API", text)


if __name__ == "__main__":
    unittest.main()
