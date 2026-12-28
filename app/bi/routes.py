"""BI Studio routes: Visualization Studio, Dashboard Builder, Data Modeling, SQL Workspace, Reports, AI Insights."""
import io
import json
import logging
import secrets
from pathlib import Path

from flask import Blueprint, abort, jsonify, render_template, request, send_file
from flask_login import current_user, login_required
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from ..extensions import db
from ..models import (
    BIDashboard,
    CalculatedField,
    DashboardWidget,
    DataSource,
    Dataset,
    Notification,
    QueryHistory,
    ReportTemplate,
    SavedQuery,
    TableRelationship,
    utcnow,
)
from ..services.bi_chart_service import SUPPORTED_CHARTS, build_studio_chart, load_modeled_dataframe
from ..services.chat_service import handle_assistant_prompt
from ..services.connector_service import (
    CONNECTOR_TYPES,
    SQLSecurityError,
    execute_sql_workspace,
    get_workspace_schema,
    test_data_source,
)
from ..services.expression_engine import ExpressionError, evaluate_expression
from ..services.file_service import get_dataset_schema, load_dataframe
from ..tools.chart_tools import PALETTE
from ..tools.pdf_tools import build_custom_report_pdf, export_rows_excel

bp = Blueprint("bi", __name__)
log = logging.getLogger(__name__)


def _own_dataset(ds_id):
    ds = db.session.get(Dataset, ds_id)
    if ds is None or ds.user_id != current_user.id:
        abort(404)
    return ds


def _own_dashboard(dash_id):
    d = db.session.get(BIDashboard, dash_id)
    if d is None or d.user_id != current_user.id:
        abort(404)
    return d


def _render_matplotlib_png_bytes(rendered: dict) -> bytes | None:
    """Render a Plotly studio chart payload to PNG bytes for PDF export."""
    pl = rendered.get("plotly")
    if not pl or not pl.get("data"):
        return None
    trace = pl["data"][0]
    t = trace.get("type", "bar")
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    try:
        if t == "pie":
            ax.pie(trace.get("values", []), labels=trace.get("labels", []), autopct="%1.1f%%",
                   colors=PALETTE[:len(trace.get("values", []))], textprops={"fontsize": 8})
            ax.axis("equal")
        elif t == "scatter" and trace.get("mode", "").startswith("lines"):
            for idx, tr in enumerate(pl["data"]):
                ax.plot(tr.get("x", []), tr.get("y", []), marker="o", label=tr.get("name", ""),
                        color=PALETTE[idx % len(PALETTE)], linewidth=2)
            if len(pl["data"]) > 1:
                ax.legend(fontsize=7)
            plt.setp(ax.get_xticklabels(), rotation=35, ha="right", fontsize=8)
            ax.grid(alpha=0.25)
        elif t == "scatter":
            for idx, tr in enumerate(pl["data"]):
                ax.scatter(tr.get("x", []), tr.get("y", []), label=tr.get("name", ""),
                           color=PALETTE[idx % len(PALETTE)], alpha=0.75)
            ax.grid(alpha=0.25)
        elif t == "histogram":
            ax.hist(trace.get("x", []), bins=15, color=PALETTE[0], edgecolor="white")
            ax.grid(axis="y", alpha=0.25)
        elif t == "heatmap":
            import numpy as np
            z = np.array(trace.get("z", []), dtype=float)
            if z.size:
                ax.imshow(z, cmap="RdBu_r")
                ax.set_xticks(range(len(trace.get("x", []))), trace.get("x", []), rotation=45, ha="right", fontsize=7)
                ax.set_yticks(range(len(trace.get("y", []))), trace.get("y", []), fontsize=7)
        else:
            for idx, tr in enumerate(pl["data"]):
                x_vals = [str(v)[:14] for v in tr.get("x", [])]
                ax.bar(x_vals, tr.get("y", []), label=tr.get("name", ""), color=PALETTE[idx % len(PALETTE)], alpha=0.88)
            if len(pl["data"]) > 1:
                ax.legend(fontsize=7)
            plt.setp(ax.get_xticklabels(), rotation=30, ha="right", fontsize=8)
            ax.grid(axis="y", alpha=0.25)
        ax.set_title(rendered.get("title") or "Chart", fontsize=11, fontweight="bold")
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, dpi=130, format="png")
        return buf.getvalue()
    except Exception:
        return None
    finally:
        plt.close(fig)


