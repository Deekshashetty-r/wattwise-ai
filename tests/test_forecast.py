import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.db_init import init_database
from src.forecast import forecast_and_check_alert


class ForecastAndAlertTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "wattwise.db"
        self.connection = init_database(self.db_path)
        for month, units in zip(
            ("2025-01", "2025-02", "2025-03", "2025-04", "2025-05", "2025-06"),
            (90, 92, 94, 96, 98, 100),
        ):
            self.connection.execute(
                """
                INSERT INTO bills (
                    consumer_id, billing_month, units_consumed, billed_amount,
                    expected_amount, audit_status, discrepancy
                ) VALUES (?, ?, ?, 500, 500, 'MATCH', 0)
                """,
                ("consumer-1", month, units),
            )
        self.connection.commit()
        self.connection.close()
        self.tariff = {
            "slab_warning_buffer_units": 10,
            "slabs": [
                {"min_units": 0, "max_units": 100, "rate_per_unit": 5},
                {"min_units": 101, "max_units": None, "rate_per_unit": 7},
            ],
        }
        self.payload_path = Path(self.temp_dir.name) / "alert_payload.json"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_creates_payload_and_deduplicates_same_month_and_threshold(self):
        with patch("src.forecast.ALERT_PAYLOAD_PATH", self.payload_path):
            first = forecast_and_check_alert(
                "consumer-1", self.db_path, self.tariff
            )
            second = forecast_and_check_alert(
                "consumer-1", self.db_path, self.tariff
            )

        self.assertEqual(first["forecast_units"], 102.0)
        self.assertEqual(first["target_month"], "2025-07")
        self.assertTrue(first["forecast_slab_risk"])
        self.assertTrue(first["alert_triggered"])
        self.assertTrue(first["alert_sent"])
        self.assertFalse(second["alert_sent"])

        payload = json.loads(self.payload_path.read_text(encoding="utf-8"))
        self.assertEqual(
            payload,
            {
                "should_alert": True,
                "consumer_id": "consumer-1",
                "billing_month": "2025-06",
                "billed_amount": 500.0,
                "expected_amount": 500.0,
                "forecast_units": 102,
                "next_slab_threshold": 100,
                "alert_reason": "Forecast 102 units is projected to cross into the >100 unit slab.",
            },
        )
        connection = init_database(self.db_path)
        try:
            count = connection.execute(
                "SELECT COUNT(*) FROM alerts_sent"
            ).fetchone()[0]
            self.assertEqual(count, 1)
        finally:
            connection.close()

    def test_does_not_create_payload_when_outside_warning_buffer(self):
        connection = init_database(self.db_path)
        try:
            connection.execute(
                "UPDATE bills SET units_consumed = 80 WHERE consumer_id = ?",
                ("consumer-1",),
            )
            connection.commit()
        finally:
            connection.close()
        with patch("src.forecast.ALERT_PAYLOAD_PATH", self.payload_path):
            result = forecast_and_check_alert(
                "consumer-1", self.db_path, self.tariff
            )

        self.assertFalse(result["forecast_slab_risk"])
        self.assertFalse(result["alert_triggered"])
        self.assertFalse(result["alert_sent"])
        self.assertFalse(self.payload_path.exists())

    def test_isolates_consumer_forecasts_and_emits_flat_overcharge_payload(self):
        multi_slab_tariff = {
            "slab_warning_buffer_units": 10,
            "slabs": [
                {"min_units": 0, "max_units": 100, "rate_per_unit": 5.0},
                {"min_units": 101, "max_units": 200, "rate_per_unit": 7.0},
                {"min_units": 201, "max_units": 300, "rate_per_unit": 9.0},
                {"min_units": 301, "max_units": 10000, "rate_per_unit": 11.0},
            ],
        }
        connection = init_database(self.db_path)
        try:
            for idx, units in enumerate((168, 179, 187, 196, 205, 214), start=7):
                connection.execute(
                    """
                    INSERT INTO bills (
                        consumer_id, billing_month, units_consumed, billed_amount,
                        expected_amount, audit_status, discrepancy
                    ) VALUES (?, ?, ?, 1500, 1500, 'MATCH', 0)
                    """,
                    ("DEMO-001", f"2026-{idx:02d}", units),
                )
            for month, units, billed, expected, status in (
                ("2026-10", 290, 2280.0, 2280.0, "MATCH"),
                ("2026-11", 305, 2425.0, 2425.0, "MATCH"),
                ("2026-12", 320, 2950.0, 2410.0, "OVERCHARGED"),
            ):
                connection.execute(
                    """
                    INSERT INTO bills (
                        consumer_id, billing_month, units_consumed, billed_amount,
                        expected_amount, audit_status, discrepancy
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    ("DEMO-002", month, units, billed, expected, status, billed - expected),
                )
            connection.commit()
        finally:
            connection.close()

        with patch("src.forecast.ALERT_PAYLOAD_PATH", self.payload_path):
            demo1 = forecast_and_check_alert("DEMO-001", self.db_path, multi_slab_tariff)
            self.assertFalse(demo1["forecast_slab_risk"])
            self.assertFalse(demo1["should_alert"])
            self.assertFalse(self.payload_path.exists())

            demo2 = forecast_and_check_alert("DEMO-002", self.db_path, multi_slab_tariff)

        self.assertTrue(demo2["forecast_slab_risk"])
        self.assertTrue(demo2["should_alert"])
        self.assertEqual(demo2["forecast_units"], 335.0)
        self.assertEqual(demo2["next_slab_threshold"], 300.0)
        payload = json.loads(self.payload_path.read_text(encoding="utf-8"))
        self.assertEqual(
            payload,
            {
                "should_alert": True,
                "consumer_id": "DEMO-002",
                "billing_month": "2026-12",
                "billed_amount": 2950.0,
                "expected_amount": 2410.0,
                "forecast_units": 335,
                "next_slab_threshold": 300,
                "alert_reason": "Overcharged by ₹540.00 and projected to stay in the >300 unit slab.",
            },
        )


if __name__ == "__main__":
    unittest.main()
