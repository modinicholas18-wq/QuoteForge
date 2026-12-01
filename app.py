import json
import pandas as pd
import streamlit as st

from tools import ComponentItem
from agent import (
    run_stage1_spec_analysis,
    recalculate_after_human_edit,
    run_stage2_client_proposal_narrative,
)
from pdf_export import generate_client_quote_pdf

st.set_page_config(
    page_title="QuoteForge | Hardware BOM & Client Quoting",
    page_icon="⚙️",
    layout="wide",
)

SAMPLE_BRIEFS = {
    "Blank (Upload CAD / Write Your Own Brief)": "",
    "Example: Greenhouse Climate & Irrigation Rig (24V / 3.3V Mismatch)": (
        "Build an automated greenhouse controller powered by a 24V 3A industrial DC power supply. "
        "It needs 4x 24V solenoid water valves (0.6A each), 2x 24V brushless exhaust fans (0.8A each), "
        "1x ESP32-S3 microcontroller (3.3V, 0.5A) connected directly without any voltage regulator, "
        "2x capacitive soil moisture sensors (3.3V, 0.05A), 1x BME280 climate sensor (3.3V, 0.02A), "
        "and an IP65 polycarbonate enclosure with DIN-rail terminal blocks."
    ),
    "Example: Desktop 3-Axis Pick-and-Place Station": (
        "Design a desktop 3-axis pick-and-place assembly station running on a 24V 10A power supply. "
        "Include 4x NEMA 17 stepper motors (24V, 1.5A peak each), 4x TMC2209 stepper drivers, "
        "1x 24V to 5V 3A buck converter, 1x Raspberry Pi 4 controller (5V, 2.5A), "
        "1x 24V miniature vacuum pump (0.9A) with solenoid valve, 3x optical limit switches (5V, 0.03A), "
        "and 2020 aluminum extrusion frame hardware with linear rails."
    ),
}


def _components_to_df(components: list[ComponentItem]) -> pd.DataFrame:
    return pd.DataFrame([c.model_dump() for c in components])


def _df_to_components(df: pd.DataFrame) -> list[ComponentItem]:
    cleaned = df.copy()
    cleaned["name"] = cleaned["name"].fillna("Custom Part").astype(str)
    cleaned["category"] = cleaned["category"].fillna("Mechanical").astype(str)
    cleaned["quantity"] = cleaned["quantity"].fillna(1).astype(int)
    cleaned["unit_cost_usd"] = cleaned["unit_cost_usd"].fillna(0.0).astype(float)
    cleaned["voltage_v"] = cleaned["voltage_v"].fillna(0.0).astype(float)
    cleaned["current_a"] = cleaned["current_a"].fillna(0.0).astype(float)
    cleaned["lead_time_days"] = cleaned["lead_time_days"].fillna(7).astype(int)
    cleaned["is_single_source"] = cleaned["is_single_source"].fillna(False).astype(bool)

    items = []
    for row in cleaned.to_dict(orient="records"):
        if row["name"].strip() and row["quantity"] > 0:
            items.append(ComponentItem(**row))
    return items


# --- Sidebar: Commercial Settings ---
with st.sidebar:
    st.header("Pricing & Margin Rules")
    target_margin = st.slider("Target Gross Margin (%)", min_value=10.0, max_value=70.0, value=35.0, step=1.0)
    shipping_buffer = st.slider("Shipping & Import Duty Buffer (%)", min_value=0.0, max_value=30.0, value=12.0, step=1.0)
    hourly_rate = st.number_input("Engineering Labor Rate ($/hr)", min_value=5.0, max_value=200.0, value=25.0, step=5.0)
    st.divider()
    st.caption(
        "Reads ISO 10303-21 (.step) assemblies, live Autodesk Inventor models, and spec sheets to "
        "verify electrical load margins and calculate landed build costs before quoting a client."
    )

# --- Header ---
st.title("QuoteForge")
st.caption("Hardware Bill of Materials, Electrical Safety Audit & Client Quoting")

