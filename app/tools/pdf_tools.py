"""Professional multi-page PDF & Excel report generation (ReportLab + OpenPyXL)."""
import io
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, LETTER, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, ListFlowable, ListItem, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ACCENT = colors.HexColor("#4f46e5")
LIGHT_BG = colors.HexColor("#eef2ff")
SLATE = colors.HexColor("#475569")


def _table(columns, rows, max_rows=12, header_color=ACCENT):
    data = [[str(c)[:22] for c in columns]]
    for r in rows[:max_rows]:
        data.append([("" if r.get(c) is None else (f"{r[c]:,.2f}" if isinstance(r[c], float) else str(r[c])))[:28] for c in columns])
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), header_color),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("PADDING", (0, 0), (-1, -1), 5),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
    ]))
    return t


def _bullets(items, style):
    return ListFlowable([ListItem(Paragraph(escape(str(i)), style), leftIndent=12) for i in items], bulletType="bullet", start="•")


def _kpi_strip(kpis: list[tuple[str, str]], accent_color=ACCENT):
    if not kpis:
        return None
    cells = [[Paragraph(f"<b>{escape(str(v))}</b><br/><font size='8' color='#64748b'>{escape(k)}</font>",
                        getSampleStyleSheet()["BodyText"]) for k, v in kpis[:4]]]
    t = Table(cells, colWidths=[4.1 * cm] * len(cells[0]))
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
        ("BOX", (0, 0), (-1, -1), 0.75, accent_color),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.white),
        ("PADDING", (0, 0), (-1, -1), 8),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
    ]))
    return t


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#64748b"))
    canvas.drawRightString(doc.pagesize[0] - 2 * cm, 1.1 * cm, f"Page {doc.page}")
    canvas.drawString(2 * cm, 1.1 * cm, f"AI Data Analyst BI Platform · {datetime.now():%Y-%m-%d}")
    canvas.restoreState()


def build_pdf(path, dataset_name, prompt, cleaning, results, charts, narrative):
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=ACCENT, fontSize=22, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=ACCENT, spaceBefore=14, spaceAfter=6)
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=10, leading=14)
    small = ParagraphStyle("s", parent=body, fontSize=8.5, textColor=SLATE)

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=2 * cm, bottomMargin=2 * cm,
                            title="AI Data Analysis Report")
    s = [
        Paragraph("AI Data Analysis Executive Report", h1),
        Paragraph(f"Dataset: <b>{escape(dataset_name)}</b> &nbsp;|&nbsp; Generated {datetime.now():%Y-%m-%d %H:%M}", small),
        Paragraph(f"Request: {escape(prompt)}", small),
        Spacer(1, 10),
    ]

    missing_cnt = sum(v.get("count", 0) for v in cleaning.get("missing_handling", {}).values())
    strip = _kpi_strip([
        ("Raw Rows", f"{cleaning['rows_raw']:,}"),
        ("Clean Rows", f"{cleaning['rows_after']:,}"),
        ("Duplicates Removed", f"{cleaning['duplicates_removed']:,}"),
        ("Charts Generated", f"{len(charts)}"),
    ])
    if strip:
        s += [strip, Spacer(1, 12)]

    s += [
        Paragraph("Executive Summary", h2),
        Paragraph(escape(narrative.get("executive_summary", "")), body),
        Paragraph("Dataset Overview &amp; Data Quality", h2),
    ]
    prep = [
        f"Rows in file: {cleaning['rows_raw']:,}; rows after cleaning: {cleaning['rows_after']:,}.",
        f"Duplicate rows removed: {cleaning['duplicates_removed']:,}; empty rows removed: {cleaning['empty_rows_removed']:,}; missing values handled: {missing_cnt:,}.",
    ]
    for k, v in cleaning["missing_handling"].items():
        prep.append(f"Missing values in '{k}': {v['count']:,} handled by {v['method']}.")
    for t in cleaning["type_changes"]:
        prep.append(f"Column '{t['column']}' converted from {t['from']} to {t['to']}.")
    for k, v in cleaning["outliers_flagged"].items():
        prep.append(f"'{k}' has {v:,} statistical outliers (kept, flagged only).")
    s.append(_bullets(prep, body))

    chart_by_op = {c["source_op"]: c for c in charts}
    s.append(Paragraph("Interactive Analysis &amp; KPI Breakdown", h2))
    for i, r in enumerate(results):
        if r.get("skipped"):
            s.append(Paragraph(f"<b>{escape(r['title'])}</b>: skipped ({escape(r['skipped'])}).", body))
            continue
        s += [Paragraph(f"<b>{escape(r['title'])}</b>", body), _bullets(r["facts"], body), Spacer(1, 4)]
        if r.get("rows") and r["op"] != "correlation":
            s.append(_table(r["columns"], r["rows"]))
        c = chart_by_op.get(i)
        if c and c.get("png"):
            w, h = ImageReader(c["png"]).getSize()
            width = 15 * cm
            s += [Spacer(1, 6), Image(c["png"], width=width, height=width * h / w)]
        s.append(Spacer(1, 10))

    s.append(Paragraph("Important Findings", h2))
    s.append(_bullets(narrative.get("key_findings", []), body))
    s.append(Paragraph("AI-Generated Recommendations", h2))
    s.append(_bullets(narrative.get("recommendations", []), body))
    s.append(Paragraph("Conclusion", h2))
    s.append(Paragraph(
        f"This analysis processed {cleaning['rows_after']:,} clean records from {escape(dataset_name)} "
        f"across {len([r for r in results if not r.get('skipped')])} computed analytical sections and {len(charts)} visualization(s). "
        "All numeric metrics were computed deterministically with pandas/numpy.",
        body,
    ))
    s += [Spacer(1, 14), Paragraph(f"All figures were computed deterministically with pandas/numpy. Narrative source: {escape(narrative.get('source', ''))}.", small)]
    doc.build(s, onFirstPage=_footer, onLaterPages=_footer)