# ==================== BI STUDIO PAGES ====================

@bp.route("/bi/studio")
@login_required
def studio():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    dashboards = BIDashboard.query.filter_by(user_id=current_user.id).order_by(BIDashboard.id.desc()).all()
    return render_template("bi/studio.html", datasets=datasets, dashboards=dashboards,
                           chart_types=SUPPORTED_CHARTS, selected_dataset=request.args.get("dataset", type=int))


@bp.route("/bi/dashboards")
@login_required
def dashboards():
    items = BIDashboard.query.filter_by(user_id=current_user.id).order_by(BIDashboard.id.desc()).all()
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    return render_template("bi/dashboards.html", dashboards=items, datasets=datasets,
                           selected_id=request.args.get("id", type=int), chart_types=SUPPORTED_CHARTS)


@bp.route("/bi/shared/<token>")
def shared_dashboard(token):
    dash = BIDashboard.query.filter_by(share_token=token).first()
    if not dash or dash.share_permission == "private":
        abort(404)
    return render_template("bi/shared_dashboard.html", dashboard=dash, permission=dash.share_permission)


@bp.route("/bi/modeling")
@login_required
def modeling():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    return render_template("bi/modeling.html", datasets=datasets)


@bp.route("/bi/sql")
@login_required
def sql_workspace():
    sources = DataSource.query.filter_by(user_id=current_user.id).order_by(DataSource.id.desc()).all()
    return render_template("bi/sql.html", sources=sources, connector_types=CONNECTOR_TYPES)


@bp.route("/bi/reports")
@login_required
def reports_builder():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    templates = ReportTemplate.query.filter_by(user_id=current_user.id).order_by(ReportTemplate.id.desc()).all()
    return render_template("bi/reports.html", datasets=datasets, templates=templates, chart_types=SUPPORTED_CHARTS)


@bp.route("/bi/insights")
@login_required
def ai_insights():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    return render_template("bi/insights.html", datasets=datasets)


# ==================== VISUALIZATION STUDIO API ====================

@bp.route("/api/bi/chart/render", methods=["POST"])
@login_required
def api_render_chart():
    data = request.get_json(silent=True) or {}
    ds = _own_dataset(int(data.get("dataset_id")))
    try:
        res = build_studio_chart(ds, current_user.id, data, filters=data.get("filters"))
        return jsonify(res)
    except Exception as e:
        return jsonify(error=str(e)), 400


# ==================== DASHBOARD BUILDER API ====================

@bp.route("/api/bi/dashboards", methods=["GET", "POST"])
@login_required
def api_dashboards():
    if request.method == "GET":
        items = BIDashboard.query.filter_by(user_id=current_user.id).order_by(BIDashboard.id.desc()).all()
        return jsonify(dashboards=[d.to_dict(include_widgets=False) for d in items])
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip() or "New BI Dashboard"
    d = BIDashboard(
        user_id=current_user.id,
        title=title[:160],
        description=(data.get("description") or "")[:500],
        theme_accent=data.get("theme_accent") or "#6366f1",
        auto_refresh_sec=int(data.get("auto_refresh_sec") or 0),
    )
    db.session.add(d)
    db.session.commit()
    return jsonify(dashboard=d.to_dict()), 201


