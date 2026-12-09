"""Streamlit dashboard for WattWise AI bill auditing and savings simulation."""

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from src.audit import audit_bill
from src.db_init import DB_PATH, init_database, seed_sample_history
from src.forecast import forecast_and_check_alert
from src.simulator_presets import APPLIANCE_PRESETS


PROJECT_ROOT = Path(__file__).resolve().parent
TARIFF_PATH = PROJECT_ROOT / "config" / "tariff_config.json"
EXTRACTED_BILL_PATH = PROJECT_ROOT / "data" / "extracted_bill.json"
ALERT_PAYLOAD_PATH = PROJECT_ROOT / "data" / "alert_payload.json"
SENT_ALERTS_DIR = PROJECT_ROOT / "data" / "sent_alerts"


def load_tariff() -> Dict[str, Any]:
    with TARIFF_PATH.open("r", encoding="utf-8") as tariff_file:
        return json.load(tariff_file)


def parse_bill_pdf(uploaded_file: Any) -> Dict[str, Any]:
    reader = PdfReader(uploaded_file)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)

    cid = re.search(r"Consumer ID\s*[:\-]\s*([A-Za-z0-9\-]+)", text, re.I)
    month = re.search(r"Billing Month\s*[:\-]\s*(\d{4}-\d{2})", text, re.I)
    units = re.search(r"Units Consumed\s*[:\-]\s*([0-9]+(?:\.[0-9]+)?)", text, re.I)
    amount = re.search(
        r"Billed Amount\s*[:\-]\s*(?:₹|INR|Rs\.?)?\s*([0-9,]+(?:\.[0-9]+)?)",
        text,
        re.I,
    )

    if not (cid and month and units and amount):
        raise ValueError(
            "Could not find Consumer ID, Billing Month, Units Consumed, "
            "and Billed Amount in PDF."
        )

    return {
        "consumer_id": cid.group(1).strip(),
        "billing_month": month.group(1).strip(),
        "units_consumed": float(units.group(1)),
        "billed_amount": float(amount.group(1).replace(",", "")),
        "source_file": getattr(uploaded_file, "name", "uploaded.pdf"),
    }


def load_bill_data(raw_data: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw_data, Mapping):
        raise ValueError("Bill JSON must contain a JSON object")
    required = ("consumer_id", "billing_month", "units_consumed", "billed_amount")
    missing = [key for key in required if key not in raw_data]
    if missing:
        raise ValueError(f"Bill data is missing: {', '.join(missing)}")

    consumer_id = str(raw_data["consumer_id"]).strip()
    if not consumer_id:
        raise ValueError("consumer_id cannot be empty")
    try:
        billing_month = datetime.strptime(
            str(raw_data["billing_month"]),
            "%Y-%m",
        ).strftime("%Y-%m")
    except ValueError:
        raise ValueError("billing_month must use YYYY-MM format") from None

    return {
        "consumer_id": consumer_id,
        "billing_month": billing_month,
        "units_consumed": raw_data["units_consumed"],
        "billed_amount": raw_data["billed_amount"],
    }


