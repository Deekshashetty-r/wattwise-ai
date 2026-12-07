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
                ) VALUES (?, ?, ?, 0, 0, 'MATCH', 0)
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

        self.assertEqual(first["forecast_units"], 95.0)
        self.assertEqual(first["target_month"], "2025-07")
        self.assertTrue(first["alert_triggered"])
        self.assertTrue(first["alert_sent"])
        self.assertFalse(second["alert_sent"])
        payload = json.loads(self.payload_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["next_slab_threshold"], 101.0)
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

        self.assertFalse(result["alert_triggered"])
        self.assertFalse(result["alert_sent"])
        self.assertFalse(self.payload_path.exists())


if __name__ == "__main__":
    unittest.main()