# --- Step 1: Project Input ---
st.markdown("### 1. Project Input")
selected_sample = st.selectbox("Choose a starting template or start blank:", list(SAMPLE_BRIEFS.keys()))

col_in1, col_in2 = st.columns([3, 2])
with col_in1:
    brief_input = st.text_area(
        "Project Scope & Electrical Notes",
        value=SAMPLE_BRIEFS[selected_sample],
        height=150,
        placeholder="Optional when uploading a CAD file. Describe motors, sensors, controller board, or power supply specs...",
    )

with col_in2:
    uploaded_file = st.file_uploader(
        "Upload 3D CAD (.step / .stp), BOM (.csv), Spec (.pdf), or Wiring Diagram (.png / .jpg)",
        type=["step", "stp", "csv", "pdf", "txt", "png", "jpg", "jpeg"],
    )
    if uploaded_file is not None:
        st.caption(f"Selected: **{uploaded_file.name}** ({uploaded_file.size:,} bytes)")

    st.markdown("**— OR —**")
    if st.button("Pull Active Assembly from Autodesk Inventor"):
        try:
            try:
                from inventor_bridge import sync_active_inventor_assembly
            except ImportError:
                from incentor_bridge import sync_active_inventor_assembly

            inv_data = sync_active_inventor_assembly()
            sync_summary = (
                f"Live Autodesk Inventor Assembly ({inv_data['document_name']}):\n"
                f"{json.dumps(inv_data['parts'], indent=2)}\n"
                "Build the full BOM with realistic material and machining unit costs based on part mass and material."
            )
            with st.spinner(f"Reading {inv_data['unique_part_count']} parts from Inventor and running checks..."):
                result = run_stage1_spec_analysis(
                    project_brief=f"{brief_input}\n\n{sync_summary}".strip(),
                    target_margin_pct=target_margin,
                    shipping_buffer_pct=shipping_buffer,
                    hourly_rate_usd=hourly_rate,
                )
                plan = result["plan"]
                st.session_state["project_title"] = plan.project_title
                st.session_state["client_summary"] = plan.client_summary
                st.session_state["supply_v"] = float(plan.recommended_supply_voltage_v)
                st.session_state["supply_a"] = float(plan.recommended_supply_current_a)
                st.session_state["assembly_hrs"] = float(plan.estimated_assembly_hours)
                st.session_state["assumptions"] = plan.assumptions_made
                st.session_state["reasoning"] = plan.reasoning_steps
                st.session_state["bom_df"] = _components_to_df(plan.extracted_components)
                st.session_state["cad_telemetry"] = None
                st.session_state["power_audit"] = result["power_audit"]
                st.session_state["financial_quote"] = result["financial_quote"]
                st.session_state["supply_risk"] = result["supply_risk"]
                st.session_state["stage2_approved"] = False
                st.session_state["pdf_bytes"] = None
                st.rerun()
        except Exception as inv_err:
            st.error(str(inv_err))

if st.button("Extract BOM & Run Engineering Checks", type="primary"):
    if not brief_input.strip() and uploaded_file is None:
        st.warning("Enter project notes or upload a 3D CAD (.step / .stp) file first.")
    else:
        with st.spinner("Parsing parts and checking electrical and cost limits..."):
            try:
                file_bytes = uploaded_file.getvalue() if uploaded_file is not None else None
                file_name = uploaded_file.name if uploaded_file is not None else None
                file_mime = uploaded_file.type if uploaded_file is not None else None

                result = run_stage1_spec_analysis(
                    project_brief=brief_input,
                    uploaded_file_bytes=file_bytes,
                    uploaded_file_name=file_name,
                    uploaded_mime_type=file_mime,
                    target_margin_pct=target_margin,
                    shipping_buffer_pct=shipping_buffer,
                    hourly_rate_usd=hourly_rate,
                )
                plan = result["plan"]
                st.session_state["project_title"] = plan.project_title
                st.session_state["client_summary"] = plan.client_summary
                st.session_state["supply_v"] = float(plan.recommended_supply_voltage_v)
                st.session_state["supply_a"] = float(plan.recommended_supply_current_a)
                st.session_state["assembly_hrs"] = float(plan.estimated_assembly_hours)
                st.session_state["assumptions"] = plan.assumptions_made
                st.session_state["reasoning"] = plan.reasoning_steps
                st.session_state["bom_df"] = _components_to_df(plan.extracted_components)
                st.session_state["cad_telemetry"] = result.get("cad_telemetry")
                st.session_state["power_audit"] = result["power_audit"]
                st.session_state["financial_quote"] = result["financial_quote"]
                st.session_state["supply_risk"] = result["supply_risk"]
                st.session_state["stage2_approved"] = False
                st.session_state["pdf_bytes"] = None
            except Exception as e:
                st.error(f"Could not complete analysis: {e}")