def save_bill(
    bill_data: Mapping[str, Any],
    tariff: Mapping[str, Any],
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    result = audit_bill(bill_data, tariff)
    discrepancy = result["difference"]
    connection = init_database(db_path)
    try:
        connection.execute(
            """
            INSERT INTO bills (
                consumer_id, billing_month, units_consumed, billed_amount,
                expected_amount, audit_status, discrepancy
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(consumer_id, billing_month) DO UPDATE SET
                units_consumed = excluded.units_consumed,
                billed_amount = excluded.billed_amount,
                expected_amount = excluded.expected_amount,
                audit_status = excluded.audit_status,
                discrepancy = excluded.discrepancy
            """,
            (
                bill_data["consumer_id"],
                bill_data["billing_month"],
                float(bill_data["units_consumed"]),
                float(bill_data["billed_amount"]),
                result["expected_amount"],
                result["status"],
                discrepancy,
            ),
        )
        connection.commit()
    finally:
        connection.close()

    forecast = forecast_and_check_alert(
        bill_data["consumer_id"],
        str(db_path),
        tariff,
        write_payload_on_duplicate=True,
    )
    return {**result, "forecast": forecast}


def add_demo_history(tariff: Mapping[str, Any], db_path: Path = DB_PATH) -> int:
    connection = init_database(db_path)
    try:
        return seed_sample_history(
            connection,
            months=8,
            consumer_id="DEMO-001",
            tariff=tariff,
        )
    finally:
        connection.close()


def get_consumers(db_path: Path = DB_PATH) -> List[str]:
    connection = init_database(db_path)
    try:
        return [
            row[0]
            for row in connection.execute(
                "SELECT DISTINCT consumer_id FROM bills ORDER BY consumer_id"
            ).fetchall()
        ]
    finally:
        connection.close()


def get_bill_history(consumer_id: str, db_path: Path = DB_PATH) -> List[Dict[str, Any]]:
    connection = sqlite3.connect(str(db_path))
    try:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT billing_month, units_consumed, billed_amount,
                   expected_amount, audit_status, discrepancy
            FROM bills
            WHERE consumer_id = ?
            ORDER BY billing_month ASC
            """,
            (consumer_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def recalculate_bill(
    bill: Mapping[str, Any],
    tariff: Mapping[str, Any],
) -> Dict[str, Any]:
    """Re-audit stored bill amounts against the currently configured tariff."""
    audit = audit_bill(
        {
            "units_consumed": bill["units_consumed"],
            "billed_amount": bill["billed_amount"],
        },
        tariff,
    )
    return {
        **bill,
        "expected_amount": audit["expected_amount"],
        "audit_status": audit["status"],
        "discrepancy": audit["difference"],
    }


def slab_breakdown(
    units: float,
    tariff: Mapping[str, Any],
) -> Tuple[List[str], List[float]]:
    names: List[str] = []
    costs: List[float] = []
    previous_max = 0.0
    for index, slab in enumerate(tariff["slabs"]):
        max_units = slab["max_units"]
        if max_units is None:
            units_in_slab = max(0.0, units - previous_max)
        else:
            units_in_slab = max(0.0, min(units, float(max_units)) - previous_max)
        cost = units_in_slab * float(slab["rate_per_unit"])
        names.append(
            f"Slab {index + 1}: {units_in_slab:g} kWh "
            f"× {slab['rate_per_unit']}/unit"
        )
        costs.append(round(cost, 2))
        if max_units is not None:
            previous_max = float(max_units)

    names.append("Fixed charge")
    costs.append(float(tariff.get("fixed_charge", 0)))
    extra_charges = tariff.get("extra_charges")
    if isinstance(extra_charges, Mapping):
        for name, amount in extra_charges.items():
            names.append(str(name))
            costs.append(float(amount))
    elif extra_charges is not None:
        names.append("Extra charges")
        costs.append(float(extra_charges))

    return names, costs


def format_amount(amount: Optional[float], currency: str) -> str:
    if amount is None:
        return "—"
    symbol = "₹" if currency == "INR" else f"{currency} "
    return f"{symbol}{amount:,.2f}"


def render_rpa_alert_section() -> None:
    st.divider()
    st.subheader("RPA Alert Payload & Rendered Alert Notice")

    col_json, col_txt = st.columns(2)
    payload_data: Any = None
    payload_loaded = False

    with col_json:
        st.caption("`data/alert_payload.json`")
        if not ALERT_PAYLOAD_PATH.exists():
            st.info("No `alert_payload.json` found yet.")
        else:
            try:
                payload_data = json.loads(
                    ALERT_PAYLOAD_PATH.read_text(encoding="utf-8")
                )
            except json.JSONDecodeError as error:
                st.warning(f"Could not parse alert_payload.json: {error}")
            except OSError as error:
                st.warning(f"Could not read alert_payload.json: {error}")
            except UnicodeError as error:
                st.warning(f"Could not decode alert_payload.json: {error}")
            else:
                payload_loaded = True
                st.json(payload_data)

    with col_txt:
        try:
            alert_files = (
                sorted(
                    path
                    for path in SENT_ALERTS_DIR.glob("alert_*.txt")
                    if path.is_file()
                )
                if SENT_ALERTS_DIR.is_dir()
                else []
            )
        except OSError as error:
            st.warning(f"Could not list rendered alert files: {error}")
            alert_files = []
        consumer_hint = (
            payload_data.get("consumer_id")
            if payload_loaded and isinstance(payload_data, Mapping)
            else None
        )
        preferred_name = (
            f"alert_{consumer_hint}.txt"
            if isinstance(consumer_hint, str) and consumer_hint
            else None
        )
        target_alert = next(
            (path for path in alert_files if path.name == preferred_name),
            alert_files[-1] if alert_files else None,
        )

        if target_alert is None:
            st.info("No rendered alert text file found in `data/sent_alerts/`.")
        else:
            st.caption(f"`data/sent_alerts/{target_alert.name}`")
            try:
                alert_text = target_alert.read_text(encoding="utf-8")
            except OSError as error:
                st.warning(f"Could not read rendered alert text: {error}")
            except UnicodeError as error:
                st.warning(f"Could not decode rendered alert text: {error}")
            else:
                st.code(alert_text, language="text")


def _register_consumer_in_session(consumer_id: str) -> None:
    known = list(st.session_state.get("known_consumers", []))
    if consumer_id not in known:
        known.append(consumer_id)
    st.session_state["known_consumers"] = known
    st.session_state["selected_consumer"] = consumer_id


def render_intake(tariff: Mapping[str, Any]) -> None:
    with st.sidebar:
        st.header("Bill intake")
        uploaded_file = st.file_uploader(
            "Upload bill PDF or extracted JSON",
            type=["json", "pdf"],
        )
        if uploaded_file is not None and st.button("Process uploaded file"):
            try:
                if uploaded_file.name.lower().endswith(".pdf"):
                    raw_bill = parse_bill_pdf(uploaded_file)
                else:
                    raw_bill = json.load(uploaded_file)
                bill_data = load_bill_data(raw_bill)
                result = save_bill(bill_data, tariff)
            except (json.JSONDecodeError, ValueError, sqlite3.Error, PdfReadError, OSError) as error:
                st.error(f"Could not process bill: {error}")
            else:
                _register_consumer_in_session(bill_data["consumer_id"])
                st.success(
                    f"{result['status']}: expected "
                    f"{format_amount(result['expected_amount'], tariff['currency'])}"
                )
                st.rerun()

        if EXTRACTED_BILL_PATH.exists() and st.button("Process data/extracted_bill.json"):
            try:
                with EXTRACTED_BILL_PATH.open("r", encoding="utf-8") as bill_file:
                    bill_data = load_bill_data(json.load(bill_file))
                result = save_bill(bill_data, tariff)
            except (json.JSONDecodeError, ValueError, sqlite3.Error) as error:
                st.error(f"Could not process extracted bill: {error}")
            else:
                _register_consumer_in_session(bill_data["consumer_id"])
                st.success(
                    f"{result['status']}: expected "
                    f"{format_amount(result['expected_amount'], tariff['currency'])}"
                )
                st.rerun()
        else:
            st.caption("The extracted_bill.json shortcut appears when the file exists.")

        with st.expander("Enter a bill manually", expanded=False):
            with st.form("manual_bill_form"):
                consumer_id = st.text_input("Consumer ID", value="DEMO-001")
                billing_month = st.text_input(
                    "Billing month (YYYY-MM)",
                    value=datetime.now().strftime("%Y-%m"),
                )
                units = st.number_input("Units consumed", min_value=0.0, step=1.0)
                billed_amount = st.number_input(
                    "Billed amount",
                    min_value=0.0,
                    step=10.0,
                )
                submitted = st.form_submit_button("Audit and save bill")
            if submitted:
                try:
                    bill_data = load_bill_data({
                        "consumer_id": consumer_id,
                        "billing_month": billing_month,
                        "units_consumed": units,
                        "billed_amount": billed_amount,
                    })
                    result = save_bill(bill_data, tariff)
                except (ValueError, sqlite3.Error) as error:
                    st.error(f"Could not save bill: {error}")
                else:
                    _register_consumer_in_session(bill_data["consumer_id"])
                    st.success(
                        f"{result['status']}: expected "
                        f"{format_amount(result['expected_amount'], tariff['currency'])}"
                    )
                    st.rerun()

        st.divider()
        if st.button("Load 8-month demo history"):
            try:
                inserted = add_demo_history(tariff)
            except (ValueError, sqlite3.Error) as error:
                st.error(f"Could not load demo history: {error}")
            else:
                _register_consumer_in_session("DEMO-001")
                st.success(f"Refreshed {inserted} demo bill(s).")
                st.rerun()


def render_dashboard(tariff: Mapping[str, Any], consumer_id: str) -> None:
    st.subheader(f"Consumer {consumer_id}")
    history = [
        recalculate_bill(bill, tariff)
        for bill in get_bill_history(consumer_id)
    ]
    if not history:
        st.info(
            f"No bills saved yet for {consumer_id}. "
            "Upload a bill JSON or enter this month's bill on the left."
        )
        return

    latest = history[-1]
    forecast = forecast_and_check_alert(consumer_id, str(DB_PATH), tariff)
    currency = tariff["currency"]
    projected_next_bill = audit_bill(
        {"units_consumed": forecast["forecast_units"], "billed_amount": 0},
        tariff,
    )["expected_amount"]
    threshold = forecast["next_slab_threshold"]
    if threshold is None:
        slab_risk_status = "Within single configured slab"
    elif forecast["forecast_slab_risk"]:
        if forecast["forecast_units"] > threshold:
            slab_risk_status = f"Crosses / stays in >{threshold:,.0f}-unit slab"
        else:
            slab_risk_status = f"Approaching >{threshold:,.0f}-unit slab"
    else:
        slab_risk_status = f"Within current slab (next: {threshold:,.0f} kWh)"

    cards = st.columns(5)
    cards[0].metric("Latest bill units", f"{latest['units_consumed']:,.1f} kWh")
    cards[1].metric(
        "Billed vs. expected",
        format_amount(latest["billed_amount"], currency),
        f"Expected {format_amount(latest['expected_amount'], currency)}",
    )
    cards[2].metric("Audit status", latest["audit_status"])
    cards[3].metric(
        "Next-month forecast",
        f"{forecast['forecast_units']:,.1f} kWh",
        f"Target {forecast['target_month']}",
    )
    cards[4].metric(
        "Projected next bill",
        format_amount(projected_next_bill, currency),
        slab_risk_status,
    )
    st.caption(
        f"**Forecast Usage:** {forecast['forecast_units']:,.1f} kWh  |  "
        f"**Projected Next Bill (if usage continues):** {format_amount(projected_next_bill, currency)}  |  "
        f"**Slab Risk Status:** {slab_risk_status}"
    )

    if forecast["should_alert"]:
        st.warning(
            f"{forecast['alert_reason']} "
            "The alert payload is ready for UiPath (`data/alert_payload.json`)."
        )

    st.divider()
    st.header("Audit & slab breakdown")
    left, right = st.columns([1, 1.4])
    with left:
        st.write(f"**Billing month:** {latest['billing_month']}")
        st.write(f"**Expected charges:** {format_amount(latest['expected_amount'], currency)}")
        st.write(f"**Billed amount:** {format_amount(latest['billed_amount'], currency)}")
        st.write(
            f"**Difference (billed − expected):** "
            f"{format_amount(latest['discrepancy'], currency)}"
        )
    with right:
        labels, costs = slab_breakdown(float(latest["units_consumed"]), tariff)
        measures = ["relative"] * len(costs) + ["total"]
        fig = go.Figure(go.Waterfall(
            name="Expected charges",
            orientation="v",
            measure=measures,
            x=labels + ["Expected total"],
            y=costs + [0],
            connector={"line": {"color": "#94a3b8"}},
            increasing={"marker": {"color": "#0f766e"}},
            totals={"marker": {"color": "#1d4ed8"}},
            text=[format_amount(cost, currency) for cost in costs] + [""],
            textposition="outside",
        ))
        fig.update_layout(
            title="Progressive slab charges",
            yaxis_title=f"Cost ({currency})",
            showlegend=False,
            margin={"t": 55, "b": 30, "l": 20, "r": 15},
        )
        st.plotly_chart(fig, width="stretch")

    st.divider()
    st.header("Forecast trend")
    trend = go.Figure()
    trend.add_trace(go.Scatter(
        x=[row["billing_month"] for row in history],
        y=[row["units_consumed"] for row in history],
        mode="lines+markers",
        name="Historical usage",
        line={"color": "#0f766e", "width": 3},
    ))
    trend.add_trace(go.Scatter(
        x=[forecast["target_month"]],
        y=[forecast["forecast_units"]],
        mode="markers+text",
        name="Forecast",
        marker={"color": "#f97316", "size": 12, "symbol": "diamond"},
        text=[f"{forecast['forecast_units']:.1f}"],
        textposition="top center",
    ))
    if forecast["next_slab_threshold"] is not None:
        trend.add_hline(
            y=forecast["next_slab_threshold"],
            line_dash="dash",
            line_color="#dc2626",
            annotation_text=f"Next slab: {forecast['next_slab_threshold']:,.0f} kWh",
            annotation_position="top left",
        )
    trend.update_layout(
        xaxis_title="Billing month",
        yaxis_title="Usage (kWh)",
        hovermode="x unified",
        legend={"orientation": "h", "y": 1.12},
        margin={"t": 45, "b": 30, "l": 20, "r": 15},
    )
    st.plotly_chart(trend, width="stretch")
    if forecast["next_slab_threshold"] is None:
        st.caption("No higher slab threshold is defined above the forecast usage.")

    st.divider()
    st.header("Month-wise bill history")
    history_df = pd.DataFrame([
        {
            "Billing Month": row["billing_month"],
            "Units (kWh)": round(float(row["units_consumed"]), 1),
            "Billed Amount (₹)": round(float(row["billed_amount"]), 2),
            "Expected Amount (₹)": round(float(row["expected_amount"]), 2),
            "Audit Status": row["audit_status"],
        }
        for row in history
    ])
    if not history_df.empty:
        st.dataframe(history_df, hide_index=True, width="stretch")
    else:
        st.info("No historical bills found for this consumer yet.")

    st.divider()
    st.header("Before vs. after savings simulator")
    st.caption(
        "Select appliance changes and adjust monthly kWh savings. "
        "Your estimated bill updates immediately."
    )
    baseline_choice = st.radio(
        "Simulator baseline",
        ["Latest bill", "Next-month forecast"],
        horizontal=True,
        key=f"sim_baseline_{consumer_id}",
    )
    reductions = 0.0
    for preset in APPLIANCE_PRESETS:
        columns = st.columns([0.45, 1.8, 2.4])
        selected = columns[0].checkbox(
            "Apply",
            key=f"preset_enabled_{preset['id']}",
        )
        columns[1].markdown(f"**{preset['label']}**")
        max_saving = float(preset["units_saved_per_month"])
        saved = columns[2].slider(
            "Monthly kWh saved",
            min_value=0.0,
            max_value=max_saving,
            value=max_saving,
            step=1.0,
            key=f"preset_units_{preset['id']}",
            disabled=not selected,
            label_visibility="collapsed",
        )
        st.caption(preset["note"])
        if selected:
            reductions += saved

    if baseline_choice == "Next-month forecast":
        before_units = float(forecast["forecast_units"])
        before_bill = float(projected_next_bill)
    else:
        before_units = float(latest["units_consumed"])
        before_bill = float(latest["expected_amount"])

    effective_reduction = min(reductions, before_units)
    after_units = max(0.0, before_units - reductions)
    after_bill = audit_bill(
        {"units_consumed": after_units, "billed_amount": 0},
        tariff,
    )["expected_amount"]
    savings = max(0.0, before_bill - after_bill)

    simulator = st.columns(3)
    simulator[0].metric(
        "Before",
        f"{before_units:,.1f} kWh",
        f"Expected bill {format_amount(before_bill, currency)}",
    )
    simulator[1].metric(
        "After",
        f"{after_units:,.1f} kWh",
        f"−{effective_reduction:,.1f} kWh",
    )
    simulator[2].metric(
        "Estimated monthly savings",
        format_amount(savings, currency),
        f"Estimated bill {format_amount(after_bill, currency)}",
    )
    if reductions > before_units:
        st.caption(
            f"Selected reductions ({reductions:,.1f} kWh) exceed the "
            f"{before_units:,.1f} kWh baseline; usage is clamped at 0.0 kWh "
            "(fixed tariff charges still apply)."
        )

    render_rpa_alert_section()


def main() -> None:
    st.set_page_config(
        page_title="WattWise AI",
        page_icon="⚡",
        layout="wide",
    )
    st.markdown(
        """
        <style>
        .block-container {padding-top: 1.6rem; padding-bottom: 2rem;}
        [data-testid="stMetric"] {
            background: #f8fafc; color: #111827 !important;
            border: 1px solid #e2e8f0;
            padding: 1rem; border-radius: 0.75rem;
        }
        [data-testid="stMetric"] * {color: #111827 !important;}
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.title("⚡ WattWise AI")
    st.caption("Electricity bill auditing, slab warnings, and savings insights")

    try:
        tariff = load_tariff()
    except (OSError, json.JSONDecodeError) as error:
        st.error(f"Could not load tariff configuration: {error}")
        st.stop()

    render_intake(tariff)
    consumers = sorted(
        set(get_consumers())
        | set(st.session_state.get("known_consumers", []))
        | {"DEMO-003"}
    )
    if (
        "selected_consumer" in st.session_state
        and st.session_state["selected_consumer"] not in consumers
    ):
        st.session_state["selected_consumer"] = consumers[0]

    selected_consumer = st.selectbox(
        "Consumer",
        consumers,
        key="selected_consumer",
    )
    try:
        render_dashboard(tariff, selected_consumer)
    except (ValueError, sqlite3.Error) as error:
        st.error(f"Could not render dashboard: {error}")


if __name__ == "__main__":
    main()
