import json
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(30), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)


class Dataset(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    original_name = db.Column(db.String(255), nullable=False)
    stored_path = db.Column(db.String(500), nullable=False)
    n_rows = db.Column(db.Integer, default=0)
    n_cols = db.Column(db.Integer, default=0)
    file_size = db.Column(db.Integer, default=0)
    file_type = db.Column(db.String(16), default="csv")
    status = db.Column(db.String(20), default="ready")
    extracted_text = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.original_name,
            "rows": self.n_rows,
            "cols": self.n_cols,
            "file_size": self.file_size or 0,
            "file_type": self.file_type or "csv",
            "status": self.status or "ready",
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "",
        }


class AnalysisRun(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=False)
    prompt = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), default="queued")  # queued/running/completed/failed
    result_json = db.Column(db.Text)
    cleaned_path = db.Column(db.String(500))
    report_path = db.Column(db.String(500))
    error = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)
    finished_at = db.Column(db.DateTime)

    dataset = db.relationship("Dataset")
    steps = db.relationship("RunStep", backref="run", order_by="RunStep.id", cascade="all, delete-orphan")

    def result(self):
        return json.loads(self.result_json) if self.result_json else None

    @property
    def duration_seconds(self):
        if self.created_at and self.finished_at:
            return round((self.finished_at - self.created_at).total_seconds(), 2)
        total = sum(s.duration or 0 for s in self.steps)
        return round(total, 2) if total else None


class RunStep(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey("analysis_run.id"), nullable=False, index=True)
    agent = db.Column(db.String(30), nullable=False)
    status = db.Column(db.String(20), default="pending")  # pending/running/done/failed/skipped
    message = db.Column(db.Text, default="")
    started_at = db.Column(db.DateTime)
    duration = db.Column(db.Float)

    def to_dict(self):
        return {
            "agent": self.agent,
            "status": self.status,
            "message": self.message or "",
            "duration": round(self.duration, 2) if self.duration is not None else None,
        }


class ChatMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=True)
    role = db.Column(db.String(20), nullable=False)  # user / assistant / error
    content = db.Column(db.Text, nullable=False)
    chart_json = db.Column(db.Text)
    payload_json = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "dataset_id": self.dataset_id,
            "role": self.role,
            "content": self.content,
            "chart": json.loads(self.chart_json) if self.chart_json else None,
            "payload": json.loads(self.payload_json) if self.payload_json else None,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "",
        }


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    message = db.Column(db.Text, nullable=False)
    kind = db.Column(db.String(20), default="info")  # info / success / warning / danger
    link = db.Column(db.String(255), default="")
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "message": self.message,
            "kind": self.kind,
            "link": self.link or "",
            "is_read": bool(self.is_read),
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "",
        }


class DataSource(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    connector_type = db.Column(db.String(30), nullable=False)  # sqlite, mysql, postgresql, csv, xlsx, pdf, json, google_sheets
    config_json = db.Column(db.Text, nullable=False, default="{}")
    status = db.Column(db.String(30), default="connected")
    last_tested_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow)

    def config(self):
        return json.loads(self.config_json) if self.config_json else {}

    def to_dict(self):
        cfg = self.config()
        safe_cfg = {k: ("••••••" if k == "password" and v else v) for k, v in cfg.items()}
        return {
            "id": self.id,
            "name": self.name,
            "connector_type": self.connector_type,
            "config": safe_cfg,
            "status": self.status,
            "last_tested_at": self.last_tested_at.strftime("%Y-%m-%d %H:%M") if self.last_tested_at else None,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "",
        }


class TableRelationship(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(120), default="")
    left_dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=False)
    left_column = db.Column(db.String(120), nullable=False)
    right_dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=False)
    right_column = db.Column(db.String(120), nullable=False)
    cardinality = db.Column(db.String(20), default="one_to_many")  # one_to_one / one_to_many / many_to_many
    join_type = db.Column(db.String(20), default="left")
    created_at = db.Column(db.DateTime, default=utcnow)

    left_dataset = db.relationship("Dataset", foreign_keys=[left_dataset_id])
    right_dataset = db.relationship("Dataset", foreign_keys=[right_dataset_id])

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "left_dataset_id": self.left_dataset_id,
            "left_dataset_name": self.left_dataset.original_name if self.left_dataset else "",
            "left_column": self.left_column,
            "right_dataset_id": self.right_dataset_id,
            "right_dataset_name": self.right_dataset.original_name if self.right_dataset else "",
            "right_column": self.right_column,
            "cardinality": self.cardinality,
            "join_type": self.join_type,
        }


class CalculatedField(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    field_kind = db.Column(db.String(20), default="column")  # column / measure
    expression = db.Column(db.Text, nullable=False)
    description = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=utcnow)

    dataset = db.relationship("Dataset")

    def to_dict(self):
        return {
            "id": self.id,
            "dataset_id": self.dataset_id,
            "dataset_name": self.dataset.original_name if self.dataset else "",
            "name": self.name,
            "field_kind": self.field_kind,
            "expression": self.expression,
            "description": self.description or "",
        }


