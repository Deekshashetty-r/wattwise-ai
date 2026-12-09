"""Consumer-isolated linear regression forecasting and alert payload generation."""

import json
import math
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union


PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALERT_PAYLOAD_PATH = PROJECT_ROOT / "data" / "alert_payload.json"


def _parse_month_index(month: str) -> int:
    try:
        base = datetime.strptime(month, "%Y-%m")
    except (TypeError, ValueError):
        raise ValueError(f"Invalid billing_month {month!r}; expected YYYY-MM") from None
    return base.year * 12 + (base.month - 1)


def _next_month(month: str) -> str:
    index = _parse_month_index(month) + 1
    year, month_zero = divmod(index, 12)
    return f"{year:04d}-{month_zero + 1:02d}"


def _json_number(value: float) -> Union[int, float]:
    rounded = round(float(value), 2)
    return int(rounded) if rounded.is_integer() else rounded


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
            json.dump(payload, temp_file, indent=2, ensure_ascii=False)
            temp_file.write("\n")
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(str(temp_path), str(path))
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


def _linear_regression_forecast(month_indices: Sequence[int], units: Sequence[float]) -> float:
    if len(units) == 1:
        return round(float(units[0]), 2)

    n = len(month_indices)
    x_mean = sum(month_indices) / n
    y_mean = sum(units) / n
    denom = sum((x - x_mean) ** 2 for x in month_indices)
    if denom == 0:
        return round(float(units[-1]), 2)

    slope = sum((x - x_mean) * (y - y_mean) for x, y in zip(month_indices, units)) / denom
    intercept = y_mean - slope * x_mean
    next_x = month_indices[-1] + 1
    return round(max(0.0, intercept + slope * next_x), 2)


def _evaluate_slab_risk(
    slabs: Sequence[Mapping[str, Any]],
    latest_units: float,
    forecast_units: float,
    buffer_units: float,
) -> Tuple[Optional[float], bool]:
    parsed_slabs: List[Tuple[float, Optional[float]]] = []
    for slab in slabs:
        if not isinstance(slab, Mapping) or "min_units" not in slab:
            raise ValueError("each slab must define min_units")
        slab_min = float(slab["min_units"])
        if not math.isfinite(slab_min):
            raise ValueError("slab min_units must be finite")
        max_raw = slab.get("max_units")
        slab_max = None if max_raw is None else float(max_raw)
        if slab_max is not None and not math.isfinite(slab_max):
            raise ValueError("slab max_units must be finite")
        parsed_slabs.append((slab_min, slab_max))

    parsed_slabs.sort(key=lambda item: item[0])
    if len(parsed_slabs) < 2:
        return None, False

    boundaries: List[float] = []
    for index in range(len(parsed_slabs) - 1):
        current_max = parsed_slabs[index][1]
        next_min = parsed_slabs[index + 1][0]
        boundaries.append(current_max if current_max is not None else next_min)

    def _slab_index(value: float) -> int:
        return sum(1 for boundary in boundaries if value > boundary)

    latest_index = _slab_index(latest_units)
    forecast_index = _slab_index(forecast_units)

    if forecast_index == len(boundaries):
        return boundaries[-1], True
    if forecast_index > latest_index:
        return boundaries[forecast_index - 1], True

    next_threshold = boundaries[forecast_index]
    return next_threshold, forecast_units + buffer_units >= next_threshold


def _build_alert_reason(
    is_overcharged: bool,
    billed_amount: float,
    expected_amount: float,
    forecast_slab_risk: bool,
    latest_units: float,
    forecast_units: float,
    threshold: Optional[float],
) -> str:
    overcharge = round(billed_amount - expected_amount, 2)
    threshold_label = (
        str(_json_number(threshold)) if threshold is not None else ""
    )

    if forecast_slab_risk and threshold is not None:
        if forecast_units > threshold:
            slab_phrase = (
                f"projected to stay in the >{threshold_label} unit slab"
                if latest_units > threshold
                else f"projected to cross into the >{threshold_label} unit slab"
            )
        else:
            slab_phrase = f"projected to approach the >{threshold_label} unit slab"
    else:
        slab_phrase = ""

    if is_overcharged and slab_phrase:
        return f"Overcharged by ₹{overcharge:.2f} and {slab_phrase}."
    if is_overcharged:
        return (
            f"Overcharged by ₹{overcharge:.2f} "
            f"(billed ₹{billed_amount:.2f} vs expected ₹{expected_amount:.2f})."
        )
    if slab_phrase:
        return f"Forecast {forecast_units:g} units is {slab_phrase}."
    return ""


