"""Extensible Data Connectors & Secure Read-Only SQL Workspace."""
import re
import sqlite3
import time
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, inspect, text

from ..extensions import db
from ..models import DataSource, Dataset, QueryHistory
from .file_service import load_dataframe

CONNECTOR_TYPES = [
    {"type": "csv", "label": "CSV File", "status": "supported"},
    {"type": "xlsx", "label": "Excel (.xlsx)", "status": "supported"},
    {"type": "pdf", "label": "PDF Document", "status": "supported"},
    {"type": "json", "label": "JSON File", "status": "supported"},
    {"type": "sqlite", "label": "SQLite Database", "status": "supported"},
    {"type": "mysql", "label": "MySQL", "status": "supported"},
    {"type": "postgresql", "label": "PostgreSQL", "status": "supported"},
    {"type": "google_sheets", "label": "Google Sheets (Connector Ready)", "status": "extensible"},
]

_FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|truncate|attach|detach|grant|revoke|exec|execute|call|merge|copy|load_extension)\b",
    re.I,
)
_ALLOWED_START = re.compile(r"^\s*(select|with|pragma\s+table_info|show|describe|explain)\b", re.I)


class SQLSecurityError(ValueError):
    pass


def validate_readonly_sql(sql: str) -> str:
    """Ensure only single read-only SELECT/WITH/PRAGMA/SHOW/DESCRIBE statements execute."""
    if not sql or not sql.strip():
        raise SQLSecurityError("SQL query cannot be empty.")
    cleaned = sql.strip().rstrip(";").strip()
    if ";" in cleaned:
        raise SQLSecurityError("Multiple SQL statements are not permitted.")
    if "--" in cleaned or "/*" in cleaned:
        # Strip harmless comments or disallow obfuscation; strip line comments safely
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("--")]
        cleaned = "\n".join(lines).strip()
    if not _ALLOWED_START.match(cleaned):
        raise SQLSecurityError("Only read-only SELECT / WITH / SHOW / DESCRIBE / PRAGMA queries are allowed.")
    if _FORBIDDEN_SQL.search(cleaned):
        raise SQLSecurityError("Mutating or DDL SQL keywords (INSERT/UPDATE/DELETE/DROP/ALTER/CREATE) are blocked.")
    return cleaned


def _sanitize_table_name(name: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_]+", "_", Path(name).stem).strip("_").lower() or "dataset"
    if base[0].isdigit():
        base = "t_" + base
    cand = base
    i = 2
    while cand in used:
        cand = f"{base}_{i}"
        i += 1
    used.add(cand)
    return cand


def _build_datasets_sqlite(user_id: int):
    """Load the user's uploaded datasets into an isolated in-memory SQLite connection."""
    conn = sqlite3.connect(":memory:")
    datasets = Dataset.query.filter_by(user_id=user_id).order_by(Dataset.id.desc()).all()
    tables = []
    used = set()
    for ds in datasets:
        tname = _sanitize_table_name(ds.original_name, used)
        try:
            df = load_dataframe(ds.stored_path)
            df.columns = [re.sub(r"[^A-Za-z0-9_]+", "_", str(c).strip()).strip("_") or f"col_{idx}"
                          for idx, c in enumerate(df.columns)]
            df.to_sql(tname, conn, index=False, if_exists="replace")
            tables.append({"table": tname, "dataset_id": ds.id, "source_name": ds.original_name,
                           "columns": [{"name": str(c), "type": str(df[c].dtype)} for c in df.columns],
                           "rows": len(df)})
        except Exception:
            continue
    return conn, tables


