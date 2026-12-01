from datetime import datetime
from fpdf import FPDF
from tools import ComponentItem


def _safe(text: object) -> str:
    """Normalizes text to Latin-1 safe characters so built-in Helvetica never throws encoding errors."""
    if text is None:
        return ""
    s = str(text)
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u2192": "->",
        "\u00d7": "x",
        "\u2265": ">=",
        "\u2264": "<=",
    }
    for bad, good in replacements.items():
        s = s.replace(bad, good)
    # Break ultra-long unbroken tokens (such as CAD underscore names) so multi_cell always wraps cleanly
    words = []
    for token in s.split(" "):
        if len(token) > 42:
            chunks = [token[i : i + 36] for i in range(0, len(token), 36)]
            words.append(" ".join(chunks))
        else:
            words.append(token)
    s = " ".join(words)
    return s.encode("latin-1", errors="replace").decode("latin-1")


class QuotePDF(FPDF):
    def header(self):
        if self.page_no() > 1:
            self.set_font("Helvetica", "I", 8)
            self.set_text_color(110, 118, 129)
            self.cell(0, 6, _safe("QuoteForge | Verified Hardware BOM & Client Proposal"), align="R")
            self.ln(8)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, f"Page {self.page_no()} of {{nb}}", align="C")


def _write_block(pdf: FPDF, text: str, line_h: float = 5.5) -> None:
    """Always resets X to the left margin and uses full effective page width before rendering multi_cell."""
    cleaned = _safe(text).strip()
    if not cleaned:
        return
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            pdf.ln(line_h * 0.6)
            continue
        pdf.set_x(pdf.l_margin)
        try:
            pdf.multi_cell(pdf.epw, line_h, line, wrapmode="CHAR")
        except TypeError:
            pdf.multi_cell(pdf.epw, line_h, line)


def _section_heading(pdf: FPDF, title: str) -> None:
    pdf.ln(3)
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_text_color(24, 39, 64)
    pdf.cell(pdf.epw, 7, _safe(title), new_x="LMARGIN", new_y="NEXT")
    y = pdf.get_y()
    pdf.set_draw_color(200, 208, 218)
    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
    pdf.ln(3)


def _draw_bom_header(pdf: FPDF, col_widths: list[float]) -> None:
    headers = ["Part / Component", "Category", "Qty", "Unit ($)", "V / A", "Lead", "Total ($)"]
    pdf.set_x(pdf.l_margin)
    pdf.set_fill_color(24, 39, 64)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8.5)
    for idx, h_text in enumerate(headers):
        align = "R" if idx in (2, 3, 5, 6) else ("C" if idx == 4 else "L")
        pdf.cell(col_widths[idx], 7, h_text, border=1, align=align, fill=True)
    pdf.ln()


