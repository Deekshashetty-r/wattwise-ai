import unittest

from app import recalculate_bill


class RecalculateBillTests(unittest.TestCase):
    def test_recalculates_stale_expected_amount_using_progressive_tariff(self):
        tariff = {
            "fixed_charge": 50.0,
            "rounding_tolerance": 1.0,
            "slabs": [
                {"min_units": 0, "max_units": 100, "rate_per_unit": 5.0},
                {"min_units": 101, "max_units": 200, "rate_per_unit": 7.0},
                {"min_units": 201, "max_units": 300, "rate_per_unit": 9.0},
                {"min_units": 301, "max_units": 10000, "rate_per_unit": 11.0},
            ],
        }
        stored_bill = {
            "units_consumed": 214.0,
            "billed_amount": 1560.5,
            "expected_amount": 1548.0,
            "audit_status": "overbilled",
            "discrepancy": 12.5,
        }

        audited_bill = recalculate_bill(stored_bill, tariff)
        simulator_before_amount = audited_bill["expected_amount"]

        self.assertEqual(simulator_before_amount, 1376.0)
        self.assertEqual(audited_bill["expected_amount"], simulator_before_amount)
        self.assertEqual(audited_bill["audit_status"], "MISMATCH")
        self.assertEqual(audited_bill["discrepancy"], 184.5)
        self.assertEqual(stored_bill["expected_amount"], 1548.0)


if __name__ == "__main__":
    unittest.main()
