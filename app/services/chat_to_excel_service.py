"""Conversational Data Extraction -> Excel Generation -> LangGraph Analysis Service."""
import json
import re
import uuid
from pathlib import Path

import pandas as pd
from werkzeug.utils import secure_filename

from ..agents.llm import GeminiClient, extract_json
from ..agents.schemas import ExtractedDataset
from ..extensions import db
from ..models import AnalysisRun, ChatDatasetSession, Dataset, Notification, utcnow
from ..tools.pdf_tools import build_chat_excel_workbook
from .file_service import MAX_COLS, MAX_ROWS
from .run_service import create_run, start_run

EXTRACT_SYSTEM = """You are an intelligent data extraction assistant (supporting English and Hinglish).
Convert the user's conversational text into clean, structured tabular JSON or update the existing table.
Rules:
1. NEVER invent or guess missing values. If a value is missing, put null in the record and explain it in missing_info and assistant_reply.
2. Preserve all numbers, names, classes, categories, and meanings accurately.
3. If the user asks to add/update/delete rows or add/rename columns, return the FULL updated columns and records arrays.
4. If the user asks to generate Excel, analyze data, find highest/lowest/average/total, or generate a PDF report on the existing dataset, keep columns and records unchanged and set action to "generate_excel", "analyze", or "generate_pdf" (and put their analytical question in analysis_prompt).
5. Output valid JSON ONLY."""

EXTRACT_PROMPT = """Current Dataset State:
- Name: {dataset_name}
- Columns: {columns}
- Records: {records}

User Message:
\"\"\"{message}\"\"\"

Return ONLY JSON matching this exact schema:
{{
  "dataset_name": "short descriptive title",
  "columns": ["Col1", "Col2"],
  "records": [["val1", 10]],
  "missing_info": ["optional missing data notes"],
  "action": "extract|add_records|update_record|add_column|rename_column|remove_record|generate_excel|analyze|generate_pdf|clarify",
  "analysis_prompt": "if action is analyze or generate_pdf, put the user question here, else null",
  "assistant_reply": "short helpful confirmation or clarification question"
}}"""


def get_or_create_chat_session(user_id: int) -> ChatDatasetSession:
    sess = ChatDatasetSession.query.filter_by(user_id=user_id).order_by(ChatDatasetSession.id.desc()).first()
    if sess is None:
        sess = ChatDatasetSession(
            user_id=user_id,
            dataset_name="Extracted Dataset",
            columns_json="[]",
            records_json="[]",
            missing_notes_json="[]",
            messages_json=json.dumps([{
                "role": "assistant",
                "content": "Hi! Tell me about your data in plain English or Hinglish (or paste notes/bullets). I will organize it into a structured table, generate Excel, and run AI analysis.",
            }]),
        )
        db.session.add(sess)
        db.session.commit()
    return sess


def reset_chat_session(user_id: int) -> ChatDatasetSession:
    sess = ChatDatasetSession(
        user_id=user_id,
        dataset_name="Extracted Dataset",
        columns_json="[]",
        records_json="[]",
        missing_notes_json="[]",
        messages_json=json.dumps([{
            "role": "assistant",
            "content": "Started a fresh session! Describe your records and I'll extract them into a table.",
        }]),
    )
    db.session.add(sess)
    db.session.commit()
    return sess