def generate_client_quote_pdf(
    project_title: str,
    client_summary: str,
    executive_narrative: str,
    components: list[ComponentItem],
    power_audit: dict,
    financial_quote: dict,
    supply_risk: dict,
) -> bytes:
    """Compiles a clean, client-ready hardware proposal and verified BOM PDF."""
    pdf = QuotePDF(orientation="P", unit="mm", format="A4")
    pdf.alias_nb_pages()
    pdf.set_margins(15, 15, 15)
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()

    # --- Top Banner ---
    pdf.set_fill_color(24, 39, 64)
    pdf.rect(0, 0, pdf.w, 34, style="F")
    pdf.set_xy(pdf.l_margin, 9)
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(pdf.epw, 8, _safe(project_title or "Hardware Engineering Proposal"), new_x="LMARGIN", new_y="NEXT")

    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "", 9.5)
    pdf.set_text_color(210, 220, 235)
    date_str = datetime.now().strftime("%B %d, %Y")
    pdf.cell(pdf.epw, 6, _safe(f"Engineering Quote & Verified Bill of Materials  |  Prepared {date_str}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(39)

    # --- Executive Cover Note ---
    _section_heading(pdf, "1. Proposal Overview")
    pdf.set_font("Helvetica", "", 9.5)
    pdf.set_text_color(35, 40, 48)
    if executive_narrative.strip():
        _write_block(pdf, executive_narrative, line_h=5.2)
    else:
        _write_block(pdf, client_summary, line_h=5.2)

    # --- Commercial Summary ---
    _section_heading(pdf, "2. Commercial Quote Summary (USD)")
    raw_subtotal = float(
        financial_quote.get(
            "raw_parts_subtotal_usd",
            sum(c.quantity * c.unit_cost_usd for c in components),
        )
    )
    bulk_disc = float(financial_quote.get("bulk_discount_usd", 0.0))
    logistics = float(financial_quote.get("shipping_and_import_usd", 0.0))
    labor = float(financial_quote.get("assembly_labor_usd", 0.0))
    total_cogs = float(financial_quote.get("total_cogs_usd", 0.0))
    client_price = float(financial_quote.get("recommended_client_quote_usd", 0.0))
    margin_pct = float(financial_quote.get("target_gross_margin_pct", 35.0))
    lead_days = int(supply_risk.get("critical_path_lead_time_days", 7))

    summary_rows = [
        ("Components Subtotal", f"${raw_subtotal:,.2f}"),
        ("Volume / Bulk Discount", f"-${bulk_disc:,.2f}"),
        ("Logistics & Import Duty Buffer", f"${logistics:,.2f}"),
        ("Engineering Assembly & Testing Labor", f"${labor:,.2f}"),
        ("Total Landed Build Cost (COGS)", f"${total_cogs:,.2f}"),
        ("Estimated Critical-Path Lead Time", f"{lead_days} days"),
        (f"Total Client Quote Price ({margin_pct:.0f}% Target Margin)", f"${client_price:,.2f} USD"),
    ]

    label_w = pdf.epw * 0.68
    val_w = pdf.epw * 0.32
    for idx, (label, val) in enumerate(summary_rows):
        is_total = idx == len(summary_rows) - 1
        pdf.set_x(pdf.l_margin)
        if is_total:
            pdf.set_fill_color(235, 243, 252)
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(18, 45, 85)
        else:
            pdf.set_fill_color(249, 250, 252) if idx % 2 == 0 else pdf.set_fill_color(255, 255, 255)
            pdf.set_font("Helvetica", "", 9.2)
            pdf.set_text_color(40, 45, 52)
        pdf.cell(label_w, 6.5, _safe(label), border=1, fill=True)
        pdf.cell(val_w, 6.5, _safe(val), border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

    # --- Electrical & Power Audit ---
    _section_heading(pdf, "3. Electrical Load & Power Safety Verification")
    p_status = str(power_audit.get("power_status", "PASS"))
    peak_i = float(power_audit.get("total_peak_current_a", 0.0))
    max_i = float(power_audit.get("supplied_max_current_a", 0.0))
    rec_i = float(power_audit.get("recommended_psu_current_a", 0.0))
    peak_w = float(power_audit.get("total_peak_watts", 0.0))

    pdf.set_font("Helvetica", "", 9.2)
    pdf.set_text_color(35, 40, 48)
    audit_line = (
        f"Status: {p_status}  |  Peak Load: {peak_w:.1f} W ({peak_i:.2f} A)  |  "
        f"Configured Supply: {max_i:.2f} A  |  Min. Recommended (+25% Headroom): {rec_i:.2f} A"
    )
    _write_block(pdf, audit_line, line_h=5.2)

    warnings = power_audit.get("voltage_mismatch_warnings") or []
    if warnings:
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(175, 35, 35)
        for w in warnings:
            _write_block(pdf, f"Voltage Alert: {w}", line_h=5.0)

    # --- Verified Bill of Materials Table ---
    _section_heading(pdf, "4. Verified Bill of Materials (BOM)")
    # Effective width on A4 (210mm) with 15mm margins = 180mm
    col_widths = [64.0, 23.0, 12.0, 20.0, 23.0, 15.0, 23.0]
    _draw_bom_header(pdf, col_widths)

    pdf.set_font("Helvetica", "", 8.2)
    pdf.set_text_color(30, 35, 42)
    for row_idx, item in enumerate(components):
        if pdf.get_y() > pdf.h - 28:
            pdf.add_page()
            _draw_bom_header(pdf, col_widths)
            pdf.set_font("Helvetica", "", 8.2)
            pdf.set_text_color(30, 35, 42)

        line_total = item.quantity * item.unit_cost_usd
        part_label = _safe(item.name)
        if len(part_label) > 38:
            part_label = part_label[:35] + "..."

        va_str = f"{item.voltage_v:.1f}V/{item.current_a:.2f}A" if item.voltage_v > 0 else "Mech."
        fill = row_idx % 2 == 1
        pdf.set_fill_color(248, 250, 252)

        pdf.set_x(pdf.l_margin)
        pdf.cell(col_widths[0], 6, part_label, border=1, align="L", fill=fill)
        pdf.cell(col_widths[1], 6, _safe(item.category), border=1, align="L", fill=fill)
        pdf.cell(col_widths[2], 6, str(item.quantity), border=1, align="R", fill=fill)
        pdf.cell(col_widths[3], 6, f"${item.unit_cost_usd:,.2f}", border=1, align="R", fill=fill)
        pdf.cell(col_widths[4], 6, va_str, border=1, align="C", fill=fill)
        pdf.cell(col_widths[5], 6, f"{item.lead_time_days}d", border=1, align="R", fill=fill)
        pdf.cell(col_widths[6], 6, f"${line_total:,.2f}", border=1, align="R", fill=fill)
        pdf.ln()

    return bytes(pdf.output())