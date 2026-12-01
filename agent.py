import os
import json

os.environ["GOOGLE_GENAI_API_VERSION"] = "v1beta"

from dotenv import load_dotenv
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

from tools import (
    ComponentItem,
    verify_electrical_and_power_budget,
    calculate_bom_landed_cost_and_quote,
    assess_supply_chain_risk,
)
from cad_parser import parse_step_cad_file

load_dotenv()


class ExtractedBOMPlan(BaseModel):
    project_title: str = Field(description="Clean engineering title for the client quote")
    client_summary: str = Field(description="2-sentence technical summary of what is being built")
    recommended_supply_voltage_v: float = Field(description="Main system bus voltage in Volts, e.g., 12.0 or 24.0")
    recommended_supply_current_a: float = Field(description="Proposed power supply max current rating in Amps")
    estimated_assembly_hours: float = Field(description="Estimated engineering assembly and testing hours")
    extracted_components: list[ComponentItem] = Field(
        description="Complete Bill of Materials with realistic engineering unit costs, voltage, current, and lead times"
    )
    assumptions_made: list[str] = Field(
        description="Explicit engineering assumptions the founder should review at the human checkpoint"
    )
    reasoning_steps: list[str] = Field(
        description="Step-by-step trace explaining why each major component and spec was selected"
    )


SYSTEM_INSTRUCTION = """You are QuoteForge AI, a senior mechatronics and hardware procurement agent helping startup founders convert 3D CAD STEP assemblies, rough product briefs, BOM CSVs, spec PDFs, and wiring diagrams into auditable Bills of Materials (BOMs) and client quotes.

Rules:
1. When 3D CAD STEP assembly metadata is provided, preserve every extracted CAD part name and exact quantity, include its assigned CAD material in the component name (e.g., 'Base Plate [6061 Aluminum]'), and price each part realistically using its material, machining complexity, and overall assembly bounding-box size.
2. Extract every required mechanical, electrical, sensing, control, and power component.
3. Provide realistic USD unit prices, nominal voltages, peak current draws (Amps), and supplier lead times (days).
4. Include voltage regulation (e.g., buck converter) if sensors/controllers run at lower voltage than the main bus—unless the user brief or diagram omits it, in which case reflect the exact user spec so our deterministic verification tool flags the mismatch.
5. Explicitly list all engineering assumptions and step-by-step reasoning so a human founder can audit your work."""


def _get_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is missing. Check your .env file in C:\\Hackathons\\QuoteForge.")
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(api_version="v1beta"),
    )


