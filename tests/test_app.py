import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

import app as app_module
from app import recalculate_bill, save_bill
from src.db_init import init_database


class RecalculateBillTests(unittest.TestCase):
    def setUp(self):
        self.tariff = {
            "fixed_charge": 50.0,
            "rounding_tolerance": 1.0,
            "slab_warning_buffer_units": 10,
            "slabs": [
                {"min_units": 0, "max_units": 100, "rate_per_unit": 5.0},
                {"min_units": 101, "max_units": 200, "rate_per_unit": 7.0},
                {"min_units": 201, "max_units": 300, "rate_per_unit": 9.0},
                {"min_units": 301, "max_units": 10000, "rate_per_unit": 11.0},
            ],
        }

    def test_recalculates_stale_expected_amount_using_progressive_tariff(self):
        stored_bill = {
            "units_consumed": 214.0,
            "billed_amount": 1560.5,
            "expected_amount": 1548.0,
            "audit_status": "overbilled",
            "discrepancy": 12.5,
        }

        audited_bill = recalculate_bill(stored_bill, self.tariff)
        simulator_before_amount = audited_bill["expected_amount"]

        self.assertEqual(simulator_before_amount, 1376.0)
        self.assertEqual(audited_bill["expected_amount"], simulator_before_amount)
        self.assertEqual(audited_bill["audit_status"], "OVERCHARGED")
        self.assertEqual(audited_bill["discrepancy"], 184.5)
        self.assertEqual(stored_bill["expected_amount"], 1548.0)

    def test_save_bill_upserts_duplicate_consumer_month_and_emits_alert(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "wattwise.db"
            payload_path = Path(temp_dir) / "alert_payload.json"
            with patch("src.forecast.ALERT_PAYLOAD_PATH", payload_path):
                save_bill(
                    {
                        "consumer_id": "DEMO-001",
                        "billing_month": "2026-12",
                        "units_consumed": 214,
                        "billed_amount": 1376.0,
                    },
                    self.tariff,
                    db_path=db_path,
                )
                self.assertFalse(payload_path.exists())

                updated = save_bill(
                    {
                        "consumer_id": "DEMO-001",
                        "billing_month": "2026-12",
                        "units_consumed": 214,
                        "billed_amount": 1560.5,
                    },
                    self.tariff,
                    db_path=db_path,
                )

            self.assertEqual(updated["status"], "OVERCHARGED")
            self.assertTrue(payload_path.exists())
            payload = json.loads(payload_path.read_text(encoding="utf-8"))
            self.assertEqual(
                set(payload.keys()),
                {
                    "should_alert",
                    "consumer_id",
                    "billing_month",
                    "billed_amount",
                    "expected_amount",
                    "forecast_units",
                    "next_slab_threshold",
                    "alert_reason",
                },
            )
            self.assertTrue(payload["should_alert"])
            self.assertEqual(payload["consumer_id"], "DEMO-001")
            self.assertEqual(payload["billing_month"], "2026-12")
            self.assertEqual(payload["billed_amount"], 1560.5)
            self.assertEqual(payload["expected_amount"], 1376.0)

            connection = init_database(db_path)
            try:
                rows = connection.execute(
                    "SELECT units_consumed, billed_amount, audit_status FROM bills WHERE consumer_id = 'DEMO-001' AND billing_month = '2026-12'"
                ).fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0], (214.0, 1560.5, "OVERCHARGED"))
            finally:
                connection.close()