def build_custom_report_pdf(template_dict: dict, rendered_blocks: list[dict]) -> bytes:
    """Build a multi-page branded BI Report PDF from Report Builder blocks."""
    buf = io.BytesIO()
    brand = colors.HexColor(template_dict.get("brand_color") or "#4f46e5")
    psize = LETTER if (template_dict.get("page_size") or "A4").upper() == "LETTER" else A4
    if (template_dict.get("orientation") or "portrait").lower() == "landscape":
        psize = landscape(psize)

    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("ch1", parent=ss["Title"], textColor=brand, fontSize=22, spaceAfter=4)
    h2 = ParagraphStyle("ch2", parent=ss["Heading2"], textColor=brand, spaceBefore=12, spaceAfter=6)
    body = ParagraphStyle("cb", parent=ss["BodyText"], fontSize=10, leading=14)
    small = ParagraphStyle("cs", parent=body, fontSize=8.5, textColor=SLATE)

    doc = SimpleDocTemplate(buf, pagesize=psize, leftMargin=1.8 * cm, rightMargin=1.8 * cm,
                            topMargin=1.8 * cm, bottomMargin=1.8 * cm, title=template_dict.get("title", "BI Report"))
    story = [
        Paragraph(escape(template_dict.get("company_name") or "Enterprise BI Analytics"), small),
        Paragraph(escape(template_dict.get("title") or "Business Intelligence Report"), h1),
        Paragraph(f"Generated {datetime.now():%Y-%m-%d %H:%M}", small),
        Spacer(1, 12),
    ]
    for blk in rendered_blocks:
        btype = blk.get("type", "text")
        if btype == "page_break":
            story.append(PageBreak())
        elif btype == "heading":
            story.append(Paragraph(escape(blk.get("text") or blk.get("title") or "Section"), h2))
        elif btype == "text":
            story.append(Paragraph(escape(blk.get("text") or ""), body))
            story.append(Spacer(1, 6))
        elif btype == "kpi":
            k = blk.get("kpi") or {}
            strip = _kpi_strip([(blk.get("title") or k.get("label") or "KPI", str(k.get("value", "—")))], accent_color=brand)
            if strip:
                story += [strip, Spacer(1, 8)]
        elif btype == "table" and blk.get("columns"):
            story.append(Paragraph(f"<b>{escape(blk.get('title') or 'Data Table')}</b>", body))
            story.append(Spacer(1, 4))
            story.append(_table(blk["columns"], blk.get("rows") or [], max_rows=20, header_color=brand))
            story.append(Spacer(1, 10))
        elif btype == "chart":
            story.append(Paragraph(f"<b>{escape(blk.get('title') or 'Visualization')}</b>", body))
            if blk.get("png_bytes"):
                img_buf = io.BytesIO(blk["png_bytes"])
                w, h = ImageReader(img_buf).getSize()
                img_buf.seek(0)
                width = min(16 * cm, psize[0] - 4 * cm)
                story += [Spacer(1, 4), Image(img_buf, width=width, height=width * h / w)]
            elif blk.get("columns") and blk.get("rows"):
                story.append(_table(blk["columns"], blk["rows"], max_rows=12, header_color=brand))
            story.append(Spacer(1, 10))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def export_rows_excel(sheets: list[tuple[str, list[str], list[dict]]]) -> bytes:
    """Export one or more tables to a styled .xlsx workbook in memory."""
    wb = openpyxl.Workbook()
    first = True
    header_fill = PatternFill(start_color="4F46E5", end_color="4F46E5", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for name, cols, rows in sheets:
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = (name or "Sheet")[:31]
        ws.append(cols)
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="left")
        for r in rows:
            ws.append([r.get(c, "") for c in cols])
        for col_idx, col_name in enumerate(cols, start=1):
            col_letter = openpyxl.utils.get_column_letter(col_idx)
            ws.column_dimensions[col_letter].width = max(14, min(36, len(str(col_name)) + 6))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _style_sheet_table(ws, start_row: int, cols: list[str], rows: list[list], currency_cols: set[int] = None):
    """Apply header styling, borders, zebra striping, currency/number formats, and auto-width."""
    currency_cols = currency_cols or set()
    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    hdr_fill = PatternFill(start_color="4F46E5", end_color="4F46E5", fill_type="solid")
    hdr_font = Font(color="FFFFFF", bold=True, size=10)
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    for c_idx, h in enumerate(cols, start=1):
        cell = ws.cell(row=start_row, column=c_idx, value=str(h))
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center" if c_idx - 1 in currency_cols else "left", vertical="center")
        cell.border = border

    for r_offset, row in enumerate(rows, start=1):
        r_idx = start_row + r_offset
        for c_idx in range(1, len(cols) + 1):
            val = row[c_idx - 1] if c_idx - 1 < len(row) else ""
            if val is None:
                val = ""
            elif isinstance(val, str) and val.strip() != "":
                try:
                    num_v = float(val.replace(",", "")) if "," in val and val.replace(",", "").replace(".", "", 1).lstrip("-").isdigit() else float(val)
                    if not (val.startswith("0") and len(val) > 1 and "." not in val):
                        val = int(num_v) if num_v.is_integer() and "." not in val else num_v
                except ValueError:
                    pass
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.border = border
            if r_offset % 2 == 0:
                cell.fill = zebra_fill
            if isinstance(val, (int, float)):
                if (c_idx - 1) in currency_cols:
                    cell.number_format = "₹#,##0.00"
                elif isinstance(val, float):
                    cell.number_format = "#,##0.00"
                else:
                    cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    max_col = max(1, len(cols))
    end_row = start_row + len(rows)
    ws.auto_filter.ref = f"A{start_row}:{get_column_letter(max_col)}{max(start_row, end_row)}"
    ws.freeze_panes = f"A{start_row + 1}"

    for c_idx in range(1, max_col + 1):
        max_len = len(str(cols[c_idx - 1]))
        for r_idx in range(start_row + 1, end_row + 1):
            v = ws.cell(row=r_idx, column=c_idx).value
            max_len = max(max_len, len(str(v or "")))
        ws.column_dimensions[get_column_letter(c_idx)].width = max(14, min(42, max_len + 5))