@bp.route("/api/bi/dashboards/<int:dash_id>", methods=["GET", "PUT", "DELETE"])
@login_required
def api_dashboard_detail(dash_id):
    d = _own_dashboard(dash_id)
    if request.method == "GET":
        return jsonify(dashboard=d.to_dict())
    if request.method == "DELETE":
        db.session.delete(d)
        db.session.commit()
        return jsonify(deleted=True)

    data = request.get_json(silent=True) or {}
    if "title" in data and data["title"].strip():
        d.title = data["title"].strip()[:160]
    if "description" in data:
        d.description = (data["description"] or "")[:500]
    if "theme_accent" in data:
        d.theme_accent = data["theme_accent"] or "#6366f1"
    if "auto_refresh_sec" in data:
        d.auto_refresh_sec = max(0, int(data["auto_refresh_sec"] or 0))
    if "filters" in data:
        d.filters_json = json.dumps(data["filters"] or {})
    if "widgets" in data and isinstance(data["widgets"], list):
        for w_item in data["widgets"]:
            wid = db.session.get(DashboardWidget, w_item.get("id"))
            if wid and wid.dashboard_id == d.id:
                wid.x = int(w_item.get("x", wid.x))
                wid.y = int(w_item.get("y", wid.y))
                wid.w = max(2, int(w_item.get("w", wid.w)))
                wid.h = max(2, int(w_item.get("h", wid.h)))
                if "title" in w_item:
                    wid.title = str(w_item["title"])[:160]
                if "description" in w_item:
                    wid.description = str(w_item["description"])[:300]
                if "color" in w_item:
                    wid.color = str(w_item["color"])[:30]
                if "config" in w_item:
                    wid.config_json = json.dumps(w_item["config"])
    d.updated_at = utcnow()
    db.session.commit()
    return jsonify(dashboard=d.to_dict())


@bp.route("/api/bi/dashboards/<int:dash_id>/duplicate", methods=["POST"])
@login_required
def api_dashboard_duplicate(dash_id):
    src = _own_dashboard(dash_id)
    copy_d = BIDashboard(
        user_id=current_user.id,
        title=f"{src.title} (Copy)"[:160],
        description=src.description,
        theme_accent=src.theme_accent,
        auto_refresh_sec=src.auto_refresh_sec,
        filters_json=src.filters_json,
    )
    db.session.add(copy_d)
    db.session.flush()
    for w in src.widgets:
        db.session.add(DashboardWidget(
            dashboard_id=copy_d.id, dataset_id=w.dataset_id, title=w.title, description=w.description,
            widget_type=w.widget_type, config_json=w.config_json, x=w.x, y=w.y, w=w.w, h=w.h, color=w.color,
        ))
    db.session.commit()
    return jsonify(dashboard=copy_d.to_dict()), 201


@bp.route("/api/bi/dashboards/<int:dash_id>/widgets", methods=["POST"])
@login_required
def api_add_widget(dash_id):
    d = _own_dashboard(dash_id)
    data = request.get_json(silent=True) or {}
    ds_id = data.get("dataset_id")
    if ds_id:
        _own_dataset(int(ds_id))
    cfg = data.get("config") or {}
    w = DashboardWidget(
        dashboard_id=d.id,
        dataset_id=int(ds_id) if ds_id else None,
        title=(data.get("title") or cfg.get("title") or "Untitled Widget")[:160],
        description=(data.get("description") or "")[:300],
        widget_type=data.get("widget_type") or cfg.get("chart_type") or "bar",
        config_json=json.dumps(cfg),
        x=int(data.get("x", 0)),
        y=int(data.get("y", 0)),
        w=max(2, int(data.get("w", 6))),
        h=max(2, int(data.get("h", 4))),
        color=data.get("color") or cfg.get("color") or "#6366f1",
    )
    db.session.add(w)
    d.updated_at = utcnow()
    db.session.commit()
    return jsonify(widget=w.to_dict()), 201


