import json
import os
import re
import uuid
from pathlib import Path

import pandas as pd
from pypdf import PdfReader
from werkzeug.utils import secure_filename

from ..extensions import db
from ..models import AnalysisRun, CalculatedField, ChatMessage, Dataset, Notification, TableRelationship

ALLOWED = {"csv", "xlsx", "pdf", "json"}
MAX_ROWS = 200_000
MAX_COLS = 200


class FileValidationError(Exception):
    pass


def _detect_sep(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        first = f.readline()
    counts = {s: first.count(s) for s in [",", ";", "\t", "|"]}
    best = max(counts, key=counts.get)
    return best if counts[best] else ","


def _extract_pdf_data(path: str):
    """Extract text and structured table/line rows from a PDF file."""
    reader = PdfReader(path)
    pages_text = []
    rows = []
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if not txt:
            continue
        pages_text.append(f"--- Page {idx} ---\n{txt}")
        for line_no, line in enumerate(txt.splitlines(), start=1):
            clean_line = line.strip()
            if not clean_line:
                continue
            nums = re.findall(r"[-+]?\$?\d[\d,]*\.?\d*", clean_line)
            val = None
            if nums:
                try:
                    val = float(nums[-1].replace("$", "").replace(",", ""))
                except ValueError:
                    val = None
            rows.append({
                "Page": idx,
                "Line": line_no,
                "Content": clean_line[:300],
                "NumericValue": val,
            })
    full_text = "\n\n".join(pages_text)
    if not full_text.strip() or not rows:
        raise FileValidationError("This PDF contains no extractable text or table data.")
    df = pd.DataFrame(rows)
    return df, full_text


def load_dataframe(path) -> pd.DataFrame:
    """Load a CSV, XLSX (first sheet), JSON, or PDF into a DataFrame."""
    p = str(path)
    low = p.lower()
    if low.endswith(".xlsx"):
        return pd.read_excel(p, engine="openpyxl")
    if low.endswith(".json"):
        with open(p, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for key in ("data", "records", "rows", "items"):
                if isinstance(raw.get(key), list):
                    raw = raw[key]
                    break
        df = pd.DataFrame(raw) if isinstance(raw, list) else pd.json_normalize(raw)
        return df
    if low.endswith(".pdf"):
        df, _ = _extract_pdf_data(p)
        return df
    sep = _detect_sep(p)
    last = None
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return pd.read_csv(p, sep=sep, encoding=enc)
        except UnicodeDecodeError as e:
            last = e
    raise last


def save_upload(file, user_id: int, storage_dir: str):
    """Validate, store and register an uploaded dataset. Returns (Dataset, preview)."""
    if file is None or not file.filename:
        raise FileValidationError("No file selected.")
    ext = os.path.splitext(file.filename)[1].lower().lstrip(".")
    if ext not in ALLOWED:
        raise FileValidationError("Unsupported file type. Please upload a .csv, .xlsx, .pdf, or .json file.")

    head = file.stream.read(4096)
    file.stream.seek(0)
    if not head:
        raise FileValidationError("The file is empty.")
    if ext == "xlsx" and not head.startswith(b"PK"):
        raise FileValidationError("This file is not a valid Excel (.xlsx) workbook.")
    if ext == "pdf" and not head.startswith(b"%PDF"):
        raise FileValidationError("This file is not a valid PDF document.")
    if ext in ("csv", "json") and b"\x00" in head:
        raise FileValidationError(f"This file does not look like a text {ext.upper()} file.")

    display = secure_filename(file.filename) or f"dataset.{ext}"
    uploads_dir = Path(storage_dir) / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    path = uploads_dir / f"{uuid.uuid4().hex}.{ext}"
    file.save(path)
    extracted_text = None
    try:
        if ext == "pdf":
            df, extracted_text = _extract_pdf_data(str(path))
        else:
            df = load_dataframe(path)
        if df.empty or df.shape[1] == 0:
            raise FileValidationError("The file contains no data rows.")
        if len(df) > MAX_ROWS:
            raise FileValidationError(f"Too many rows ({len(df):,}). Limit is {MAX_ROWS:,}.")
        if df.shape[1] > MAX_COLS:
            raise FileValidationError(f"Too many columns ({df.shape[1]}). Limit is {MAX_COLS}.")
    except FileValidationError:
        path.unlink(missing_ok=True)
        raise
    except Exception as e:
        path.unlink(missing_ok=True)
        raise FileValidationError(f"Could not read the file: {str(e)[:150]}")

    size = path.stat().st_size if path.exists() else 0
    ds = Dataset(
        user_id=user_id,
        original_name=display,
        stored_path=str(path),
        n_rows=len(df),
        n_cols=df.shape[1],
        file_size=size,
        file_type=ext,
        status="ready",
        extracted_text=extracted_text,
    )
    db.session.add(ds)
    db.session.flush()
    db.session.add(Notification(
        user_id=user_id,
        title="Dataset uploaded",
        message=f"{display} ({len(df):,} rows × {df.shape[1]} columns) is ready for analysis.",
        kind="success",
        link="/datasets",
    ))
    db.session.commit()
    head_df = df.head(5).fillna("").astype(str)
    preview = {"columns": [str(c) for c in head_df.columns], "rows": head_df.values.tolist()}
    return ds, preview


def save_manual_dataset(name: str, columns: list, rows: list, user_id: int, storage_dir: str):
    """Validate manual table data, convert to DataFrame, persist as CSV, and register Dataset."""
    if not isinstance(columns, list) or not columns:
        raise FileValidationError("At least one column is required.")
    if len(columns) > MAX_COLS:
        raise FileValidationError(f"Too many columns ({len(columns)}). Limit is {MAX_COLS}.")

    clean_cols = []
    seen = set()
    for col in columns:
        c = str(col or "").strip()
        if not c:
            raise FileValidationError("Column names cannot be empty.")
        if c.lower() in seen:
            raise FileValidationError(f"Duplicate column name: '{c}'.")
        seen.add(c.lower())
        clean_cols.append(c)

    if not isinstance(rows, list) or not rows:
        raise FileValidationError("Please enter at least one row of data.")
    if len(rows) > MAX_ROWS:
        raise FileValidationError(f"Too many rows ({len(rows):,}). Limit is {MAX_ROWS:,}.")

    normalized_rows = []
    for r in rows:
        if isinstance(r, dict):
            vals = [r.get(c, "") for c in clean_cols]
        elif isinstance(r, list):
            vals = [r[i] if i < len(r) else "" for i in range(len(clean_cols))]
        else:
            continue
        if any(str(v).strip() != "" for v in vals if v is not None):
            normalized_rows.append([None if (v is None or str(v).strip() == "") else str(v).strip() for v in vals])

    if not normalized_rows:
        raise FileValidationError("All rows are empty. Enter at least one valid data record.")

    df = pd.DataFrame(normalized_rows, columns=clean_cols)
    base_name = secure_filename((name or "").strip()) or "manual_dataset"
    if not base_name.lower().endswith(".csv"):
        base_name = f"{Path(base_name).stem}.csv"

    uploads_dir = Path(storage_dir) / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    path = uploads_dir / f"{uuid.uuid4().hex}.csv"
    df.to_csv(path, index=False)

    size = path.stat().st_size if path.exists() else 0
    ds = Dataset(
        user_id=user_id,
        original_name=base_name,
        stored_path=str(path),
        n_rows=len(df),
        n_cols=df.shape[1],
        file_size=size,
        file_type="manual",
        status="ready",
    )
    db.session.add(ds)
    db.session.flush()
    db.session.add(Notification(
        user_id=user_id,
        title="Manual dataset saved",
        message=f"{base_name} ({len(df):,} rows × {df.shape[1]} columns) saved from Manual Data Entry.",
        kind="success",
        link="/datasets",
    ))
    db.session.commit()
    head_df = df.head(5).fillna("").astype(str)
    preview = {"columns": [str(c) for c in head_df.columns], "rows": head_df.values.tolist()}
    return ds, preview


def get_dataset_schema(ds: Dataset):
    """Return column names, inferred roles (dimension/measure/date), and unique sample values."""
    from ..tools.cleaning_tools import clean_dataframe

    df_raw = load_dataframe(ds.stored_path)
    df, rep = clean_dataframe(df_raw)
    cols = []
    for c in df.columns:
        ctype = rep["columns"].get(c, "text")
        role = "date" if ctype == "date" else ("measure" if ctype == "number" else "dimension")
        uniques = []
        if role == "dimension" and df[c].nunique(dropna=True) <= 50:
            uniques = [str(v) for v in df[c].dropna().unique()[:25]]
        cols.append({
            "name": str(c),
            "dtype": ctype,
            "role": role,
            "nunique": int(df[c].nunique(dropna=True)),
            "missing": int(df_raw[c].isna().sum()) if c in df_raw.columns else 0,
            "samples": uniques[:10],
        })
    return {
        "dataset": ds.to_dict(),
        "columns": cols,
        "rows": len(df),
        "extracted_text": (ds.extracted_text or "")[:4000] if ds.extracted_text else None,
    }


def query_dataset_preview(ds: Dataset, page=1, per_page=25, search="", sort_col="", sort_dir="asc",
                          filter_col="", filter_val=""):
    """Search, filter, sort, and paginate rows of a Dataset safely."""
    df = load_dataframe(ds.stored_path)
    df.columns = [str(c).strip() for c in df.columns]

    if filter_col and filter_col in df.columns and filter_val != "":
        mask = df[filter_col].astype(str).str.lower() == str(filter_val).lower()
        df = df[mask]

    if search:
        q = str(search).strip().lower()
        mask = df.apply(lambda col: col.astype(str).str.lower().str.contains(q, regex=False, na=False)).any(axis=1)
        df = df[mask]

    if sort_col and sort_col in df.columns:
        asc = str(sort_dir).lower() != "desc"
        df = df.sort_values(by=sort_col, ascending=asc, kind="mergesort", na_position="last")

    total = len(df)
    per_page = max(5, min(int(per_page or 25), 100))
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(int(page or 1), total_pages))
    start = (page - 1) * per_page
    slice_df = df.iloc[start:start + per_page].fillna("")
    rows = [{str(c): (v.isoformat() if hasattr(v, "isoformat") else str(v)) for c, v in row.items()}
            for row in slice_df.to_dict(orient="records")]

    filter_options = {}
    for c in df.columns[:12]:
        if df[c].nunique(dropna=True) <= 25:
            filter_options[str(c)] = sorted([str(x) for x in df[c].dropna().unique()[:25]])

    return {
        "columns": [str(c) for c in df.columns],
        "rows": rows,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
        "filter_options": filter_options,
    }


def delete_dataset(ds: Dataset):
    """Delete a dataset and its dependent runs/relationships/files."""
    runs = AnalysisRun.query.filter_by(dataset_id=ds.id).all()
    for r in runs:
        for p in (r.cleaned_path, r.report_path):
            if p:
                Path(p).unlink(missing_ok=True)
        db.session.delete(r)
    TableRelationship.query.filter(
        (TableRelationship.left_dataset_id == ds.id) | (TableRelationship.right_dataset_id == ds.id)
    ).delete(synchronize_session=False)
    CalculatedField.query.filter_by(dataset_id=ds.id).delete(synchronize_session=False)
    ChatMessage.query.filter_by(dataset_id=ds.id).update({"dataset_id": None}, synchronize_session=False)
    if ds.stored_path:
        Path(ds.stored_path).unlink(missing_ok=True)
    db.session.delete(ds)
    db.session.commit()
