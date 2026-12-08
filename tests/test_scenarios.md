# WattWise AI Test Scenarios

## Test Case Table

| Test ID | Scenario | Sample Input | Expected Result | Status |
| --- | --- | --- | --- | --- |
| TC-01 | Normal bill matching expected slab charges (MATCH) | Default tariff: fixed charge `₹50`, 100 kWh at `₹5/unit`, and 50 kWh at `₹7/unit`; units = `150 kWh`, billed amount = `₹900.00`, rounding tolerance = `₹1.00` | Progressive charge calculation returns `₹900.00` expected, `₹0.00` difference, and status `MATCH`. | Passed |
| TC-02 | Overbilled invoice exceeding rounding tolerance (MISMATCH) | Default tariff; units = `100 kWh`, billed amount = `₹552.00`; expected amount = `₹550.00`, tolerance = `₹1.00` | Difference = `₹2.00`, which exceeds tolerance; status is `MISMATCH`. | Passed |
| TC-03 | Minor rounding difference within tolerance (MATCH) | Default tariff; units = `100 kWh`, billed amount = `₹550.50`; expected amount = `₹550.00`, tolerance = `₹1.00` | Absolute difference = `₹0.50`, which is within tolerance; status is `MATCH`. | Passed |
| TC-04 | Forecast approaching or crossing the next tariff slab | Consumer has six monthly values: `90, 92, 94, 96, 98, 100` kWh; next slab starts at `101 kWh`; warning buffer = `10 kWh` | Mean forecast is `95.00 kWh`; `95 + 10 >= 101`, so a slab warning is triggered and an alert payload is created for the target month. | Passed |
| TC-05 | Duplicate alert prevention for the same consumer and target month | Run the TC-04 forecast for `consumer-1` twice for target month `2025-07` and threshold `101 kWh` | First run sets `alert_sent = true` and creates one alert row/payload. Second run sets `alert_sent = false` and no duplicate alert row or payload is created. | Passed |
| TC-06 | Missing or unreadable field in incoming PDF | PDF text missing `Billed Amount`, or unreadable OCR text for one or more required fields: Consumer ID, Billing Month, Units Consumed, and Billed Amount | Extraction and validation report the missing/unreadable field, no bill JSON or database row is saved, and the source PDF is moved to `data/failed_bills/`. | Ready for UAT |

## Execution Checklist

- [ ] Start from a clean test database or clearly document existing demo data.
- [ ] Verify the active tariff file: `config/tariff_config.json`.
- [ ] Run TC-01 and confirm progressive slab charges and `MATCH`.
- [ ] Run TC-02 and confirm an overbilled amount beyond tolerance is `MISMATCH`.
- [ ] Run TC-03 and confirm a difference at or below tolerance is `MATCH`.
- [ ] Run TC-04 and confirm warning alert generation.
- [ ] Run TC-05 twice and confirm duplicate prevention.
- [ ] Run TC-06 with a missing-field PDF and confirm safe failure routing.
- [ ] Record the actual result, tester name, date, and evidence in the evaluation log.

## Status Meaning

- **Passed:** The behavior is implemented and covered by a repeatable project test or verified calculation.
- **Ready for UAT:** The scenario requires live PDF/OCR or external UiPath environment verification and is ready for faculty/user acceptance testing.
