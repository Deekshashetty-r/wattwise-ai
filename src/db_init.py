"""Initialize the WattWise AI SQLite database and optional demo history."""

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional

try:
    from src.audit import audit_bill
except ImportError:  # Allow running `python src/db_init.py` directly.
    from audit import audit_bill


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "db" / "wattwise.db"
TARIFF_PATH = PROJECT_ROOT / "config" / "tariff_config.json"

DEFAULT_TARIFF: dict[str, Any] = {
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


SCHEMA = """
CREATE TABLE IF NOT EXISTS bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consumer_id TEXT NOT NULL,
    billing_month TEXT NOT NULL,
    units_consumed REAL NOT NULL,
    billed_amount REAL NOT NULL,
    expected_amount REAL NOT NULL,
    audit_status TEXT NOT NULL,
    discrepancy REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (consumer_id, billing_month)
);

CREATE TABLE IF NOT EXISTS forecasts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consumer_id TEXT NOT NULL,
    base_month TEXT NOT NULL,
    target_month TEXT NOT NULL,
    forecast_units REAL NOT NULL,
    next_slab_threshold REAL,
    alert_triggered INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (consumer_id, base_month, target_month)
);

CREATE TABLE IF NOT EXISTS alerts_sent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consumer_id TEXT NOT NULL,
    target_month TEXT NOT NULL,
    slab_threshold REAL NOT NULL,
    sent_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (consumer_id, target_month, slab_threshold)
);
"""


def _ensure_bills_unique_constraint(connection: sqlite3.Connection) -> None:
    """Ensure bills has a unique index on (consumer_id, billing_month) for ON CONFLICT upserts."""
    indexes = connection.execute("PRAGMA index_list('bills')").fetchall()
    for index in indexes:
        if not index[2]:  # index[2] == unique flag
            continue
        columns = [
            row[2]
            for row in connection.execute(f"PRAGMA index_info('{index[1]}')").fetchall()
        ]
        if columns == ["consumer_id", "billing_month"]:
            return

    # Deduplicate legacy rows keeping the latest id before creating unique index.
    connection.execute(
        """
        DELETE FROM bills
        WHERE id NOT IN (
            SELECT MAX(id)
            FROM bills
            GROUP BY consumer_id, billing_month
        )
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_bills_consumer_month
        ON bills (consumer_id, billing_month)
        """
    )


def init_database(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """Create the database and tables, returning an open connection."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path))
    connection.executescript(SCHEMA)
    _ensure_bills_unique_constraint(connection)
    connection.commit()
    return connection


def month_shift(year: int, month: int, offset: int) -> str:
    """Return a YYYY-MM value after shifting from year/month by offset months."""
    index = year * 12 + (month - 1) + offset
    shifted_year, shifted_month_index = divmod(index, 12)
    return f"{shifted_year}-{shifted_month_index + 1:02d}"


def _load_seed_tariff(tariff: Optional[Mapping[str, Any]]) -> Mapping[str, Any]:
    if tariff is not None:
        return tariff
    if TARIFF_PATH.exists():
        with TARIFF_PATH.open("r", encoding="utf-8") as tariff_file:
            return json.load(tariff_file)
    return DEFAULT_TARIFF


def seed_sample_history(
    connection: sqlite3.Connection,
    months: int = 12,
    consumer_id: str = "DEMO-001",
    tariff: Optional[Mapping[str, Any]] = None,
) -> int:
    """Insert or refresh deterministic sample bill history without duplicating rows."""
    if months < 6 or months > 12:
        raise ValueError("months must be between 6 and 12")

    active_tariff = _load_seed_tariff(tariff)
    now = datetime.now()
    units_by_month = (
        118.0,
        126.0,
        135.0,
        142.0,
        151.0,
        160.0,
        168.0,
        179.0,
        187.0,
        196.0,
        205.0,
        214.0,
    )
    inserted = 0

    units_window = units_by_month[-months:]
    for offset in range(-(months - 1), 1):
        billing_month = month_shift(now.year, now.month, offset)
        units = units_window[offset + months - 1]
        base_audit = audit_bill(
            {"units_consumed": units, "billed_amount": 0},
            active_tariff,
        )
        if offset == 0:
            overcharge = 184.5
        elif offset % 3 == 0:
            overcharge = 50.0
        else:
            overcharge = 0.0
        billed_amount = round(base_audit["expected_amount"] + overcharge, 2)
        final_audit = audit_bill(
            {"units_consumed": units, "billed_amount": billed_amount},
            active_tariff,
        )

        cursor = connection.execute(
            """
            INSERT INTO bills (
                consumer_id,
                billing_month,
                units_consumed,
                billed_amount,
                expected_amount,
                audit_status,
                discrepancy
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(consumer_id, billing_month) DO UPDATE SET
                units_consumed = excluded.units_consumed,
                billed_amount = excluded.billed_amount,
                expected_amount = excluded.expected_amount,
                audit_status = excluded.audit_status,
                discrepancy = excluded.discrepancy
            """,
            (
                consumer_id,
                billing_month,
                units,
                billed_amount,
                final_audit["expected_amount"],
                final_audit["status"],
                final_audit["difference"],
            ),
        )
        inserted += cursor.rowcount

    connection.commit()
    return inserted


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize the WattWise AI database.")
    parser.add_argument(
        "--no-seed",
        action="store_true",
        help="Create tables without inserting demo bill history.",
    )
    parser.add_argument(
        "--months",
        type=int,
        default=12,
        choices=range(6, 13),
        help="Number of demo months to seed (6-12).",
    )
    args = parser.parse_args()

    connection = init_database()
    try:
        if args.no_seed:
            print(f"Initialized database at {DB_PATH}")
        else:
            inserted = seed_sample_history(connection, months=args.months)
            print(
                f"Initialized database at {DB_PATH}; "
                f"seeded {inserted} demo bill(s) ({args.months} month history)."
            )
    finally:
        connection.close()


if __name__ == "__main__":
    main()