def validate_extracted_table(columns: list, records: list) -> dict:
    """Inspect extracted table with Pandas and return validation diagnostics."""
    if not columns or not records:
        return {
            "valid": False,
            "duplicates": 0,
            "missing_cells": 0,
            "numeric_cols": [],
            "categorical_cols": [],
            "warnings": ["No structured records extracted yet."],
        }
    clean_cols = [str(c).strip() or f"Column_{i + 1}" for i, c in enumerate(columns)]
    norm_rows = []
    for r in records:
        row = list(r) if isinstance(r, list) else [r]
        row = (row + [None] * len(clean_cols))[:len(clean_cols)]
        if any(v is not None and str(v).strip() != "" for v in row):
            norm_rows.append(row)

    df = pd.DataFrame(norm_rows, columns=clean_cols)
    num_cols, cat_cols = [], []
    missing_cells = 0
    for c in df.columns:
        s_clean = df[c].replace("", pd.NA)
        missing_cells += int(s_clean.isna().sum())
        coerced = pd.to_numeric(s_clean, errors="coerce")
        nonnull = int(s_clean.notna().sum())
        if nonnull > 0 and coerced.notna().sum() >= max(1, nonnull * 0.8):
            num_cols.append(str(c))
        else:
            cat_cols.append(str(c))

    dups = int(df.duplicated().sum())
    warnings = []
    if dups:
        warnings.append(f"{dups} duplicate record(s) detected.")
    if missing_cells:
        warnings.append(f"{missing_cells} missing cell(s) detected (left blank; not invented).")

    return {
        "valid": len(norm_rows) > 0 and len(clean_cols) > 0,
        "duplicates": dups,
        "missing_cells": missing_cells,
        "numeric_cols": num_cols,
        "categorical_cols": cat_cols,
        "warnings": warnings,
    }


def _parse_amount(text: str):
    if re.search(r"without spending|no money|\bfree\b|\b0\s*(?:rs|rupees|₹)|spend(?:s|ing)?\s*0\b|kharch\s*nahi", text, re.I):
        return 0
    m = re.search(r"(?:₹|rs\.?|rupees|rupaye)\s*(\d+(?:\.\d+)?)|\b(\d+(?:\.\d+)?)\s*(?:₹|rs\.?|rupees|rupaye|/-)", text, re.I)
    if m:
        val = float(m.group(1) or m.group(2))
        return int(val) if val.is_integer() else val
    m2 = re.search(r"(?:spends?|expense|paid|costs?|kharch)\s*(?:of|is|=|:)?\s*(\d+(?:\.\d+)?)", text, re.I)
    if m2:
        val = float(m2.group(1))
        return int(val) if val.is_integer() else val
    return None


def _parse_class(text: str):
    m = re.search(r"\bclass\s*[-]?\s*(\d+(?:st|nd|rd|th)?|[A-Za-z0-9]+)", text, re.I)
    if m:
        val = m.group(1)
        if val.isdigit():
            suf = {"1": "st", "2": "nd", "3": "rd"}.get(val if val not in ("11", "12", "13") else "", "th")
            return f"{val}{suf}"
        return val
    return None


def _parse_transport(text: str):
    modes = [
        (r"school\s*bus", "School Bus"),
        (r"public\s*bus|bus", "Public Bus"),
        (r"e[-\s]?rickshaw|rickshaw", "E-Rickshaw"),
        (r"auto(?:\s*rickshaw)?", "Auto"),
        (r"walk(?:s|ing)?|on\s*foot|paidal", "Walking"),
        (r"bicycle|cycle|bike", "Bicycle"),
        (r"metro|train", "Metro/Train"),
        (r"cab|taxi|car", "Cab"),
    ]
    for pat, label in modes:
        if re.search(rf"\b{pat}\b", text, re.I):
            return label
    return None


_STOP_NAMES = {"today", "i", "add", "another", "change", "update", "record", "records", "the", "a", "an",
               "please", "student", "students", "travel", "expense", "expenses", "data", "list", "info"}


def _parse_student_segment(seg: str):
    """Extract a structured record from a sentence/bullet about a student/person."""
    cls = _parse_class(seg)
    transport = _parse_transport(seg)
    expense = _parse_amount(seg)
    dist_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:km|kilometers?|kilometres?)", seg, re.I)
    dist = (int(float(dist_m.group(1))) if float(dist_m.group(1)).is_integer() else float(dist_m.group(1))) if dist_m else None

    if cls is None and transport is None and expense is None and dist is None:
        return None

    name = None
    m_name = re.search(r"(?:named|name\s+is)\s+([A-Za-z]+)", seg, re.I)
    if m_name:
        name = m_name.group(1).capitalize()
    else:
        m_start = re.match(r"^\s*(?:[-*•]\s*)?(?:ek\s+aur\s+student\s+)?([A-Z][a-zA-Z]+)\b", seg.strip())
        if m_start and m_start.group(1).lower() not in _STOP_NAMES:
            name = m_start.group(1)
    if not name or name.lower() in _STOP_NAMES:
        return None

    return {"name": name, "class": cls, "transport": transport, "expense": expense, "distance": dist}