class RpaAlertSectionTests(unittest.TestCase):
    def test_renders_payload_and_matching_alert_text(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            payload_path = data_dir / "alert_payload.json"
            sent_alerts_dir = data_dir / "sent_alerts"
            sent_alerts_dir.mkdir()
            payload = {"should_alert": True, "consumer_id": "DEMO-002"}
            payload_path.write_text(json.dumps(payload), encoding="utf-8")
            alert_text = "Rendered DEMO-002 alert"
            (sent_alerts_dir / "alert_DEMO-002.txt").write_text(
                alert_text,
                encoding="utf-8",
            )
            streamlit_mock = MagicMock()
            streamlit_mock.columns.return_value = (MagicMock(), MagicMock())

            with ExitStack() as stack:
                stack.enter_context(
                    patch.object(app_module, "ALERT_PAYLOAD_PATH", payload_path)
                )
                stack.enter_context(
                    patch.object(app_module, "SENT_ALERTS_DIR", sent_alerts_dir)
                )
                stack.enter_context(patch.object(app_module, "st", streamlit_mock))
                app_module.render_rpa_alert_section()

            streamlit_mock.json.assert_called_once_with(payload)
            streamlit_mock.code.assert_called_once_with(
                alert_text,
                language="text",
            )

    def test_missing_payload_and_alert_directory_show_fallback_messages(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            streamlit_mock = MagicMock()
            streamlit_mock.columns.return_value = (MagicMock(), MagicMock())

            with ExitStack() as stack:
                stack.enter_context(
                    patch.object(
                        app_module,
                        "ALERT_PAYLOAD_PATH",
                        data_dir / "alert_payload.json",
                    )
                )
                stack.enter_context(
                    patch.object(
                        app_module,
                        "SENT_ALERTS_DIR",
                        data_dir / "sent_alerts",
                    )
                )
                stack.enter_context(patch.object(app_module, "st", streamlit_mock))
                app_module.render_rpa_alert_section()

            self.assertEqual(streamlit_mock.info.call_count, 2)
            streamlit_mock.json.assert_not_called()
            streamlit_mock.code.assert_not_called()

    def test_malformed_payload_warns_and_renders_available_alert(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            payload_path = data_dir / "alert_payload.json"
            payload_path.write_text("{invalid", encoding="utf-8")
            sent_alerts_dir = data_dir / "sent_alerts"
            sent_alerts_dir.mkdir()
            (sent_alerts_dir / "alert_DEMO-002.txt").write_text(
                "Available fallback alert",
                encoding="utf-8",
            )
            streamlit_mock = MagicMock()
            streamlit_mock.columns.return_value = (MagicMock(), MagicMock())

            with ExitStack() as stack:
                stack.enter_context(
                    patch.object(app_module, "ALERT_PAYLOAD_PATH", payload_path)
                )
                stack.enter_context(
                    patch.object(app_module, "SENT_ALERTS_DIR", sent_alerts_dir)
                )
                stack.enter_context(patch.object(app_module, "st", streamlit_mock))
                app_module.render_rpa_alert_section()

            streamlit_mock.warning.assert_called_once()
            streamlit_mock.json.assert_not_called()
            streamlit_mock.code.assert_called_once_with(
                "Available fallback alert",
                language="text",
            )


class ConsumerIsolationAndDemoHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tariff = {
            "fixed_charge": 50.0,
            "rounding_tolerance": 1.0,
            "slab_warning_buffer_units": 10,
            "slabs": [
                {"min_units": 0, "max_units": 100, "rate_per_unit": 5.0},
                {"min_units": 101, "max_units": 200, "rate_per_unit": 7.0},
                {"min_units": 201, "max_units": 300, "rate_per_unit": 9.0},
                {"min_units": 301, "max_units": 10000, "rate_per_unit": 11.0},
            ],
        }

    def test_add_demo_history_is_idempotent_and_uses_progressive_tariff(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "wattwise.db"
            first_count = app_module.add_demo_history(self.tariff, db_path=db_path)
            second_count = app_module.add_demo_history(self.tariff, db_path=db_path)

            self.assertEqual(first_count, 8)
            self.assertEqual(second_count, 8)

            history = app_module.get_bill_history("DEMO-001", db_path=db_path)
            self.assertEqual(len(history), 8)
            self.assertTrue(any(row["audit_status"] == "OVERCHARGED" for row in history))
            self.assertEqual(history[-1]["units_consumed"], 214.0)
            self.assertEqual(history[-1]["expected_amount"], 1376.0)
            self.assertEqual(history[-1]["billed_amount"], 1560.5)

    def test_get_bill_history_isolates_demo_003_from_demo_001(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "wattwise.db"
            payload_path = Path(temp_dir) / "alert_payload.json"
            app_module.add_demo_history(self.tariff, db_path=db_path)
            with patch("src.forecast.ALERT_PAYLOAD_PATH", payload_path):
                app_module.save_bill(
                    {
                        "consumer_id": "DEMO-003",
                        "billing_month": "2026-12",
                        "units_consumed": 20,
                        "billed_amount": 400.0,
                    },
                    self.tariff,
                    db_path=db_path,
                )

            demo3 = app_module.get_bill_history("DEMO-003", db_path=db_path)
            self.assertEqual(len(demo3), 1)
            self.assertEqual(demo3[0]["units_consumed"], 20.0)
            self.assertEqual(app_module.get_bill_history("DEMO-999", db_path=db_path), [])

    def test_parse_bill_pdf_extracts_fields_from_sample_pdf(self):
        pdf_path = Path("data/processed_bills/bill_dec_2026.pdf")
        with pdf_path.open("rb") as pdf_file:
            parsed = app_module.parse_bill_pdf(pdf_file)

        self.assertEqual(parsed["consumer_id"], "DEMO-001")
        self.assertEqual(parsed["billing_month"], "2026-12")
        self.assertEqual(parsed["units_consumed"], 214.0)
        self.assertEqual(parsed["billed_amount"], 1560.5)
        self.assertTrue(parsed["source_file"].endswith("bill_dec_2026.pdf"))


if __name__ == "__main__":
    unittest.main()