# --- Step 2: Review & Edit BOM ---
if "bom_df" in st.session_state:
    st.divider()
    st.markdown("### 2. Review & Edit Bill of Materials")

    cad_info = st.session_state.get("cad_telemetry")
    if cad_info:
        bbox = cad_info["bounding_box_mm"]
        st.success(
            f"**CAD File Loaded (`{cad_info['source_file']}`):** "
            f"{cad_info['unique_part_count']} unique parts ({cad_info['total_step_entities']:,} STEP entities) | "
            f"Overall Dimensions: {bbox['length_x_mm']} × {bbox['width_y_mm']} × {bbox['height_z_mm']} mm"
        )

    st.info(
        "Check the extracted parts, pricing, voltages, and lead times below. "
        "Edit any cell directly in the table and click Recalculate before generating the client quote."
    )

    with st.expander("View Part Selection Notes & Assumptions", expanded=False):
        col_r1, col_r2 = st.columns(2)
        with col_r1:
            st.markdown("**How Parts Were Selected**")
            for step in st.session_state["reasoning"]:
                st.markdown(f"- {step}")
        with col_r2:
            st.markdown("**Assumptions to Double-Check**")
            for assumption in st.session_state["assumptions"]:
                st.markdown(f"- {assumption}")

    c1, c2, c3, c4 = st.columns([2, 1, 1, 1])
    with c1:
        project_title = st.text_input("Project Title", value=st.session_state["project_title"])
    with c2:
        supply_v = st.number_input("Bus Voltage (V)", min_value=1.0, max_value=480.0, value=st.session_state["supply_v"], step=1.0)
    with c3:
        supply_a = st.number_input("PSU Max Current (A)", min_value=0.1, max_value=200.0, value=st.session_state["supply_a"], step=0.5)
    with c4:
        assembly_hrs = st.number_input("Assembly Hours", min_value=0.5, max_value=500.0, value=st.session_state["assembly_hrs"], step=0.5)

    edited_df = st.data_editor(
        st.session_state["bom_df"],
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "name": st.column_config.TextColumn("Part Name & Material", width="large"),
            "category": st.column_config.SelectboxColumn(
                "Category", options=["Actuator", "Sensor", "Controller", "Power", "Mechanical"]
            ),
            "quantity": st.column_config.NumberColumn("Qty", min_value=1, step=1),
            "unit_cost_usd": st.column_config.NumberColumn("Unit Cost ($)", min_value=0.0, format="$%.2f"),
            "voltage_v": st.column_config.NumberColumn("Voltage (V)", min_value=0.0, format="%.1f V"),
            "current_a": st.column_config.NumberColumn("Peak Current (A)", min_value=0.0, format="%.2f A"),
            "lead_time_days": st.column_config.NumberColumn("Lead Time (Days)", min_value=1, step=1),
            "is_single_source": st.column_config.CheckboxColumn("Single Source?"),
        },
    )

    if st.button("Recalculate Totals & Safety Checks"):
        updated_components = _df_to_components(edited_df)
        recalc = recalculate_after_human_edit(
            components=updated_components,
            supply_voltage_v=supply_v,
            supply_max_current_a=supply_a,
            target_margin_pct=target_margin,
            shipping_buffer_pct=shipping_buffer,
            assembly_hours=assembly_hrs,
            hourly_rate_usd=hourly_rate,
        )
        st.session_state["project_title"] = project_title
        st.session_state["supply_v"] = supply_v
        st.session_state["supply_a"] = supply_a
        st.session_state["assembly_hrs"] = assembly_hrs
        st.session_state["bom_df"] = edited_df
        st.session_state["power_audit"] = recalc["power_audit"]
        st.session_state["financial_quote"] = recalc["financial_quote"]
        st.session_state["supply_risk"] = recalc["supply_risk"]
        st.session_state["stage2_approved"] = False
        st.success("Totals and electrical checks updated.")

    # --- Summary Metrics ---
    power = st.session_state["power_audit"]
    fin = st.session_state["financial_quote"]
    risk = st.session_state["supply_risk"]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        "Power Check",
        power["power_status"],
        f"{power['total_peak_current_a']}A / {power['supplied_max_current_a']}A max",
    )
    m2.metric(
        "Min. PSU Rating (+25% Headroom)",
        f"{power['recommended_psu_current_a']} A",
        f"{power['total_peak_watts']} W peak load",
    )
    m3.metric(
        "Total Landed Cost",
        f"${fin['total_cogs_usd']:,.2f}",
        f"{fin['total_part_count']} total parts",
    )
    m4.metric(
        "Client Quote Price",
        f"${fin['recommended_client_quote_usd']:,.2f}",
        f"+${fin['projected_gross_profit_usd']:,.2f} profit ({fin['target_gross_margin_pct']}%)",
    )

    if power["voltage_mismatch_warnings"]:
        for warning in power["voltage_mismatch_warnings"]:
            st.error(f"**Voltage Mismatch:** {warning}")

    if power["power_status"] != "PASS":
        st.warning(
            f"**PSU Under-Sized:** Peak draw ({power['total_peak_current_a']}A) with 25% headroom "
            f"needs at least **{power['recommended_psu_current_a']}A**, above your **{power['supplied_max_current_a']}A** supply."
        )

    if risk["bottlenecks"]:
        with st.expander(f"Lead-Time & Sourcing Risks ({risk['bottleneck_count']} items — {risk['critical_path_lead_time_days']}d longest lead time)", expanded=True):
            for b in risk["bottlenecks"]:
                st.markdown(f"- **{b['component']}** [{b['severity']}]: {b['issue']} → *{b['action']}*")

    # --- Step 3: Sign-Off & PDF Export ---
    st.divider()
    st.markdown("### 3. Sign Off & Export Quote")
    founder_notes = st.text_input(
        "Sign-off notes (optional)",
        placeholder="e.g., Confirmed 6061 aluminum pricing and added 24V-to-3.3V buck converter.",
    )

    if st.button("Approve & Generate Client PDF", type="primary"):
        with st.spinner("Building client proposal PDF..."):
            final_components = _df_to_components(edited_df)
            narrative = run_stage2_client_proposal_narrative(
                project_title=project_title,
                client_summary=st.session_state["client_summary"],
                financial_quote=fin,
                power_audit=power,
                supply_risk=risk,
                founder_notes=founder_notes,
            )
            pdf_bytes = generate_client_quote_pdf(
                project_title=project_title,
                client_summary=st.session_state["client_summary"],
                executive_narrative=narrative,
                components=final_components,
                power_audit=power,
                financial_quote=fin,
                supply_risk=risk,
            )
            st.session_state["narrative"] = narrative
            st.session_state["pdf_bytes"] = pdf_bytes
            st.session_state["stage2_approved"] = True

    if st.session_state.get("stage2_approved") and st.session_state.get("pdf_bytes"):
        st.success("Client proposal ready.")
        st.markdown("**Proposal Cover Note:**")
        st.write(st.session_state["narrative"])
        st.download_button(
            label="Download Client Proposal (PDF)",
            data=st.session_state["pdf_bytes"],
            file_name="QuoteForge_Client_Proposal.pdf",
            mime="application/pdf",
        )