def _heuristic_extract(message: str, cur_name: str, cur_cols: list, cur_recs: list) -> ExtractedDataset:
    """Deterministic English/Hinglish conversational extractor & updater used when Gemini is unavailable."""
    msg = message.strip()
    low = msg.lower()

    # 1. Explicit commands on existing dataset
    if cur_cols and cur_recs:
        if re.search(r"\b(generate|create|make|export)\b.*\bexcel\b", low):
            return ExtractedDataset(dataset_name=cur_name, columns=cur_cols, records=cur_recs,
                                    action="generate_excel", assistant_reply="Generating your styled Excel workbook now.")
        if re.search(r"\b(generate|create|make)\b.*\bpdf\b", low):
            return ExtractedDataset(dataset_name=cur_name, columns=cur_cols, records=cur_recs,
                                    action="generate_pdf", analysis_prompt=msg,
                                    assistant_reply="Running LangGraph analysis and generating your PDF report.")
        if re.search(r"\b(analy[sz]e|highest|lowest|maximum|minimum|average|total|compare|above|more than|working days|chart|graph)\b", low) and not re.search(r"\b(add|change|update|rename|delete|remove|spends|class)\b", low):
            return ExtractedDataset(dataset_name=cur_name, columns=cur_cols, records=cur_recs,
                                    action="analyze", analysis_prompt=msg,
                                    assistant_reply="Sending your extracted dataset to the LangGraph AI analysis pipeline.")

    # 2. Add column
    col_add = re.search(r"\badd\s+(?:a\s+|an\s+)?([a-zA-Z][a-zA-Z0-9_\s]{1,30}?)\s+column\b", msg, re.I)
    if col_add and cur_cols:
        new_col = col_add.group(1).strip().title().replace(" ", "_")
        if new_col not in cur_cols:
            cols = cur_cols + [new_col]
            recs = [r + [None] for r in cur_recs]
            return ExtractedDataset(
                dataset_name=cur_name, columns=cols, records=recs,
                missing_info=[f"Column '{new_col}' has empty values."],
                action="add_column",
                assistant_reply=f"{new_col} column added. Please provide {new_col.lower()} values or leave them blank.",
            )

    # 3. Rename column
    ren_m = re.search(r"\brename\s+(?:column\s+)?([A-Za-z0-9_ ]+?)\s+to\s+([A-Za-z0-9_ ]+)", msg, re.I)
    if ren_m and cur_cols:
        old_c, new_c = ren_m.group(1).strip(), ren_m.group(2).strip()
        cols = [new_c if c.lower() == old_c.lower() else c for c in cur_cols]
        return ExtractedDataset(dataset_name=cur_name, columns=cols, records=cur_recs,
                                action="rename_column", assistant_reply=f"Renamed column '{old_c}' to '{new_c}'.")

    # 4. Update existing record (e.g. "Change Rahul's expense from ₹30 to ₹35" or "Rahul ka expense 35 kar do")
    upd_m = re.search(r"\b(change|update|set|edit|modify)\b", low)
    if upd_m and cur_cols and cur_recs:
        new_amt = None
        to_m = re.search(r"\bto\s*[₹rs.\s]*(\d+(?:\.\d+)?)", low)
        if to_m:
            new_amt = float(to_m.group(1))
        else:
            nums = re.findall(r"[₹]?\s*(\d+(?:\.\d+)?)", low)
            if nums:
                new_amt = float(nums[-1])
        if new_amt is not None:
            val = int(new_amt) if new_amt.is_integer() else new_amt
            updated = [list(r) for r in cur_recs]
            exp_idx = next((i for i, c in enumerate(cur_cols) if any(k in c.lower() for k in ("expense", "amount", "cost", "spend", "price"))), len(cur_cols) - 1)
            for r in updated:
                if any(str(cell).lower() in low for cell in r if cell is not None and len(str(cell)) >= 3):
                    r[exp_idx] = val
                    return ExtractedDataset(dataset_name=cur_name, columns=cur_cols, records=updated,
                                            action="update_record",
                                            assistant_reply=f"Updated {r[0]}'s {cur_cols[exp_idx]} to {val}.")

    # 5. Delete/Remove record
    if re.search(r"\b(remove|delete)\b", low) and cur_cols and cur_recs:
        kept = [r for r in cur_recs if not any(str(cell).lower() in low for cell in r if cell is not None and len(str(cell)) >= 3)]
        if len(kept) < len(cur_recs):
            return ExtractedDataset(dataset_name=cur_name, columns=cur_cols, records=kept,
                                    action="remove_record",
                                    assistant_reply=f"Removed {len(cur_recs) - len(kept)} matching record(s).")

    # 6. Extract new or additional records from sentences / bullets
    chunks = [s.strip() for s in re.split(r"[.\n;]+", msg) if s.strip()]
    parsed = [p for ch in chunks if (p := _parse_student_segment(ch))]
    if parsed:
        has_dist = any(p["distance"] is not None for p in parsed) or any("distance" in c.lower() for c in cur_cols)
        if cur_cols and cur_recs:
            cols = list(cur_cols)
            recs = [list(r) for r in cur_recs]
            missing = []
            for p in parsed:
                row = []
                for c in cols:
                    cl = c.lower()
                    if "name" in cl or "student" in cl:
                        row.append(p["name"])
                    elif "class" in cl:
                        row.append(p["class"])
                    elif "transport" in cl or "mode" in cl:
                        row.append(p["transport"])
                    elif "expense" in cl or "spend" in cl or "cost" in cl or "amount" in cl:
                        row.append(p["expense"])
                    elif "distance" in cl:
                        row.append(p["distance"])
                    else:
                        row.append(None)
                if any(v is None for v in row):
                    missing.append(f"Some fields for {p['name']} are blank.")
                recs.append(row)
            names = ", ".join(p["name"] for p in parsed)
            return ExtractedDataset(
                dataset_name=cur_name, columns=cols, records=recs, missing_info=missing,
                action="add_records",
                assistant_reply=f"Added {len(parsed)} record(s) ({names}) to the dataset.",
            )

        cols = ["Student_Name", "Class", "Transport_Mode", "Daily_Expense"]
        if has_dist:
            cols.append("Distance_KM")
        recs = []
        missing = []
        for p in parsed:
            row = [p["name"], p["class"], p["transport"], p["expense"]]
            if has_dist:
                row.append(p["distance"])
            if any(v is None for v in row):
                missing.append(f"Missing field(s) for {p['name']} left blank.")
            recs.append(row)
        dname = "Student Travel Expenses" if "travel" in low or "school" in low or "student" in low else "Extracted Dataset"
        return ExtractedDataset(
            dataset_name=dname, columns=cols, records=recs, missing_info=missing,
            action="extract",
            assistant_reply=f"Extracted {len(recs)} records into '{dname}'. Review the preview on the right, edit if needed, or click Confirm & Generate Excel.",
        )

    # 7. Generic key: value / comma-separated lines fallback
    lines = [ln.strip() for ln in msg.splitlines() if ln.strip()]
    if len(lines) >= 2 and all("," in ln for ln in lines):
        split_rows = [[x.strip() for x in ln.split(",")] for ln in lines]
        cols = split_rows[0]
        recs = split_rows[1:]
        return ExtractedDataset(
            dataset_name=cur_name or "Extracted Dataset", columns=cols, records=recs,
            action="extract", assistant_reply=f"Extracted {len(recs)} comma-separated records.",
        )

    return ExtractedDataset(
        dataset_name=cur_name, columns=cur_cols, records=cur_recs,
        action="clarify",
        assistant_reply="Could you share specific records (names, categories, numbers) or tell me what change to make to the current table?",
    )