@bp.route("/api/bi/widgets/<int:widget_id>", methods=["PUT", "DELETE"])
@login_required
def api_widget_detail(widget_id):
    w = db.session.get(DashboardWidget, widget_id)
    if not w or w.dashboard.user_id != current_user.id:
        abort(404)
    if request.method == "DELETE":
        db.session.delete(w)
        db.session.commit()
        return jsonify(deleted=True)
    data = request.get_json(silent=True) or {}
    for field in ("title", "description", "widget_type", "color"):
        if field in data:
            setattr(w, field, str(data[field]))
    for num_field in ("x", "y", "w", "h"):
        if num_field in data:
            setattr(w, num_field, int(data[num_field]))
    if "config" in data:
        w.config_json = json.dumps(data["config"])
    w.dashboard.updated_at = utcnow()
    db.session.commit()
    return jsonify(widget=w.to_dict())


@bp.route("/api/bi/dashboards/<int:dash_id>/render", methods=["POST"])
@login_required
def api_render_dashboard(dash_id):
    d = _own_dashboard(dash_id)
    filters = (request.get_json(silent=True) or {}).get("filters") or {}
    rendered = []
    slicers = {}
    for w in d.widgets:
        if not w.dataset_id:
            rendered.append({"widget": w.to_dict(), "rendered": None})
            continue
        ds = db.session.get(Dataset, w.dataset_id)
        if not ds or ds.user_id != current_user.id:
            rendered.append({"widget": w.to_dict(), "rendered": None})
            continue
        cfg = json.loads(w.config_json) if w.config_json else {}
        cfg.setdefault("chart_type", w.widget_type)
        cfg.setdefault("color", w.color)
        cfg.setdefault("title", w.title)
        try:
            res = build_studio_chart(ds, current_user.id, cfg, filters=filters)
            rendered.append({"widget": w.to_dict(), "rendered": res})
            if not slicers:
                slicers = get_dataset_schema(ds)
        except Exception as e:
            rendered.append({"widget": w.to_dict(), "error": str(e)})
    return jsonify(dashboard=d.to_dict(include_widgets=False), items=rendered, slicers=slicers)


@bp.route("/api/bi/shared/<token>/render", methods=["POST"])
def api_render_shared_dashboard(token):
    d = BIDashboard.query.filter_by(share_token=token).first()
    if not d or d.share_permission == "private":
        abort(404)
    filters = (request.get_json(silent=True) or {}).get("filters") or {}
    rendered = []
    for w in d.widgets:
        ds = db.session.get(Dataset, w.dataset_id) if w.dataset_id else None
        if not ds:
            continue
        cfg = json.loads(w.config_json) if w.config_json else {}
        cfg.setdefault("chart_type", w.widget_type)
        cfg.setdefault("color", w.color)
        cfg.setdefault("title", w.title)
        try:
            rendered.append({"widget": w.to_dict(), "rendered": build_studio_chart(ds, d.user_id, cfg, filters=filters)})
        except Exception as e:
            rendered.append({"widget": w.to_dict(), "error": str(e)})
    return jsonify(dashboard=d.to_dict(include_widgets=False), items=rendered)


@bp.route("/api/bi/dashboards/<int:dash_id>/share", methods=["POST"])
@login_required
def api_share_dashboard(dash_id):
    d = _own_dashboard(dash_id)
    data = request.get_json(silent=True) or {}
    perm = data.get("permission", "view")
    if perm not in ("private", "view", "edit"):
        return jsonify(error="Invalid permission."), 400
    d.share_permission = perm
    if perm != "private" and not d.share_token:
        d.share_token = secrets.token_urlsafe(16)
    db.session.commit()
    return jsonify(share_permission=d.share_permission, share_token=d.share_token)


