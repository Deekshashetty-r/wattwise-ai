"""Baseline monthly consumption forecasting and deduplicated slab alerts."""

import json
import math
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Mapping, Optional


PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALERT_PAYLOAD_PATH = PROJECT_ROOT / "data" / "alert_payload.json"


def _next_month(month: str) -> str:
    try:
        base = datetime.strptime(month, "%Y-%m")
    except (TypeError, ValueError):
        raise ValueError(f"Invalid billing_month {month!r}; expected YYYY-MM") from None
    year = base.year + (1 if base.month == 12 else 0)
    next_month = 1 if base.month == 12 else base.month + 1
    return f"{year:04d}-{next_month:02d}"


def _write_payload(payload: Mapping[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(path.parent),
            prefix=".alert_payload-",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
            json.dump(payload, temp_file, indent=2)
            temp_file.write("\n")
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(str(temp_path), str(path))
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


def forecast_and_check_alert(
    consumer_id: str,
    db_path: str,
    tariff_config: Mapping[str, Any],
) -> Dict[str, Any]:
    """Forecast the next month's usage and create a payload for a new warning.

    The baseline is the mean of up to the latest 12 monthly bills. The returned
    ``alert_triggered`` indicates the buffer condition; ``alert_sent`` is true
    only when this call records a new consumer/month/slab alert and writes its
    payload.
    """
    if not isinstance(consumer_id, str) or not consumer_id.strip():
        raise ValueError("consumer_id must be a non-empty string")

    try:
        buffer_units = float(tariff_config["slab_warning_buffer_units"])
        slabs = tariff_config["slabs"]
    except KeyError as error:
        raise ValueError(f"Missing tariff config field: {error.args[0]}") from None
    if not math.isfinite(buffer_units) or buffer_units < 0:
        raise ValueError("slab_warning_buffer_units must be a finite non-negative number")
    if not isinstance(slabs, list) or not slabs:
        raise ValueError("slabs must be a non-empty list")

    connection = sqlite3.connect(str(db_path), timeout=30)
    try:
        connection.execute("BEGIN IMMEDIATE")
        records = connection.execute(
            """
            SELECT billing_month, units_consumed, audit_status
            FROM bills
            WHERE consumer_id = ?
            ORDER BY billing_month DESC
            LIMIT 12
            """,
            (consumer_id,),
        ).fetchall()
        if not records:
            raise ValueError(f"No bill history found for consumer {consumer_id!r}")

        monthly_units = []
        for billing_month, units_consumed, _ in records:
            units = float(units_consumed)
            if not math.isfinite(units) or units < 0:
                raise ValueError("bill history contains invalid units_consumed")
            monthly_units.append(units)

        latest_month = records[0][0]
        target_month = _next_month(latest_month)
        forecast_units = round(sum(monthly_units) / len(monthly_units), 2)

        threshold = None
        for slab in slabs:
            if not isinstance(slab, Mapping) or "min_units" not in slab:
                raise ValueError("each slab must define min_units")
            slab_min = float(slab["min_units"])
            if not math.isfinite(slab_min):
                raise ValueError("slab min_units must be finite")
            if slab_min > forecast_units:
                threshold = slab_min
                break

        alert_triggered = (
            threshold is not None
            and forecast_units + buffer_units >= threshold
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO forecasts (
                consumer_id, base_month, target_month, forecast_units,
                next_slab_threshold, alert_triggered
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                consumer_id,
                latest_month,
                target_month,
                forecast_units,
                threshold,
                int(alert_triggered),
            ),
        )
        connection.execute(
            """
            UPDATE forecasts
            SET forecast_units = ?, next_slab_threshold = ?, alert_triggered = ?
            WHERE consumer_id = ? AND base_month = ? AND target_month = ?
            """,
            (
                forecast_units,
                threshold,
                int(alert_triggered),
                consumer_id,
                latest_month,
                target_month,
            ),
        )

        alert_sent = False
        payload_path = None
        if alert_triggered:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO alerts_sent (
                    consumer_id, target_month, slab_threshold
                ) VALUES (?, ?, ?)
                """,
                (consumer_id, target_month, threshold),
            )
            if cursor.rowcount == 1:
                payload = {
                    "consumer_id": consumer_id,
                    "billing_month": target_month,
                    "target_month": target_month,
                    "audit_status": records[0][2],
                    "forecast_units": forecast_units,
                    "next_slab_threshold": threshold,
                    "savings_tips": (
                        "Reduce air-conditioner use, run full laundry loads, "
                        "and switch off unused devices."
                    ),
                }
                _write_payload(payload, ALERT_PAYLOAD_PATH)
                alert_sent = True
                payload_path = str(ALERT_PAYLOAD_PATH)

        connection.commit()
        return {
            "consumer_id": consumer_id,
            "base_month": latest_month,
            "target_month": target_month,
            "forecast_units": forecast_units,
            "next_slab_threshold": threshold,
            "alert_triggered": alert_triggered,
            "alert_sent": alert_sent,
            "alert_payload_path": payload_path,
        }
    finally:
        connection.close()