def _normalize_extracted(ext: ExtractedDataset):
    cols = [str(c).strip() or f"Col_{i + 1}" for i, c in enumerate(ext.columns)]
    # Deduplicate column names cleanly
    seen = {}
    unique_cols = []
    for c in cols:
        cnt = seen.get(c.lower(), 0) + 1
        seen[c.lower()] = cnt
        unique_cols.append(c if cnt == 1 else f"{c}_{cnt}")

    recs = []
    for r in ext.records:
        row = list(r) if isinstance(r, list) else [r]
        row = (row + [None] * len(unique_cols))[:len(unique_cols)]
        if any(v is not None and str(v).strip() != "" for v in row):
            recs.append(row)
    return unique_cols[:MAX_COLS], recs[:MAX_ROWS]


def generate_session_excel(sess: ChatDatasetSession, storage_dir: str) -> dict:
    """Validate extracted data, save styled .xlsx workbook, and register Dataset in DB."""
    cols = json.loads(sess.columns_json or "[]")
    recs = json.loads(sess.records_json or "[]")
    val = validate_extracted_table(cols, recs)
    if not val["valid"]:
        raise ValueError("Cannot generate Excel: please extract or enter at least one valid record first.")

    uploads_dir = Path(storage_dir) / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = Path(secure_filename(sess.dataset_name or "extracted_dataset") or "extracted_dataset").stem
    xlsx_path = uploads_dir / f"{uuid.uuid4().hex}.xlsx"

    analysis_res = None
    if sess.run_id:
        run_obj = db.session.get(AnalysisRun, sess.run_id)
        if run_obj and run_obj.status == "completed":
            analysis_res = run_obj.result()

    build_chat_excel_workbook(xlsx_path, sess.dataset_name or "Extracted Dataset", cols, recs, analysis_result=analysis_res)
    size = xlsx_path.stat().st_size if xlsx_path.exists() else 0

    ds = db.session.get(Dataset, sess.dataset_id) if sess.dataset_id else None
    if ds and ds.user_id == sess.user_id:
        if ds.stored_path and Path(ds.stored_path) != xlsx_path:
            try:
                Path(ds.stored_path).unlink(missing_ok=True)
            except OSError:
                pass
        ds.original_name = f"{safe_stem}.xlsx"
        ds.stored_path = str(xlsx_path)
        ds.n_rows = len(recs)
        ds.n_cols = len(cols)
        ds.file_size = size
        ds.file_type = "xlsx"
        ds.status = "ready"
    else:
        ds = Dataset(
            user_id=sess.user_id,
            original_name=f"{safe_stem}.xlsx",
            stored_path=str(xlsx_path),
            n_rows=len(recs),
            n_cols=len(cols),
            file_size=size,
            file_type="xlsx",
            status="ready",
        )
        db.session.add(ds)
        db.session.flush()

    sess.dataset_id = ds.id
    sess.excel_path = str(xlsx_path)
    sess.validated = True
    sess.updated_at = utcnow()
    db.session.add(Notification(
        user_id=sess.user_id,
        title="Excel generated from chat",
        message=f"{ds.original_name} ({len(recs)} rows × {len(cols)} columns) is ready.",
        kind="success",
        link="/datasets",
    ))
    db.session.commit()
    return {"dataset": ds.to_dict(), "validation": val, "session": sess.to_dict()}