@bp.route("/api/bi/dashboards/<int:dash_id>/export/pdf")
@login_required
def api_export_dashboard_pdf(dash_id):
    d = _own_dashboard(dash_id)
    blocks = [{"type": "text", "text": d.description}] if d.description else []
    for w in d.widgets:
        ds = db.session.get(Dataset, w.dataset_id) if w.dataset_id else None
        if not ds:
            continue
        cfg = json.loads(w.config_json) if w.config_json else {}
        cfg.setdefault("chart_type", w.widget_type)
        cfg.setdefault("color", w.color)
        cfg.setdefault("title", w.title)
        res = build_studio_chart(ds, current_user.id, cfg)
        if res.get("kpi"):
            blocks.append({"type": "kpi", "title": w.title, "kpi": res["kpi"]})
        elif res.get("plotly"):
            blocks.append({"type": "chart", "title": w.title, "png_bytes": _render_matplotlib_png_bytes(res),
                           "columns": res.get("columns"), "rows": res.get("rows")})
        elif res.get("columns"):
            blocks.append({"type": "table", "title": w.title, "columns": res["columns"], "rows": res["rows"]})
    pdf_bytes = build_custom_report_pdf({
        "title": d.title,
        "company_name": "AI Data Analyst BI Studio",
        "brand_color": d.theme_accent or "#4f46e5",
        "page_size": "A4",
        "orientation": "landscape",
    }, blocks)
    return send_file(io.BytesIO(pdf_bytes), as_attachment=True, download_name=f"dashboard_{d.id}.pdf", mimetype="application/pdf")


# ==================== DATA MODELING API ====================

@bp.route("/api/bi/modeling")
@login_required
def api_modeling_overview():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    rels = TableRelationship.query.filter_by(user_id=current_user.id).order_by(TableRelationship.id.desc()).all()
    fields = CalculatedField.query.filter_by(user_id=current_user.id).order_by(CalculatedField.id.desc()).all()
    schemas = [get_dataset_schema(d) for d in datasets[:12]]
    return jsonify(schemas=schemas, relationships=[r.to_dict() for r in rels], fields=[f.to_dict() for f in fields])


@bp.route("/api/bi/modeling/relationships", methods=["POST"])
@login_required
def api_create_relationship():
    data = request.get_json(silent=True) or {}
    lds = _own_dataset(int(data.get("left_dataset_id")))
    rds = _own_dataset(int(data.get("right_dataset_id")))
    lcol = (data.get("left_column") or "").strip()
    rcol = (data.get("right_column") or "").strip()
    card = data.get("cardinality") or "one_to_many"
    jtype = data.get("join_type") or "left"
    if not lcol or not rcol:
        return jsonify(error="Select both primary and foreign key columns."), 400
    if card not in ("one_to_one", "one_to_many", "many_to_many"):
        return jsonify(error="Invalid cardinality."), 400
    rel = TableRelationship(
        user_id=current_user.id,
        name=(data.get("name") or f"{lds.original_name}.{lcol} → {rds.original_name}.{rcol}")[:120],
        left_dataset_id=lds.id, left_column=lcol,
        right_dataset_id=rds.id, right_column=rcol,
        cardinality=card, join_type=jtype if jtype in ("left", "inner", "outer") else "left",
    )
    db.session.add(rel)
    db.session.commit()
    return jsonify(relationship=rel.to_dict()), 201


@bp.route("/api/bi/modeling/relationships/<int:rel_id>", methods=["DELETE"])
@login_required
def api_delete_relationship(rel_id):
    rel = db.session.get(TableRelationship, rel_id)
    if not rel or rel.user_id != current_user.id:
        abort(404)
    db.session.delete(rel)
    db.session.commit()
    return jsonify(deleted=True)


