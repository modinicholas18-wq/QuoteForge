from pydantic import BaseModel, Field


class ComponentItem(BaseModel):
    name: str = Field(description="Component name and part number, e.g., 'NEMA 17 Stepper Motor'")
    category: str = Field(description="Category: 'Actuator', 'Sensor', 'Controller', 'Power', or 'Mechanical'")
    quantity: int = Field(description="Number of units required for one assembly")
    unit_cost_usd: float = Field(description="Estimated unit price in USD")
    voltage_v: float = Field(description="Nominal operating voltage in Volts (0 if passive mechanical)")
    current_a: float = Field(description="Peak current draw per unit in Amps (0 if passive mechanical)")
    lead_time_days: int = Field(description="Estimated supplier delivery lead time in days")
    is_single_source: bool = Field(description="True if tied to one proprietary vendor, False if widely stocked")


def verify_electrical_and_power_budget(
    components: list[ComponentItem],
    supply_voltage_v: float,
    supply_max_current_a: float,
) -> dict:
    """Verifies voltage compatibility and calculates peak power draw with a 25% engineering safety margin."""
    total_peak_current = 0.0
    total_peak_watts = 0.0
    voltage_warnings = []

    has_step_down = any(
        "buck" in c.name.lower() or "regulator" in c.name.lower() or "converter" in c.name.lower()
        for c in components
    )

    for item in components:
        if item.voltage_v > 0:
            item_current = item.current_a * item.quantity
            total_peak_current += item_current
            total_peak_watts += item.voltage_v * item_current

            if abs(item.voltage_v - supply_voltage_v) > 0.5:
                if item.voltage_v < supply_voltage_v and has_step_down:
                    continue
                voltage_warnings.append(
                    f"{item.name} requires {item.voltage_v}V, but main supply is {supply_voltage_v}V "
                    f"(step-down regulator {'present' if has_step_down else 'MISSING'})."
                )

    recommended_current_a = round(total_peak_current * 1.25, 2)
    supply_capacity_watts = round(supply_voltage_v * supply_max_current_a, 2)
    headroom_pct = round(
        ((supply_max_current_a - total_peak_current) / supply_max_current_a) * 100, 1
    ) if supply_max_current_a > 0 else 0.0

    power_status = "PASS"
    if total_peak_current > supply_max_current_a:
        power_status = "CRITICAL_OVERLOAD"
    elif recommended_current_a > supply_max_current_a:
        power_status = "LOW_SAFETY_MARGIN"

    return {
        "power_status": power_status,
        "total_peak_current_a": round(total_peak_current, 2),
        "recommended_psu_current_a": recommended_current_a,
        "supplied_max_current_a": supply_max_current_a,
        "current_headroom_pct": headroom_pct,
        "total_peak_watts": round(total_peak_watts, 2),
        "supply_capacity_watts": supply_capacity_watts,
        "voltage_mismatch_warnings": voltage_warnings,
    }


def calculate_bom_landed_cost_and_quote(
    components: list[ComponentItem],
    target_gross_margin_pct: float = 35.0,
    shipping_and_import_buffer_pct: float = 12.0,
    assembly_hours: float = 4.0,
    hourly_engineering_rate_usd: float = 25.0,
) -> dict:
    """Computes Bill of Materials subtotal, landed COGS, and recommended client quote price."""
    raw_bom_cost = sum(c.unit_cost_usd * c.quantity for c in components)
    total_part_count = sum(c.quantity for c in components)

    # Apply a 5% bulk discount if total component count >= 25 units
    bulk_discount_usd = round(raw_bom_cost * 0.05, 2) if total_part_count >= 25 else 0.0
    discounted_bom_cost = raw_bom_cost - bulk_discount_usd

    logistics_buffer_usd = round(discounted_bom_cost * (shipping_and_import_buffer_pct / 100.0), 2)
    labor_cost_usd = round(assembly_hours * hourly_engineering_rate_usd, 2)
    total_cogs_usd = round(discounted_bom_cost + logistics_buffer_usd + labor_cost_usd, 2)

    margin_fraction = min(max(target_gross_margin_pct / 100.0, 0.05), 0.85)
    recommended_client_quote_usd = round(total_cogs_usd / (1.0 - margin_fraction), 2)
    gross_profit_usd = round(recommended_client_quote_usd - total_cogs_usd, 2)

    return {
        "total_part_count": total_part_count,
        "raw_bom_cost_usd": round(raw_bom_cost, 2),
        "bulk_discount_usd": bulk_discount_usd,
        "logistics_and_import_buffer_usd": logistics_buffer_usd,
        "engineering_labor_usd": labor_cost_usd,
        "total_cogs_usd": total_cogs_usd,
        "target_gross_margin_pct": round(margin_fraction * 100, 1),
        "recommended_client_quote_usd": recommended_client_quote_usd,
        "projected_gross_profit_usd": gross_profit_usd,
    }


def assess_supply_chain_risk(components: list[ComponentItem]) -> dict:
    """Identifies critical-path lead times and single-vendor procurement bottlenecks."""
    if not components:
        return {"overall_risk": "UNKNOWN", "critical_path_days": 0, "bottlenecks": []}

    critical_path_days = max(c.lead_time_days for c in components)
    bottlenecks = []

    for c in components:
        if c.lead_time_days >= 21 or c.is_single_source:
            severity = "HIGH" if (c.lead_time_days >= 21 and c.is_single_source) else "MODERATE"
            reason = []
            if c.lead_time_days >= 21:
                reason.append(f"{c.lead_time_days}-day lead time")
            if c.is_single_source:
                reason.append("single-source vendor lock-in")
            bottlenecks.append({
                "component": c.name,
                "severity": severity,
                "issue": " & ".join(reason),
                "action": "Issue Purchase Order immediately and qualify an alternate drop-in part.",
            })

    overall_risk = "HIGH" if any(b["severity"] == "HIGH" for b in bottlenecks) else (
        "MODERATE" if bottlenecks else "LOW"
    )

    return {
        "overall_supply_risk": overall_risk,
        "critical_path_lead_time_days": critical_path_days,
        "bottleneck_count": len(bottlenecks),
        "bottlenecks": bottlenecks,
    }