def _build_external_engine(source: DataSource):
    cfg = source.config()
    ctype = source.connector_type.lower()
    if ctype == "sqlite":
        path = (cfg.get("path") or "").strip()
        if not path or not Path(path).exists():
            raise ValueError("SQLite database file not found.")
        return create_engine(f"sqlite:///{path}?mode=ro", connect_args={"uri": True})
    if ctype == "mysql":
        host = cfg.get("host", "localhost")
        port = int(cfg.get("port") or 3306)
        database = cfg.get("database", "")
        username = cfg.get("username", "")
        password = cfg.get("password", "")
        return create_engine(f"mysql+pymysql://{username}:{password}@{host}:{port}/{database}", pool_pre_ping=True)
    if ctype == "postgresql":
        host = cfg.get("host", "localhost")
        port = int(cfg.get("port") or 5432)
        database = cfg.get("database", "")
        username = cfg.get("username", "")
        password = cfg.get("password", "")
        return create_engine(f"postgresql+psycopg2://{username}:{password}@{host}:{port}/{database}", pool_pre_ping=True)
    if ctype == "google_sheets":
        raise ValueError("Google Sheets connector architecture is registered; configure OAuth/API credentials to activate.")
    raise ValueError(f"Connector type '{ctype}' is managed through Dataset Uploads.")


def test_data_source(source: DataSource) -> tuple[bool, str]:
    try:
        eng = _build_external_engine(source)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "Connection successful."
    except ModuleNotFoundError as e:
        return False, f"Database driver not installed ({e.name}). Install it to enable live queries."
    except Exception as e:
        return False, str(e)[:200]


def get_workspace_schema(user_id: int, data_source_id: int = None) -> dict:
    if not data_source_id:
        conn, tables = _build_datasets_sqlite(user_id)
        conn.close()
        return {"source_label": "Uploaded Datasets (In-Memory SQLite)", "tables": tables}
    src = db.session.get(DataSource, data_source_id)
    if not src or src.user_id != user_id:
        raise ValueError("Data source not found.")
    eng = _build_external_engine(src)
    insp = inspect(eng)
    tables = []
    for t in insp.get_table_names()[:50]:
        cols = [{"name": c["name"], "type": str(c["type"])} for c in insp.get_columns(t)]
        tables.append({"table": t, "columns": cols})
    return {"source_label": src.name, "tables": tables}


def execute_sql_workspace(user_id: int, sql: str, data_source_id: int = None, params: dict = None, limit: int = 500) -> dict:
    """Validate and execute a read-only SQL query and log it to QueryHistory."""
    t0 = time.time()
    source_label = "Uploaded Datasets (SQLite)"
    try:
        safe_sql = validate_readonly_sql(sql)
        if not data_source_id:
            conn, _ = _build_datasets_sqlite(user_id)
            try:
                cur = conn.execute(safe_sql, params or {})
                cols = [d[0] for d in (cur.description or [])]
                raw_rows = cur.fetchmany(limit)
                rows = [{c: (v if v is not None else "") for c, v in zip(cols, r)} for r in raw_rows]
            finally:
                conn.close()
        else:
            src = db.session.get(DataSource, data_source_id)
            if not src or src.user_id != user_id:
                raise ValueError("Data source not found.")
            source_label = src.name
            eng = _build_external_engine(src)
            with eng.connect() as conn:
                res = conn.execute(text(safe_sql), params or {})
                cols = list(res.keys())
                raw_rows = res.fetchmany(limit)
                rows = [{c: (v.isoformat() if hasattr(v, "isoformat") else (v if v is not None else ""))
                         for c, v in zip(cols, r)} for r in raw_rows]

        ms = int((time.time() - t0) * 1000)
        db.session.add(QueryHistory(user_id=user_id, source_label=source_label, sql_text=safe_sql,
                                    row_count=len(rows), duration_ms=ms, status="success"))
        db.session.commit()
        return {"columns": cols, "rows": rows, "row_count": len(rows), "duration_ms": ms, "source_label": source_label}
    except Exception as e:
        ms = int((time.time() - t0) * 1000)
        db.session.add(QueryHistory(user_id=user_id, source_label=source_label, sql_text=sql or "",
                                    row_count=0, duration_ms=ms, status="error", error=str(e)[:300]))
        db.session.commit()
        raise