@bp.route("/api/bi/modeling/fields/test", methods=["POST"])
@login_required
def api_test_expression():
    data = request.get_json(silent=True) or {}
    ds = _own_dataset(int(data.get("dataset_id")))
    expr = (data.get("expression") or "").strip()
    kind = data.get("field_kind") or "column"
    df, _, _ = load_modeled_dataframe(ds, current_user.id, use_model=True)
    try:
        res = evaluate_expression(df, expr, kind=kind)
        if kind == "measure":
            return jsonify(ok=True, preview=res)
        samples = [None if pd.isna(v) else (round(float(v), 2) if isinstance(v, float) else str(v)) for v in res.head(5)]
        return jsonify(ok=True, preview=samples)
    except ExpressionError as e:
        return jsonify(error=str(e)), 400


@bp.route("/api/bi/modeling/fields", methods=["POST"])
@login_required
def api_create_field():
    data = request.get_json(silent=True) or {}
    ds = _own_dataset(int(data.get("dataset_id")))
    name = (data.get("name") or "").strip()
    expr = (data.get("expression") or "").strip()
    kind = data.get("field_kind") or "column"
    if not name or not expr:
        return jsonify(error="Name and expression are required."), 400
    df, _, _ = load_modeled_dataframe(ds, current_user.id, use_model=True)
    try:
        evaluate_expression(df, expr, kind=kind)
    except ExpressionError as e:
        return jsonify(error=str(e)), 400
    f = CalculatedField(user_id=current_user.id, dataset_id=ds.id, name=name[:120],
                        field_kind=kind if kind in ("column", "measure") else "column",
                        expression=expr, description=(data.get("description") or "")[:255])
    db.session.add(f)
    db.session.commit()
    return jsonify(field=f.to_dict()), 201


@bp.route("/api/bi/modeling/fields/<int:field_id>", methods=["DELETE"])
@login_required
def api_delete_field(field_id):
    f = db.session.get(CalculatedField, field_id)
    if not f or f.user_id != current_user.id:
        abort(404)
    db.session.delete(f)
    db.session.commit()
    return jsonify(deleted=True)


@bp.route("/api/bi/modeling/preview/<int:ds_id>")
@login_required
def api_model_preview(ds_id):
    ds = _own_dataset(ds_id)
    df, _, measures = load_modeled_dataframe(ds, current_user.id, use_model=True)
    head = df.head(15).fillna("")
    rows = [{str(k): (v.isoformat() if hasattr(v, "isoformat") else (round(float(v), 2) if isinstance(v, float) else str(v)))
             for k, v in r.items()} for r in head.to_dict(orient="records")]
    return jsonify(columns=[str(c) for c in df.columns], rows=rows, measures=measures, total_rows=len(df))


# ==================== CONNECTORS & SQL WORKSPACE API ====================

@bp.route("/api/bi/connectors", methods=["GET", "POST"])
@login_required
def api_connectors():
    if request.method == "GET":
        items = DataSource.query.filter_by(user_id=current_user.id).order_by(DataSource.id.desc()).all()
        return jsonify(connectors=[s.to_dict() for s in items], types=CONNECTOR_TYPES)
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    ctype = (data.get("connector_type") or "").strip().lower()
    if not name or not ctype:
        return jsonify(error="Name and connector type are required."), 400
    src = DataSource(user_id=current_user.id, name=name[:120], connector_type=ctype,
                     config_json=json.dumps(data.get("config") or {}))
    ok, msg = test_data_source(src)
    src.status = "connected" if ok else "pending"
    src.last_tested_at = utcnow()
    db.session.add(src)
    db.session.commit()
    return jsonify(connector=src.to_dict(), test_ok=ok, test_message=msg), 201


@bp.route("/api/bi/connectors/<int:src_id>/test", methods=["POST"])
@login_required
def api_test_connector(src_id):
    src = db.session.get(DataSource, src_id)
    if not src or src.user_id != current_user.id:
        abort(404)
    ok, msg = test_data_source(src)
    src.status = "connected" if ok else "error"
    src.last_tested_at = utcnow()
    db.session.commit()
    return jsonify(ok=ok, message=msg, connector=src.to_dict())