def run_stage1_spec_analysis(
    project_brief: str,
    uploaded_file_bytes: bytes | None = None,
    uploaded_file_name: str | None = None,
    uploaded_mime_type: str | None = None,
    target_margin_pct: float = 35.0,
    shipping_buffer_pct: float = 12.0,
    hourly_rate_usd: float = 25.0,
) -> dict:
    """
    Stage 1 (3D CAD / Multimodal Extraction + Deterministic Tool Verification):
    1. If a .step/.stp 3D CAD file (or ISO-10303-21 text export) is uploaded, parses its assembly tree, materials, and bounding box.
    2. Uses Gemini 2.5 Flash with Structured Outputs to combine CAD telemetry + brief into a typed BOM.
    3. Passes the extracted BOM into deterministic Python tools in tools.py for exact math & safety checks.
    """
    client = _get_client()
    cad_telemetry = None

    brief_text = (
        project_brief.strip()
        if project_brief.strip()
        else "Extract the full BOM, materials, and pricing from the attached 3D CAD assembly or engineering file."
    )
    prompt_parts: list = [
        f"{SYSTEM_INSTRUCTION}\n\nAnalyze this hardware/engineering project brief and any attached CAD/engineering data to generate a structured BOM plan:\n\n{brief_text}"
    ]

    if uploaded_file_bytes and uploaded_file_name:
        lower_name = uploaded_file_name.lower()
        is_step_cad = lower_name.endswith((".step", ".stp")) or (
            lower_name.endswith(".txt") and b"ISO-10303-21" in uploaded_file_bytes[:500]
        )

        if is_step_cad:
            cad_telemetry = parse_step_cad_file(uploaded_file_bytes, uploaded_file_name)
            prompt_parts.append(
                f"\n\nParsed 3D CAD STEP Assembly Telemetry (ISO 10303-21):\n```json\n{json.dumps(cad_telemetry, indent=2)}\n```"
            )
        elif lower_name.endswith((".csv", ".txt")):
            decoded_text = uploaded_file_bytes.decode("utf-8", errors="replace")
            prompt_parts.append(
                f"\n\nAttached Engineering Table/Document ({uploaded_file_name}):\n```\n{decoded_text[:25000]}\n```"
            )
        elif uploaded_mime_type in ("application/pdf", "image/png", "image/jpeg", "image/webp"):
            prompt_parts.append(
                types.Part.from_bytes(data=uploaded_file_bytes, mime_type=uploaded_mime_type)
            )

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt_parts,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ExtractedBOMPlan,
            temperature=0.2,
        ),
    )

    if response.parsed is not None:
        plan: ExtractedBOMPlan = response.parsed
    else:
        plan = ExtractedBOMPlan.model_validate(json.loads(response.text))

    power_audit = verify_electrical_and_power_budget(
        components=plan.extracted_components,
        supply_voltage_v=plan.recommended_supply_voltage_v,
        supply_max_current_a=plan.recommended_supply_current_a,
    )
    financial_quote = calculate_bom_landed_cost_and_quote(
        components=plan.extracted_components,
        target_gross_margin_pct=target_margin_pct,
        shipping_and_import_buffer_pct=shipping_buffer_pct,
        assembly_hours=plan.estimated_assembly_hours,
        hourly_engineering_rate_usd=hourly_rate_usd,
    )
    supply_risk = assess_supply_chain_risk(components=plan.extracted_components)

    return {
        "plan": plan,
        "cad_telemetry": cad_telemetry,
        "power_audit": power_audit,
        "financial_quote": financial_quote,
        "supply_risk": supply_risk,
    }


def recalculate_after_human_edit(
    components: list[ComponentItem],
    supply_voltage_v: float,
    supply_max_current_a: float,
    target_margin_pct: float,
    shipping_buffer_pct: float,
    assembly_hours: float,
    hourly_rate_usd: float,
) -> dict:
    """Re-runs all deterministic Python tools immediately after the founder edits numbers at the Human Checkpoint."""
    return {
        "power_audit": verify_electrical_and_power_budget(
            components=components,
            supply_voltage_v=supply_voltage_v,
            supply_max_current_a=supply_max_current_a,
        ),
        "financial_quote": calculate_bom_landed_cost_and_quote(
            components=components,
            target_gross_margin_pct=target_margin_pct,
            shipping_and_import_buffer_pct=shipping_buffer_pct,
            assembly_hours=assembly_hours,
            hourly_engineering_rate_usd=hourly_rate_usd,
        ),
        "supply_risk": assess_supply_chain_risk(components=components),
    }


def run_stage2_client_proposal_narrative(
    project_title: str,
    client_summary: str,
    financial_quote: dict,
    power_audit: dict,
    supply_risk: dict,
    founder_notes: str = "",
) -> str:
    """
    Stage 2 (Post-Human-Approval Executive Summary):
    Only runs AFTER the founder reviews and approves the Human Checkpoint.
    """
    client = _get_client()

    prompt = f"""Write a concise, professional 2-paragraph executive cover note for a client engineering quote.
Project: {project_title}
Summary: {client_summary}
Verified Client Quote Total: ${financial_quote['recommended_client_quote_usd']:,.2f} USD
Critical Path Lead Time: {supply_risk['critical_path_lead_time_days']} days
Electrical Power Status: {power_audit['power_status']} ({power_audit['total_peak_watts']}W peak load)
Founder Checkpoint Notes: {founder_notes if founder_notes else "Approved as verified."}

Keep it factual, confident, and free of placeholders or markdown headers."""

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.3),
    )
    return response.text.strip()