def build_chat_excel_workbook(path: str | Path, dataset_name: str, columns: list[str],
                              records: list[list], analysis_result: dict = None):
    """Build a multi-sheet styled Excel workbook (Raw Data, Statistical Summary, Analysis Results)."""
    wb = openpyxl.Workbook()
    ws_raw = wb.active
    ws_raw.title = "Raw Data"

    title_font = Font(size=14, bold=True, color="312E81")
    sub_font = Font(size=9, italic=True, color="64748B")

    currency_hints = ("expense", "cost", "price", "revenue", "amount", "salary", "budget", "spend", "fee", "income", "profit")
    currency_cols = {i for i, c in enumerate(columns) if any(h in str(c).lower() for h in currency_hints)}

    # Keep headers on Row 1 of Raw Data so pandas / BI Studio / LangGraph read exact columns cleanly
    _style_sheet_table(ws_raw, start_row=1, cols=columns, rows=records, currency_cols=currency_cols)

    # Sheet 2: Statistical Summary (Pandas) with worksheet title banner
    ws_stat = wb.create_sheet("Statistical Summary")
    ws_stat.cell(row=1, column=1, value=f"{dataset_name or 'AI Extracted Dataset'} — Statistical Summary").font = title_font
    ws_stat.cell(row=2, column=1, value=f"Generated {datetime.now():%Y-%m-%d %H:%M} · {len(records)} records × {len(columns)} columns").font = sub_font
    df = pd.DataFrame(records, columns=columns)
    for c in df.columns:
        coerced = pd.to_numeric(df[c], errors="coerce")
        if coerced.notna().sum() >= max(1, df[c].replace("", pd.NA).dropna().shape[0] * 0.7):
            df[c] = coerced

    stat_cols = ["Column", "Type", "Count", "Missing", "Sum", "Average", "Median", "Min", "Max"]
    stat_rows = []
    for c in df.columns:
        miss = int(df[c].replace("", pd.NA).isna().sum())
        if pd.api.types.is_numeric_dtype(df[c]):
            s = df[c].dropna()
            stat_rows.append([
                str(c), "Numeric", int(len(s)), miss,
                round(float(s.sum()), 2) if len(s) else 0,
                round(float(s.mean()), 2) if len(s) else 0,
                round(float(s.median()), 2) if len(s) else 0,
                round(float(s.min()), 2) if len(s) else 0,
                round(float(s.max()), 2) if len(s) else 0,
            ])
        else:
            s = df[c].replace("", pd.NA).dropna()
            stat_rows.append([str(c), "Categorical", int(len(s)), miss, "", "", "", f"{s.nunique()} unique", ""])
    _style_sheet_table(ws_stat, start_row=3, cols=stat_cols, rows=stat_rows)

    # Sheet 3: Analysis Results (when available)
    if analysis_result:
        ws_res = wb.create_sheet("Analysis Results")
        ws_res.cell(row=1, column=1, value=f"{dataset_name} — AI Analysis Results").font = title_font
        narr = analysis_result.get("narrative") or {}
        res_rows = [["Executive Summary", narr.get("executive_summary", "")]]
        for f in narr.get("key_findings") or []:
            res_rows.append(["Key Finding", f])
        for rec in narr.get("recommendations") or []:
            res_rows.append(["Recommendation", rec])
        for op_r in analysis_result.get("results") or []:
            if not op_r.get("skipped"):
                for f in op_r.get("facts") or []:
                    res_rows.append([op_r.get("title", "Analysis"), f])
        _style_sheet_table(ws_res, start_row=3, cols=["Section", "Insight / Computed Fact"], rows=res_rows)

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(path))