@bp.route("/api/bi/connectors/<int:src_id>", methods=["DELETE"])
@login_required
def api_delete_connector(src_id):
    src = db.session.get(DataSource, src_id)
    if not src or src.user_id != current_user.id:
        abort(404)
    db.session.delete(src)
    db.session.commit()
    return jsonify(deleted=True)


@bp.route("/api/bi/sql/schema")
@login_required
def api_sql_schema():
    src_id = request.args.get("data_source_id", type=int)
    try:
        return jsonify(get_workspace_schema(current_user.id, src_id))
    except Exception as e:
        return jsonify(error=str(e)), 400


@bp.route("/api/bi/sql/execute", methods=["POST"])
@login_required
def api_sql_execute():
    data = request.get_json(silent=True) or {}
    sql = data.get("sql") or ""
    src_id = data.get("data_source_id")
    src_id = int(src_id) if src_id else None
    params = data.get("params") if isinstance(data.get("params"), dict) else None
    try:
        res = execute_sql_workspace(current_user.id, sql, data_source_id=src_id, params=params)
        return jsonify(res)
    except SQLSecurityError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=str(e)), 400


@bp.route("/api/bi/sql/saved", methods=["GET", "POST"])
@login_required
def api_sql_saved():
    if request.method == "GET":
        items = SavedQuery.query.filter_by(user_id=current_user.id).order_by(SavedQuery.id.desc()).all()
        return jsonify(queries=[q.to_dict() for q in items])
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    sql = (data.get("sql_text") or "").strip()
    if not name or not sql:
        return jsonify(error="Query name and SQL are required."), 400
    q = SavedQuery(user_id=current_user.id, name=name[:120], sql_text=sql,
                   description=(data.get("description") or "")[:255],
                   data_source_id=int(data["data_source_id"]) if data.get("data_source_id") else None)
    db.session.add(q)
    db.session.commit()
    return jsonify(query=q.to_dict()), 201


@bp.route("/api/bi/sql/saved/<int:qid>", methods=["DELETE"])
@login_required
def api_sql_saved_delete(qid):
    q = db.session.get(SavedQuery, qid)
    if not q or q.user_id != current_user.id:
        abort(404)
    db.session.delete(q)
    db.session.commit()
    return jsonify(deleted=True)


@bp.route("/api/bi/sql/history")
@login_required
def api_sql_history():
    items = QueryHistory.query.filter_by(user_id=current_user.id).order_by(QueryHistory.id.desc()).limit(30).all()
    return jsonify(history=[h.to_dict() for h in items])