def forecast_and_check_alert(
    consumer_id: str,
    db_path: str,
    tariff_config: Mapping[str, Any],
    *,
    write_payload_on_duplicate: bool = False,
) -> Dict[str, Any]:
    """Forecast next month's usage via consumer-isolated linear regression and emit alerts.

    Queries strictly by ``WHERE consumer_id = ? ORDER BY billing_month ASC`` over up
    to the latest 12 monthly bills. Writes ``data/alert_payload.json`` whenever
    ``audit_status == "OVERCHARGED"`` or ``forecast_slab_risk == True``.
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
            SELECT billing_month, units_consumed, billed_amount, expected_amount, audit_status
            FROM bills
            WHERE consumer_id = ?
            ORDER BY billing_month ASC
            """,
            (consumer_id,),
        ).fetchall()
        if not records:
            raise ValueError(f"No bill history found for consumer {consumer_id!r}")

        records = records[-12:]
        month_indices: List[int] = []
        monthly_units: List[float] = []
        for billing_month, units_consumed, _, _, _ in records:
            month_indices.append(_parse_month_index(billing_month))
            units = float(units_consumed)
            if not math.isfinite(units) or units < 0:
                raise ValueError("bill history contains invalid units_consumed")
            monthly_units.append(units)

        latest_month, latest_units_raw, latest_billed, latest_expected, latest_status = records[-1]
        latest_units = float(latest_units_raw)
        billed_amount = round(float(latest_billed), 2)
        expected_amount = round(float(latest_expected), 2)
        audit_status = str(latest_status)

        target_month = _next_month(latest_month)
        forecast_units = _linear_regression_forecast(month_indices, monthly_units)
        threshold, forecast_slab_risk = _evaluate_slab_risk(
            slabs, latest_units, forecast_units, buffer_units
        )

        connection.execute(
            """
            INSERT INTO forecasts (
                consumer_id, base_month, target_month, forecast_units,
                next_slab_threshold, alert_triggered
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(consumer_id, base_month, target_month) DO UPDATE SET
                forecast_units = excluded.forecast_units,
                next_slab_threshold = excluded.next_slab_threshold,
                alert_triggered = excluded.alert_triggered
            """,
            (
                consumer_id,
                latest_month,
                target_month,
                forecast_units,
                threshold,
                int(forecast_slab_risk),
            ),
        )

        is_overcharged = audit_status == "OVERCHARGED"
        should_alert = is_overcharged or forecast_slab_risk
        alert_reason = _build_alert_reason(
            is_overcharged=is_overcharged,
            billed_amount=billed_amount,
            expected_amount=expected_amount,
            forecast_slab_risk=forecast_slab_risk,
            latest_units=latest_units,
            forecast_units=forecast_units,
            threshold=threshold,
        )

        alert_sent = False
        if forecast_slab_risk and threshold is not None:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO alerts_sent (
                    consumer_id, target_month, slab_threshold
                ) VALUES (?, ?, ?)
                """,
                (consumer_id, target_month, threshold),
            )
            alert_sent = cursor.rowcount == 1

        payload_path = None
        if should_alert and (is_overcharged or alert_sent or write_payload_on_duplicate):
            payload = {
                "should_alert": True,
                "consumer_id": consumer_id,
                "billing_month": latest_month,
                "billed_amount": billed_amount,
                "expected_amount": expected_amount,
                "forecast_units": _json_number(forecast_units),
                "next_slab_threshold": _json_number(threshold) if threshold is not None else None,
                "alert_reason": alert_reason,
            }
            _write_payload(payload, ALERT_PAYLOAD_PATH)
            payload_path = str(ALERT_PAYLOAD_PATH)

        connection.commit()
        return {
            "consumer_id": consumer_id,
            "base_month": latest_month,
            "target_month": target_month,
            "forecast_units": forecast_units,
            "next_slab_threshold": threshold,
            "forecast_slab_risk": forecast_slab_risk,
            "audit_status": audit_status,
            "should_alert": should_alert,
            "alert_reason": alert_reason,
            "alert_triggered": forecast_slab_risk,
            "alert_sent": alert_sent,
            "alert_payload_path": payload_path,
        }
    finally:
        connection.close()
