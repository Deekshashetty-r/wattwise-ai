"""Tariff-based electricity bill calculation and audit helpers."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, Mapping


CENT = Decimal("0.01")


def _decimal(value: Any, field_name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a number")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field_name} must be a number") from None
    if not number.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return number


def _extra_charges_total(extra_charges: Any) -> Decimal:
    if extra_charges is None:
        return Decimal("0")
    if isinstance(extra_charges, Mapping):
        values = extra_charges.items()
    else:
        values = (("extra_charges", extra_charges),)

    total = Decimal("0")
    for name, amount in values:
        charge = _decimal(amount, f"extra charge {name!r}")
        if charge < 0:
            raise ValueError("extra charges cannot be negative")
        total += charge
    return total


def audit_bill(
    bill_data: Mapping[str, Any],
    tariff_config: Mapping[str, Any],
) -> Dict[str, Any]:
    """Calculate progressive tariff charges and compare them with the billed amount.

    Optional ``extra_charges`` may be a non-negative number or a mapping of
    charge names to non-negative amounts.
    """
    try:
        units = _decimal(bill_data["units_consumed"], "units_consumed")
        billed_amount = _decimal(bill_data["billed_amount"], "billed_amount")
        fixed_charge = _decimal(tariff_config.get("fixed_charge", 0), "fixed_charge")
        tolerance = _decimal(
            tariff_config.get("rounding_tolerance", 0),
            "rounding_tolerance",
        )
        slabs = tariff_config["slabs"]
    except KeyError as error:
        raise ValueError(f"Missing required field: {error.args[0]}") from None

    if units < 0:
        raise ValueError("units_consumed cannot be negative")
    if fixed_charge < 0:
        raise ValueError("fixed_charge cannot be negative")
    if tolerance < 0:
        raise ValueError("rounding_tolerance cannot be negative")
    if not isinstance(slabs, list) or not slabs:
        raise ValueError("slabs must be a non-empty list")

    energy_charge = Decimal("0")
    previous_max = Decimal("0")
    for index, slab in enumerate(slabs):
        if not isinstance(slab, Mapping):
            raise ValueError(f"slab {index} must be an object")
        try:
            min_units = _decimal(slab["min_units"], f"slab {index} min_units")
            rate = _decimal(slab["rate_per_unit"], f"slab {index} rate_per_unit")
            max_value = slab["max_units"]
        except KeyError as error:
            raise ValueError(
                f"Slab {index} is missing required field: {error.args[0]}"
            ) from None

        if min_units != previous_max:
            expected_min = previous_max if index == 0 else previous_max + 1
            if min_units != expected_min:
                raise ValueError(
                    f"Slab {index} must start at {expected_min} for contiguous slabs"
                )
        if rate < 0:
            raise ValueError(f"slab {index} rate_per_unit cannot be negative")

        if max_value is None:
            if index != len(slabs) - 1:
                raise ValueError("only the final slab may have max_units set to null")
            slab_max = None
        else:
            slab_max = _decimal(max_value, f"slab {index} max_units")
            if slab_max < min_units:
                raise ValueError(f"slab {index} max_units must be >= min_units")

        if slab_max is None:
            units_in_slab = max(Decimal("0"), units - previous_max)
        else:
            units_in_slab = max(
                Decimal("0"),
                min(units, slab_max) - previous_max,
            )
        energy_charge += units_in_slab * rate

        if slab_max is not None:
            previous_max = slab_max
        elif units > previous_max:
            previous_max = units

    if slabs[-1]["max_units"] is not None and units > previous_max:
        raise ValueError("slabs do not cover the supplied units_consumed")

    expected_amount = (
        energy_charge
        + fixed_charge
        + _extra_charges_total(tariff_config.get("extra_charges"))
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    difference = (billed_amount - expected_amount).quantize(
        CENT,
        rounding=ROUND_HALF_UP,
    )

    if abs(difference) <= tolerance:
        status = "MATCH"
    elif difference > 0:
        status = "OVERCHARGED"
    else:
        status = "UNDERCHARGED"

    return {
        "status": status,
        "expected_amount": float(expected_amount),
        "difference": float(difference),
    }