class BIDashboard(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, default="")
    theme_accent = db.Column(db.String(30), default="#6366f1")
    auto_refresh_sec = db.Column(db.Integer, default=0)
    filters_json = db.Column(db.Text, default="{}")
    share_token = db.Column(db.String(64), unique=True, index=True)
    share_permission = db.Column(db.String(20), default="private")  # private / view / edit
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    widgets = db.relationship("DashboardWidget", backref="dashboard", order_by="DashboardWidget.id", cascade="all, delete-orphan")

    def to_dict(self, include_widgets=True):
        out = {
            "id": self.id,
            "title": self.title,
            "description": self.description or "",
            "theme_accent": self.theme_accent or "#6366f1",
            "auto_refresh_sec": self.auto_refresh_sec or 0,
            "filters": json.loads(self.filters_json) if self.filters_json else {},
            "share_token": self.share_token,
            "share_permission": self.share_permission or "private",
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "",
            "updated_at": self.updated_at.strftime("%Y-%m-%d %H:%M") if self.updated_at else "",
        }
        if include_widgets:
            out["widgets"] = [w.to_dict() for w in self.widgets]
        return out


class DashboardWidget(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    dashboard_id = db.Column(db.Integer, db.ForeignKey("bi_dashboard.id"), nullable=False, index=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=True)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.String(300), default="")
    widget_type = db.Column(db.String(30), nullable=False, default="bar")  # bar, line, pie, kpi, table, etc.
    config_json = db.Column(db.Text, nullable=False, default="{}")
    x = db.Column(db.Integer, default=0)
    y = db.Column(db.Integer, default=0)
    w = db.Column(db.Integer, default=6)
    h = db.Column(db.Integer, default=4)
    color = db.Column(db.String(30), default="#6366f1")

    def to_dict(self):
        return {
            "id": self.id,
            "dashboard_id": self.dashboard_id,
            "dataset_id": self.dataset_id,
            "title": self.title,
            "description": self.description or "",
            "widget_type": self.widget_type,
            "config": json.loads(self.config_json) if self.config_json else {},
            "x": self.x,
            "y": self.y,
            "w": self.w,
            "h": self.h,
            "color": self.color or "#6366f1",
        }


class SavedQuery(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    data_source_id = db.Column(db.Integer, db.ForeignKey("data_source.id"), nullable=True)
    name = db.Column(db.String(120), nullable=False)
    sql_text = db.Column(db.Text, nullable=False)
    description = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "data_source_id": self.data_source_id,
            "name": self.name,
            "sql_text": self.sql_text,
            "description": self.description or "",
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "",
        }


class QueryHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    source_label = db.Column(db.String(120), default="Uploaded Datasets (SQLite)")
    sql_text = db.Column(db.Text, nullable=False)
    row_count = db.Column(db.Integer, default=0)
    duration_ms = db.Column(db.Integer, default=0)
    status = db.Column(db.String(20), default="success")
    error = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "source_label": self.source_label,
            "sql_text": self.sql_text,
            "row_count": self.row_count,
            "duration_ms": self.duration_ms,
            "status": self.status,
            "error": self.error,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "",
        }


class ReportTemplate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    company_name = db.Column(db.String(120), default="Enterprise BI Analytics")
    brand_color = db.Column(db.String(20), default="#4f46e5")
    page_size = db.Column(db.String(20), default="A4")
    orientation = db.Column(db.String(20), default="portrait")
    blocks_json = db.Column(db.Text, nullable=False, default="[]")
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "company_name": self.company_name or "Enterprise BI Analytics",
            "brand_color": self.brand_color or "#4f46e5",
            "page_size": self.page_size or "A4",
            "orientation": self.orientation or "portrait",
            "blocks": json.loads(self.blocks_json) if self.blocks_json else [],
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "",
            "updated_at": self.updated_at.strftime("%Y-%m-%d %H:%M") if self.updated_at else "",
        }


class ChatDatasetSession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    dataset_name = db.Column(db.String(160), default="Extracted Dataset")
    columns_json = db.Column(db.Text, nullable=False, default="[]")
    records_json = db.Column(db.Text, nullable=False, default="[]")
    missing_notes_json = db.Column(db.Text, nullable=False, default="[]")
    messages_json = db.Column(db.Text, nullable=False, default="[]")
    validated = db.Column(db.Boolean, default=False)
    dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=True)
    excel_path = db.Column(db.String(500))
    run_id = db.Column(db.Integer, db.ForeignKey("analysis_run.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    def to_dict(self):
        cols = json.loads(self.columns_json) if self.columns_json else []
        recs = json.loads(self.records_json) if self.records_json else []
        notes = json.loads(self.missing_notes_json) if self.missing_notes_json else []
        msgs = json.loads(self.messages_json) if self.messages_json else []
        return {
            "id": self.id,
            "dataset_name": self.dataset_name or "Extracted Dataset",
            "columns": cols,
            "records": recs,
            "missing_notes": notes,
            "messages": msgs,
            "validated": bool(self.validated),
            "dataset_id": self.dataset_id,
            "has_excel": bool(self.excel_path),
            "run_id": self.run_id,
            "row_count": len(recs),
            "col_count": len(cols),
        }