@bp.route("/api/bi/sql/export", methods=["POST"])
@login_required
def api_sql_export():
    data = request.get_json(silent=True) or {}
    sql = data.get("sql") or ""
    src_id = int(data["data_source_id"]) if data.get("data_source_id") else None
    fmt = (data.get("format") or "csv").lower()
    res = execute_sql_workspace(current_user.id, sql, data_source_id=src_id, limit=10000)
    cols, rows = res["columns"], res["rows"]
    if fmt == "xlsx":
        xlsx = export_rows_excel([("SQL Results", cols, rows)])
        return send_file(io.BytesIO(xlsx), as_attachment=True, download_name="sql_results.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    csv_bytes = pd.DataFrame(rows, columns=cols).to_csv(index=False).encode("utf-8-sig")
    return send_file(io.BytesIO(csv_bytes), as_attachment=True, download_name="sql_results.csv", mimetype="text/csv")


# ==================== REPORT BUILDER API ====================

@bp.route("/api/bi/reports", methods=["GET", "POST"])
@login_required
def api_reports_templates():
    if request.method == "GET":
        items = ReportTemplate.query.filter_by(user_id=current_user.id).order_by(ReportTemplate.id.desc()).all()
        return jsonify(templates=[t.to_dict() for t in items])
    data = request.get_json(silent=True) or {}
    tpl = ReportTemplate(
        user_id=current_user.id,
        title=(data.get("title") or "Executive BI Report")[:160],
        company_name=(data.get("company_name") or "Enterprise BI Analytics")[:120],
        brand_color=data.get("brand_color") or "#4f46e5",
        page_size=data.get("page_size") or "A4",
        orientation=data.get("orientation") or "portrait",
        blocks_json=json.dumps(data.get("blocks") or []),
    )
    db.session.add(tpl)
    db.session.commit()
    return jsonify(template=tpl.to_dict()), 201


@bp.route("/api/bi/reports/<int:tpl_id>", methods=["DELETE"])
@login_required
def api_report_template_delete(tpl_id):
    tpl = db.session.get(ReportTemplate, tpl_id)
    if not tpl or tpl.user_id != current_user.id:
        abort(404)
    db.session.delete(tpl)
    db.session.commit()
    return jsonify(deleted=True)


@bp.route("/api/bi/reports/export/pdf", methods=["POST"])
@login_required
def api_report_export_pdf():
    data = request.get_json(silent=True) or {}
    blocks_in = data.get("blocks") or []
    rendered_blocks = []
    for blk in blocks_in:
        btype = blk.get("type", "text")
        if btype in ("chart", "table", "kpi") and blk.get("dataset_id"):
            ds = _own_dataset(int(blk["dataset_id"]))
            spec = {
                "chart_type": "table" if btype == "table" else ("kpi" if btype == "kpi" else (blk.get("chart_type") or "bar")),
                "x": blk.get("x"), "y": blk.get("y"), "agg": blk.get("agg", "sum"),
                "title": blk.get("title") or "", "color": data.get("brand_color") or "#4f46e5",
            }
            res = build_studio_chart(ds, current_user.id, spec)
            out_blk = {**blk, "title": res.get("title") or blk.get("title"), "columns": res.get("columns"),
                       "rows": res.get("rows"), "kpi": res.get("kpi")}
            if btype == "chart":
                out_blk["png_bytes"] = _render_matplotlib_png_bytes(res)
            rendered_blocks.append(out_blk)
        else:
            rendered_blocks.append(blk)
    pdf_bytes = build_custom_report_pdf(data, rendered_blocks)
    return send_file(io.BytesIO(pdf_bytes), as_attachment=True, download_name="bi_report.pdf", mimetype="application/pdf")


@bp.route("/api/bi/reports/export/excel", methods=["POST"])
@login_required
def api_report_export_excel():
    data = request.get_json(silent=True) or {}
    sheets = []
    for idx, blk in enumerate(data.get("blocks") or [], start=1):
        if blk.get("dataset_id") and blk.get("type") in ("chart", "table"):
            ds = _own_dataset(int(blk["dataset_id"]))
            res = build_studio_chart(ds, current_user.id, {
                "chart_type": "table" if blk.get("type") == "table" else (blk.get("chart_type") or "bar"),
                "x": blk.get("x"), "y": blk.get("y"), "agg": blk.get("agg", "sum"), "limit": 500,
            })
            if res.get("columns") and res.get("rows"):
                sheets.append((blk.get("title") or f"Section_{idx}", res["columns"], res["rows"]))
    if not sheets:
        return jsonify(error="Add at least one dataset chart or table block to export to Excel."), 400
    xlsx = export_rows_excel(sheets)
    return send_file(io.BytesIO(xlsx), as_attachment=True, download_name="bi_report_data.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ==================== AI BI ASSISTANT API ====================

@bp.route("/api/bi/insights/ask", methods=["POST"])
@login_required
def api_bi_insights():
    data = request.get_json(silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    ds_id = int(data["dataset_id"]) if data.get("dataset_id") else None
    save_dash = bool(data.get("save_dashboard"))
    try:
        res = handle_assistant_prompt(current_user.id, prompt, dataset_id=ds_id, create_dashboard=save_dash)
        return jsonify(res)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        log.exception("AI BI Assistant error")
        return jsonify(error=str(e)), 500

