# WattWise AI Live Demo Checklist

## Pre-Demo Setup

- [ ] Open a terminal at the WattWise AI project root.
- [ ] Install dependencies: `pip install -r requirements.txt`.
- [ ] Initialize the database:
  - [ ] `python src/db_init.py`
  - [ ] Confirm `db/wattwise.db` is created and demo history is available.
- [ ] Start Streamlit:
  - [ ] `python -m streamlit run app.py`
  - [ ] Open the local URL printed by Streamlit.
- [ ] Check `config/tariff_config.json` and confirm fixed charge, slab rates, tolerance, and warning buffer.
- [ ] Check both sample JSON files:
  - [ ] `data/sample_bills/sample_bill_normal.json`
  - [ ] `data/sample_bills/sample_bill_overcharged.json`
- [ ] Load demo history from the Streamlit sidebar once; confirm `DEMO-001` appears in the Consumer selector.
- [ ] Confirm the latest bill, forecast trend, slab chart, and savings simulator are visible.
- [ ] If showing UiPath intake, verify the incoming PDF folder and workflow output paths are reachable.
- [ ] Keep `data/extracted_bill.json` and `data/alert_payload.json` as temporary demo files only; do not store credentials or secrets.

## 3-Minute Live Walkthrough

### 1. Intake — 45 seconds

- [ ] Open the Streamlit sidebar.
- [ ] Upload `sample_bill_normal.json` or enter a short bill manually.
- [ ] Explain that the UiPath step extracts Consumer ID, Billing Month, Units Consumed, and Billed Amount.
- [ ] Click **Audit and save bill** or **Process uploaded JSON**.
- [ ] Point out the saved result and audit status.

### 2. Audit Breakdown — 45 seconds

- [ ] Select `DEMO-001` if needed.
- [ ] Read the latest units, billed amount, expected amount, difference, and `MATCH/MISMATCH` status.
- [ ] Explain the progressive slab waterfall:
  - [ ] Energy is charged one slab at a time.
  - [ ] The fixed charge and any extra charges are added.
  - [ ] The absolute difference is compared with the rounding tolerance.

### 3. Forecast Warning — 45 seconds

- [ ] Point to the forecast point and next-slab threshold line.
- [ ] Explain that the forecast uses the mean of up to the latest 12 monthly usage records.
- [ ] Show whether `forecast_units + warning_buffer >= next_slab_threshold`.
- [ ] If an alert was triggered, explain that a unique SQLite alert key prevents the same consumer/month/slab warning from being sent again.

### 4. Before vs. After Savings Simulator — 45 seconds

- [ ] Enable one or more appliance presets.
- [ ] Adjust the kWh-saving slider.
- [ ] Compare Before units/bill, After units/bill, and estimated monthly savings.
- [ ] Explain that the After result is re-audited through the same tariff configuration.

### Demo Close — 15 seconds

- [ ] Summarize: RPA/JSON intake, Python audit, SQLite history/alert deduplication, forecast warning, and interactive savings guidance.
- [ ] Mention that the implementation is configurable through `config/tariff_config.json`.

## Likely Faculty Viva Questions

### 1. What does WattWise AI do?

It automates electricity bill intake and extraction, recalculates progressive tariff charges, compares billed with expected amounts, forecasts the next month's consumption, and warns before a higher tariff slab is reached. It then provides interactive energy-saving suggestions.

### 2. How does the audit calculation work?

The system divides units consumed across the configured tariff slabs, multiplies each slab portion by that slab's rate, adds the fixed and extra charges, and rounds to two decimal places. It then compares the billed amount with the expected amount using the configured rounding tolerance.

### 3. Why use a rolling baseline instead of a deep learning model?

The project has only small monthly bill histories and limited training data. A rolling mean of the latest up to 12 bills is transparent, fast, easy to justify, and less likely to overfit than deep learning. It can be replaced with a more complex model when much more reliable historical data is available.

### 4. How are duplicate alerts prevented?

SQLite stores sent alerts with a unique key for `consumer_id`, `target_month`, and `slab_threshold`. On each forecast run, `INSERT OR IGNORE` attempts to add the alert only if that exact key is not already present. `alert_sent` is true only when a new row is inserted.

### 5. How does UiPath connect with Python and Streamlit?

UiPath reads the bill PDF, extracts the required fields, and writes them atomically to `data/extracted_bill.json`. Streamlit or the Python pipeline validates the JSON, performs the audit and forecast, and stores the results in SQLite. Forecast warnings can write `data/alert_payload.json`, which UiPath uses with the email template to prepare or send a notification.
