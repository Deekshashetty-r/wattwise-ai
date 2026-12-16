# WattWise AI

**Automated Electricity Bill Auditing and Early-Warning System using RPA and Machine Learning**

WattWise AI detects incoming electricity bill PDFs using **UiPath RPA**, extracts key billing fields, audits the billed amount against configurable tariff slabs in **Python**, forecasts next month's consumption using past bills, sends early-warning email alerts before a costlier slab is crossed, and displays insights with a **"Before vs. After"** savings simulator in **Streamlit**.

---

## Features
- **Automated PDF Ingestion:** Watches an input folder via UiPath Studio and extracts Consumer ID, Billing Month, Units Consumed, and Billed Amount.
- **Configurable Bill Audit:** Recalculates expected charges using an editable JSON tariff configuration file (state/board-agnostic) and flags discrepancies.
- **Early-Warning Forecast:** Uses a lightweight regression/baseline model on past monthly bills stored in SQLite to warn users before crossing into a higher rate slab.
- **Automated Email Alerts:** Sends proactive email notifications via UiPath when a slab-crossing risk or billing mismatch is detected.
- **Interactive Dashboard:** Displays bill summaries, slab breakdowns, consumption trends, and a "Before vs. After" savings simulator built with Streamlit and Plotly.

---

## Folder Structure

```text
wattwise-ai/
├── .gitignore
├── README.md
├── DEMO_CHECKLIST.md
├── requirements.txt
├── config/
│   └── tariff_config.json
├── data/
│   ├── incoming_bills/
│   ├── processed_bills/
│   ├── failed_bills/
│   └── sample_bills/
├── db/
│   └── wattwise.db
├── src/
│   ├── audit.py
│   ├── forecast.py
│   ├── simulator_presets.py
│   └── db_init.py
├── templates/
│   └── alert_email.txt
├── tests/
│   └── test_scenarios.md
└── uipath/
    └── README_uipath.md
```
## Architecture Diagram
```mermaid
flowchart TD
    subgraph Intake["1. Bill Intake Layer"]
        PDF["PDF Bill in data/incoming_bills/"] --> UIPATH["UiPath (Main.xaml)"]
        UIPATH --> PROC["data/processed_bills/"]
        UIPATH --> EXTJSON["data/extracted_bill.json"]
        WEB["Streamlit Sidebar (app.py)"] -->|"Direct .pdf (pypdf) / .json / Manual"| PAYLOAD["Normalized Bill Data"]
        EXTJSON --> PAYLOAD
    end

    subgraph Core["2. Storage & Audit Engine"]
        CFG["config/tariff_config.json"] --> AUDIT["Python Audit Engine (src/audit.py)"]
        PAYLOAD --> AUDIT
        AUDIT --> DB[("SQLite: db/wattwise.db<br/>Upsert by consumer_id + billing_month")]
    end

    subgraph Intel["3. Forecast, Alerts & Simulation"]
        DB -->|"Chronological History"| FC["Linear Regression Forecast<br/>(Scikit-Learn / src/forecast.py)"]
        CFG --> FC
        FC -->|"Forecast kWh + Projected ₹ + Slab Risk"| UI["Streamlit Dashboard (app.py)"]
        FC -->|"Overcharge / Slab Alert"| ALERTJSON["data/alert_payload.json"]
        ALERTJSON -->|"UiPath Alert Rendering"| SENT["data/sent_alerts/"]
        UI --> SIM["Savings Simulator<br/>(Unit Cuts -> New ₹ & Savings)"]
    end
```

## Screenshots of the output 
<img width="1917" height="907" alt="image" src="https://github.com/user-attachments/assets/917fa845-6307-4f60-9ee0-94527ab60cfb" />
<img width="1916" height="876" alt="image" src="https://github.com/user-attachments/assets/8667e1f3-c402-41d7-8bc7-ae59deef0162" />

---

## Quick Start

1. **Clone the repository**
   ```bash
   git clone [https://github.com/Deekshashetty-r/wattwise-ai.git](https://github.com/Deekshashetty-r/wattwise-ai.git)
   cd wattwise-ai
   ```

2. **Install Python dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Initialize the local SQLite database**
   ```bash
   python src/db_init.py
   ```

4. **Run the Streamlit dashboard**
   ```bash
   streamlit run app.py
   ```

---

## Team Members
| Name | USN |
| :--- | :--- |
| Daksh R Suvarna | 4SO24CB015 |
| Danica Pereira | 4SO24CB016 |
| Deeksha | 4SO24CB017 |
| Dhanush A | 4SO24CB018 |
| Dhiya VM | 4SO24CB019 |
