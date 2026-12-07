# WattWise AI — UiPath RPA Workflow

This guide describes the UiPath Studio workflow responsible for PDF bill intake,
field extraction, Python pipeline hand-off, and warning-email delivery.

## 1. Project paths

Run the workflow from the WattWise AI project root. All paths below are relative
to that folder.

| Purpose | Path |
| --- | --- |
| Incoming PDF files | `data/incoming_bills/` |
| Successfully processed PDFs | `data/processed_bills/` |
| Failed PDFs | `data/failed_bills/` |
| UiPath-to-Python JSON | `data/extracted_bill.json` |
| Python-to-UiPath alert JSON | `data/alert_payload.json` |
| Email template | `templates/alert_email.txt` |
| Tariff configuration | `config/tariff_config.json` |
| Streamlit application | `app.py` |

## 2. Workflow overview

1. Watch `data/incoming_bills/` for a newly created PDF.
2. Read the PDF text and extract the four required fields.
3. Build a JSON object and atomically save it as `data/extracted_bill.json`.
4. Start or refresh the Python pipeline through the Streamlit application.
5. Poll for `data/alert_payload.json`.
6. Read the alert template, replace placeholders, and send the warning email.
7. Move the source PDF to `data/processed_bills/`; on validation or extraction
   failure, move it to `data/failed_bills/`.

## 3. Watch for new bill PDFs

Create a workflow with a top-level trigger or scheduled loop:

- In UiPath Modern projects, use **Trigger Scope** with a
  **File Trigger**/**File System Trigger** configured for
  `data/incoming_bills/` and `*.pdf`.
- Alternatively, use **For Each File in Folder** in a Retry Scope or Loop,
  repeating every few seconds. Filter on `*.pdf`.
- Process one PDF at a time and ignore temporary or partially copied files.
  Wait briefly for the file to finish copying before calling **Read PDF Text**.
- Use a Try/Catch around each PDF. Ensure the workflow is not left waiting on a
  file that cannot be processed.

Before processing, create variables for the PDF path, extracted text,
`ConsumerID`, `BillingMonth`, `UnitsConsumed`, `BilledAmount`, and a JSON
`JObject`.

## 4. Extract text and fields

Use **Read PDF Text** for a digital PDF and pass the output to a string variable.
For a scanned or image-only PDF, use UiPath OCR first if OCR activities are
available in the project. OCR support is optional and may require additional
packages.

Normalize the text only as needed for matching, for example normalize Windows
line endings and repeated spaces. Do not remove line breaks because the regular
expressions below use line boundaries.

### Consumer ID

```regex
(?im)^\s*(?:Consumer(?:\s+(?:Number|ID|No\.?))?|CA\s*No\.?)\s*[:#-]\s*(?<consumer_id>[A-Z0-9][A-Z0-9-]*)\s*$
```

Typical input: `Consumer ID: DEMO-001`

### Billing month

```regex
(?im)^\s*(?:Billing\s+Month|Bill\s+Month|Month)\s*[:#-]\s*(?<billing_month>20\d{2}[-/](?:0?[1-9]|1[0-2]))\s*$
```

Typical input: `Billing Month: 2026-11`

Convert the matched slash format to `YYYY-MM` before writing JSON.

### Units consumed

```regex
(?im)^\s*(?:Units\s*(?:Consumed|Used)|Consumption|Energy\s+Consumed)\s*[:#-]\s*(?<units_consumed>\d+(?:\.\d+)?)\s*(?:kWh|units?)?\s*$
```

Typical input: `Units Consumed: 180 kWh`

Convert the matched value to a JSON number, not a quoted string.

### Billed amount

```regex
(?im)^\s*(?:(?:Total\s+)?(?:Billed?\s+)?(?:Amount|Bill\s+Amount|Total\s+Amount)|Amount\s+Payable)\s*[:#-]\s*(?:INR|Rs\.?|₹)?\s*(?<billed_amount>\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*$
```

Typical input: `Amount Payable: INR 1,240.00`

Remove commas and currency symbols before converting the value to a decimal JSON
number.

For each regex, use a match named group and check that exactly one match
succeeded. Trim surrounding whitespace and report the PDF path in validation
error messages. Reject negative values and non-numeric results.

## 5. Save the extracted bill JSON

Create a JSON object containing the four extracted fields:

```json
{
  "consumer_id": "DEMO-001",
  "billing_month": "2026-11",
  "units_consumed": 180,
  "billed_amount": 1240.0,
  "source_file": "bill_nov_2026.pdf"
}
```

Serialize it and write it to `data/extracted_bill.json` using UTF-8 encoding.
Prefer writing to a temporary file and moving/renaming it to the final path so
the Python application never reads a partially written file.

The Streamlit application validates this shape, saves the bill in SQLite, runs
the tariff audit in `src/audit.py`, and runs the forecast in
`src/forecast.py`. The application loads `config/tariff_config.json`.

## 6. Trigger the Python audit and forecast pipeline

Start the dashboard once in a separate process:

```powershell
python -m streamlit run app.py
```

After UiPath writes `data/extracted_bill.json`, refresh or open the Streamlit
dashboard and select **Process data/extracted_bill.json** in the sidebar. This
calls the existing audit and database pipeline. On forecast/dashboard processing,
`src/forecast.py` creates `data/alert_payload.json` only when the configured
slab-warning condition is triggered.

For a fully unattended workflow, replace the manual dashboard step with an
implemented UiPath **Invoke Python Method**/Python script call or an existing
project CLI that imports `save_bill` and `forecast_and_check_alert`. Do not call
a new Python entry point unless it is added to the project. The hand-off contract
remains the `data/extracted_bill.json` file.

After processing, verify the dashboard result or database row and move the PDF
to `data/processed_bills/`. If audit/forecast processing fails, move the PDF to
`data/failed_bills/` and write a log entry.

## 7. Check and send the alert email

In a separate trigger scope or retry loop, check whether
`data/alert_payload.json` exists and that the file has finished copying.

1. Read the JSON as an object.
2. Read `templates/alert_email.txt` as text.
3. Replace the placeholders:
   - `{billing_month}`
   - `{consumer_id}`
   - `{audit_status}`
   - `{forecast_units}`
   - `{next_slab_threshold}`
   - `{savings_tips}`
4. Extract `Subject:` from the first line for the email subject.
5. Send the remaining text as the email body using the configured SMTP
   account and recipient.
6. Archive or delete the payload after confirmed successful delivery.

Keep credentials outside the workflow using UiPath Orchestrator Assets or
Windows Credential Manager. Do not save passwords or SMTP secrets in the project.

## 8. Test cases

The sample JSON files in `data/sample_bills/` can be uploaded through the
Streamlit sidebar or used to verify the workflow JSON format:

- `sample_bill_normal.json`: standard consumer sample.
- `sample_bill_overcharged.json`: high-usage and high-billed-amount test case.

For a PDF test, place a matching PDF in `data/incoming_bills/`, then confirm:

- the PDF is moved to `data/processed_bills/`;
- `data/extracted_bill.json` contains valid JSON;
- `units_consumed` and `billed_amount` are JSON numbers;
- the dashboard shows the audit status;
- an alert is created only when the forecast rule triggers; and
- the alert email placeholders are all resolved.
