"""Deterministic data-cleaning operations (no LLM involved)."""
import re
import warnings

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_datetime64_any_dtype, is_numeric_dtype, is_object_dtype, is_string_dtype


def is_text(s: pd.Series) -> bool:
    """True for text columns on both pandas 2 (object) and pandas 3 (str)."""
    return (is_object_dtype(s) or is_string_dtype(s)) and not is_numeric_dtype(s) and not is_datetime64_any_dtype(s) and not is_bool_dtype(s)

MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "-", "--", "?", "missing"}
DATE_HINTS = ("date", "time", "day", "month", "created", "timestamp")


def _to_number(s: pd.Series) -> pd.Series:
    t = s.astype(str).str.strip().str.replace(r"[,$€£₹%\s]", "", regex=True)
    t = t.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    return pd.to_numeric(t, errors="coerce")


def _has_leading_zero_codes(s: pd.Series) -> bool:
    v = s.dropna().astype(str)
    return bool(v.str.match(r"^0\d+$").any())


def clean_dataframe(df: pd.DataFrame):
    """Return (cleaned_df, report)."""
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    rows_raw = len(df)
    df = df.dropna(how="all").dropna(axis=1, how="all")
    empty_rows_removed = rows_raw - len(df)

    # 1. normalise text + missing tokens
    for c in df.columns:
        if is_text(df[c]):
            s = df[c].astype("string").str.strip()
            s = s.mask(s.str.lower().isin(MISSING_TOKENS))
            df[c] = s.astype(object).where(s.notna(), np.nan)

    # 2. infer types
    type_changes = []
    for c in list(df.columns):
        if is_numeric_dtype(df[c]) or is_datetime64_any_dtype(df[c]):
            continue
        nonnull = df[c].dropna()
        if nonnull.empty:
            continue
        if not _has_leading_zero_codes(df[c]):
            num = _to_number(nonnull)
            if num.notna().mean() >= 0.9:
                invalid = int(num.isna().sum())
                df[c] = _to_number(df[c].where(df[c].notna(), None))
                type_changes.append({"column": c, "from": "text", "to": "number", "invalid_coerced": invalid})
                continue
        sample = nonnull.astype(str)
        if sample.str.contains(r"\d").all() and sample.str.contains(r"[-/.:]|[A-Za-z]{3}").all():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                parsed = pd.to_datetime(sample, errors="coerce", format="mixed")
            ratio = parsed.notna().mean()
            hinted = any(h in c.lower() for h in DATE_HINTS)
            if ratio >= 0.9 or (hinted and ratio >= 0.7):
                invalid = int(parsed.isna().sum())
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    df[c] = pd.to_datetime(df[c], errors="coerce", format="mixed")
                type_changes.append({"column": c, "from": "text", "to": "date", "invalid_coerced": invalid})

    # 3. duplicates
    dups = int(df.duplicated().sum())
    df = df.drop_duplicates().reset_index(drop=True)

    # 4. missing values
    missing_before, filled = {}, {}
    for c in df.columns:
        n = int(df[c].isna().sum())
        if n == 0:
            continue
        missing_before[c] = n
        if is_numeric_dtype(df[c]):
            med = df[c].median()
            if pd.notna(med):
                df[c] = df[c].fillna(med)
                filled[c] = {"count": n, "method": f"median ({med:,.2f})"}
        elif is_datetime64_any_dtype(df[c]):
            filled[c] = {"count": 0, "method": "left empty (dates are not guessed)"}
        else:
            df[c] = df[c].fillna("Unknown")
            filled[c] = {"count": n, "method": "'Unknown'"}

    # 5. outliers (flagged, never removed)
    outliers = {}
    for c in df.columns:
        if is_numeric_dtype(df[c]) and df[c].nunique() > 5:
            q1, q3 = df[c].quantile([0.25, 0.75])
            iqr = q3 - q1
            if iqr > 0:
                k = int(((df[c] < q1 - 1.5 * iqr) | (df[c] > q3 + 1.5 * iqr)).sum())
                if k:
                    outliers[c] = k

    def label(col):
        if is_datetime64_any_dtype(df[col]):
            return "date"
        return "number" if is_numeric_dtype(df[col]) else "text"

    report = {
        "rows_raw": rows_raw,
        "rows_after": len(df),
        "empty_rows_removed": empty_rows_removed,
        "duplicates_removed": dups,
        "missing_before": missing_before,
        "missing_handling": filled,
        "type_changes": type_changes,
        "outliers_flagged": outliers,
        "datetime_columns": [c for c in df.columns if is_datetime64_any_dtype(df[c])],
        "columns": {c: label(c) for c in df.columns},
    }
    return df, report
