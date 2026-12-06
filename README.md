# wattwise-ai
WattWise AI automates electricity bill verification, consumption forecasting, early slab-crossing warnings, and savings simulation by connecting UiPath RPA, Python (Pandas &amp; Scikit-Learn), SQLite/JSON, and Streamlit.

#Recommended Folder Structure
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
│   └── wattwise.db          # (keep local or seed via script; avoid committing live runtime junk)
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
    └── README_uipath.md     # + exported workflow/notes