def trigger_session_analysis(app, sess: ChatDatasetSession, prompt: str) -> dict:
    """Ensure Excel Dataset is generated, then launch the existing LangGraph multi-agent run."""
    if sess.validated and sess.dataset_id and sess.excel_path and Path(sess.excel_path).exists():
        ds = db.session.get(Dataset, sess.dataset_id)
    else:
        info = generate_session_excel(sess, app.config["STORAGE"])
        ds = db.session.get(Dataset, info["dataset"]["id"])
    clean_prompt = (prompt or "").strip() or (
        "Analyze this dataset, show summary statistics, highest and lowest values, group comparisons, "
        "correlations, anomalies, and generate a PDF report."
    )
    run = create_run(sess.user_id, ds, clean_prompt)
    sess.run_id = run.id
    sess.updated_at = utcnow()
    db.session.commit()
    start_run(app, run.id)
    return {"run_id": run.id, "dataset": ds.to_dict(), "session": sess.to_dict()}


def process_chat_message(app, user_id: int, message: str) -> dict:
    """Handle one conversational turn: extract/update data, validate, and optionally trigger Excel/Analysis."""
    msg = (message or "").strip()
    if not msg:
        raise ValueError("Please type a message describing your data or request.")

    sess = get_or_create_chat_session(user_id)
    cur_cols = json.loads(sess.columns_json or "[]")
    cur_recs = json.loads(sess.records_json or "[]")
    messages = json.loads(sess.messages_json or "[]")
    messages.append({"role": "user", "content": msg})

    extracted = None
    llm = GeminiClient()
    if llm.available:
        try:
            raw = llm.generate(
                EXTRACT_PROMPT.format(
                    dataset_name=sess.dataset_name,
                    columns=json.dumps(cur_cols),
                    records=json.dumps(cur_recs[:60]),
                    message=msg,
                ),
                system=EXTRACT_SYSTEM,
                json_mode=True,
                retries=1,
            )
            extracted = ExtractedDataset.model_validate(json.loads(extract_json(raw)))
        except Exception:
            extracted = None

    if extracted is None:
        extracted = _heuristic_extract(msg, sess.dataset_name, cur_cols, cur_recs)

    cols, recs = _normalize_extracted(extracted)
    if cols and recs:
        sess.dataset_name = (extracted.dataset_name or sess.dataset_name or "Extracted Dataset")[:160]
        sess.columns_json = json.dumps(cols)
        sess.records_json = json.dumps(recs)
        sess.validated = False
    elif extracted.action in ("add_column", "rename_column") and cols:
        sess.columns_json = json.dumps(cols)
        sess.records_json = json.dumps(recs)
        sess.validated = False

    sess.missing_notes_json = json.dumps(extracted.missing_info or [])
    reply = extracted.assistant_reply or "Dataset preview updated."
    if extracted.missing_info and all(m not in reply for m in extracted.missing_info):
        reply += "\n\nNote: " + " ".join(extracted.missing_info)

    run_id = None
    excel_generated = False
    if extracted.action == "generate_excel" and cols and recs:
        generate_session_excel(sess, app.config["STORAGE"])
        excel_generated = True
        reply = f"Excel workbook generated for '{sess.dataset_name}' ({len(recs)} rows × {len(cols)} columns)."
    elif extracted.action in ("analyze", "generate_pdf") and cols and recs:
        ap = extracted.analysis_prompt or msg
        if extracted.action == "generate_pdf" and "pdf" not in ap.lower():
            ap += " and generate a PDF report."
        res = trigger_session_analysis(app, sess, ap)
        run_id = res["run_id"]
        excel_generated = True
        reply = f"Excel generated and sent to the LangGraph multi-agent pipeline (Run #{run_id})."

    messages.append({"role": "assistant", "content": reply})
    sess.messages_json = json.dumps(messages[-50:])
    sess.updated_at = utcnow()
    db.session.commit()

    val = validate_extracted_table(json.loads(sess.columns_json), json.loads(sess.records_json))
    return {
        "session": sess.to_dict(),
        "validation": val,
        "action": extracted.action,
        "excel_generated": excel_generated,
        "run_id": run_id,
    }


def update_preview_data(sess: ChatDatasetSession, dataset_name: str, columns: list, records: list) -> dict:
    """Persist user edits made directly in the editable preview grid."""
    cols = [str(c).strip() for c in (columns or [])]
    if not cols or any(not c for c in cols):
        raise ValueError("Column names cannot be empty.")
    if len({c.lower() for c in cols}) != len(cols):
        raise ValueError("Column names must be unique.")

    clean_recs = []
    for r in (records or []):
        row = list(r) if isinstance(r, list) else []
        row = (row + [None] * len(cols))[:len(cols)]
        if any(v is not None and str(v).strip() != "" for v in row):
            clean_recs.append([None if (v is None or str(v).strip() == "") else v for v in row])

    if not clean_recs:
        raise ValueError("Please keep at least one non-empty row.")

    sess.dataset_name = (dataset_name or sess.dataset_name or "Extracted Dataset").strip()[:160]
    sess.columns_json = json.dumps(cols)
    sess.records_json = json.dumps(clean_recs)
    sess.validated = False
    sess.updated_at = utcnow()
    db.session.commit()
    return {"session": sess.to_dict(), "validation": validate_extracted_table(cols, clean_recs)}
