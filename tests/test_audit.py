import unittest

from src.audit import audit_bill


class AuditBillTests(unittest.TestCase):
    def setUp(self):
        self.tariff = {
            "fixed_charge": 50.0,
            "rounding_tolerance": 1.0,
            "slabs": [
                {"min_units": 0, "max_units": 100, "rate_per_unit": 5.0},
                {"min_units": 101, "max_units": 200, "rate_per_unit": 7.0},
                {"min_units": 201, "max_units": None, "rate_per_unit": 9.0},
            ],
        }

    def test_computes_progressive_charges(self):
        result = audit_bill(
            {"units_consumed": 150, "billed_amount": 900},
            self.tariff,
        )

        self.assertEqual(result, {
            "status": "MATCH",
            "expected_amount": 900.0,
            "difference": 0.0,
        })

    def test_applies_optional_charges_and_rounding_tolerance(self):
        self.tariff["extra_charges"] = {"tax": 10, "adjustment": 2.5}
        result = audit_bill(
            {"units_consumed": 100, "billed_amount": 562.5},
            self.tariff,
        )

        self.assertEqual(result["expected_amount"], 562.5)
        self.assertEqual(result["difference"], 0.0)
        self.assertEqual(result["status"], "MATCH")

    def test_marks_overcharge_above_tolerance_as_overcharged(self):
        result = audit_bill(
            {"units_consumed": 100, "billed_amount": 552},
            self.tariff,
        )

        self.assertEqual(result["status"], "OVERCHARGED")
        self.assertEqual(result["expected_amount"], 550.0)
        self.assertEqual(result["difference"], 2.0)

    def test_marks_undercharge_below_tolerance_as_undercharged(self):
        result = audit_bill(
            {"units_consumed": 100, "billed_amount": 540},
            self.tariff,
        )

        self.assertEqual(result["status"], "UNDERCHARGED")
        self.assertEqual(result["expected_amount"], 550.0)
        self.assertEqual(result["difference"], -10.0)


if __name__ == "__main__":
    unittest.main()
