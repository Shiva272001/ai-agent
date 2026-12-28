import io
import json
import logging
import shutil
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
import pandas as pd

from ..agents.llm import GeminiClient
from ..extensions import db
from ..models import AnalysisRun, ChatDatasetSession, ChatMessage, Dataset, Notification
from ..services.analytics_service import build_dashboard_charts, get_agents_monitor, get_dashboard_kpis
from ..services.chat_service import handle_assistant_prompt
from ..services.chat_to_excel_service import (
    generate_session_excel,
    get_or_create_chat_session,
    process_chat_message,
    reset_chat_session,
    trigger_session_analysis,
    update_preview_data,
    validate_extracted_table,
)
from ..services.file_service import (
    FileValidationError,
    delete_dataset,
    get_dataset_schema,
    load_dataframe,
    query_dataset_preview,
    save_manual_dataset,
    save_upload,
)
from ..services.run_service import create_run, start_run
from ..tools.pdf_tools import build_pdf, export_rows_excel

bp = Blueprint("main", __name__)
log = logging.getLogger(__name__)


def _own_run(run_id):
    run = db.session.get(AnalysisRun, run_id)
    if run is None or run.user_id != current_user.id:
        abort(404)
    return run


def _own_dataset(ds_id):
    ds = db.session.get(Dataset, ds_id)
    if ds is None or ds.user_id != current_user.id:
        abort(404)
    return ds


@bp.route("/")
def index():
    return redirect(url_for("main.dashboard" if current_user.is_authenticated else "auth.login"))


@bp.route("/dashboard")
@login_required
def dashboard():
    runs = AnalysisRun.query.filter_by(user_id=current_user.id).order_by(AnalysisRun.id.desc())
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).limit(5).all()
    stats = get_dashboard_kpis(current_user.id)
    return render_template(
        "dashboard.html",
        stats=stats,
        recent=runs.limit(6).all(),
        recent_datasets=datasets,
        gemini_ready=GeminiClient().available,
    )


@bp.route("/datasets")
@login_required
def datasets_page():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    return render_template("datasets.html", datasets=datasets)


@bp.route("/agents")
@login_required
def agents_page():
    return render_template("agents.html")


@bp.route("/analyze")
@login_required
def analyze():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    req_mode = request.args.get("mode", "upload")
    mode = req_mode if req_mode in ("upload", "manual", "chat_excel") else "upload"
    return render_template(
        "analyze.html",
        datasets=datasets,
        run_id=request.args.get("run", type=int),
        selected_dataset=request.args.get("dataset", type=int),
        initial_mode=mode,
        gemini_ready=GeminiClient().available,
    )


@bp.route("/manual-analysis")
@login_required
def manual_analysis():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    return render_template(
        "analyze.html",
        datasets=datasets,
        run_id=request.args.get("run", type=int),
        selected_dataset=request.args.get("dataset", type=int),
        initial_mode="manual",
        gemini_ready=GeminiClient().available,
    )


@bp.route("/chat-to-excel")
@login_required
def chat_to_excel():
    datasets = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    return render_template(
        "analyze.html",
        datasets=datasets,
        run_id=request.args.get("run", type=int),
        selected_dataset=request.args.get("dataset", type=int),
        initial_mode="chat_excel",
        gemini_ready=GeminiClient().available,
    )


@bp.route("/history")
@login_required
def history():
    q = (request.args.get("q") or "").strip().lower()
    status_filter = (request.args.get("status") or "").strip().lower()
    has_report = request.args.get("has_report") == "1"
    date_from = (request.args.get("from") or "").strip()
    date_to = (request.args.get("to") or "").strip()

    query = AnalysisRun.query.filter_by(user_id=current_user.id)
    if status_filter in ("completed", "failed", "running", "queued"):
        query = query.filter_by(status=status_filter)
    if has_report:
        query = query.filter(AnalysisRun.report_path.isnot(None))
    if date_from:
        try:
            query = query.filter(AnalysisRun.created_at >= datetime.strptime(date_from, "%Y-%m-%d"))
        except ValueError:
            pass
    if date_to:
        try:
            dt_end = datetime.strptime(date_to, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            query = query.filter(AnalysisRun.created_at <= dt_end)
        except ValueError:
            pass

    runs = query.order_by(AnalysisRun.id.desc()).all()
    if q:
        runs = [r for r in runs if q in (r.prompt or "").lower() or (r.dataset and q in r.dataset.original_name.lower())]
    return render_template("history.html", runs=runs, status_filter=status_filter, has_report=has_report,
                           q=q, date_from=date_from, date_to=date_to)


@bp.route("/upload", methods=["POST"])
@login_required
def upload():
    try:
        ds, preview = save_upload(request.files.get("file"), current_user.id, current_app.config["STORAGE"])
    except FileValidationError as e:
        return jsonify(error=str(e)), 400
    except Exception:
        log.exception("Upload failed")
        return jsonify(error="Upload failed unexpectedly. Check logs/app.log."), 500
    return jsonify(dataset=ds.to_dict(), preview=preview)


@bp.route("/run", methods=["POST"])
@login_required
def run():
    data = request.get_json(silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    try:
        ds = db.session.get(Dataset, int(data.get("dataset_id")))
    except (TypeError, ValueError):
        ds = None
    if ds is None or ds.user_id != current_user.id:
        return jsonify(error="Please select or upload a dataset first."), 400
    if not 3 <= len(prompt) <= 2000:
        return jsonify(error="Enter an instruction between 3 and 2000 characters."), 400
    r = create_run(current_user.id, ds, prompt)
    start_run(current_app._get_current_object(), r.id)
    return jsonify(run_id=r.id), 202


@bp.route("/api/datasets/manual", methods=["POST"])
@login_required
def api_manual_dataset():
    data = request.get_json(silent=True) or {}
    try:
        ds, preview = save_manual_dataset(
            data.get("name", "manual_dataset"),
            data.get("columns", []),
            data.get("rows", []),
            current_user.id,
            current_app.config["STORAGE"],
        )
    except FileValidationError as e:
        return jsonify(error=str(e)), 400
    except Exception:
        log.exception("Manual dataset save failed")
        return jsonify(error="Could not save manual dataset."), 500
    return jsonify(dataset=ds.to_dict(), preview=preview), 201


@bp.route("/api/manual/analyze", methods=["POST"])
@login_required
def api_manual_analyze():
    data = request.get_json(silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    if not 3 <= len(prompt) <= 2000:
        return jsonify(error="Enter an instruction between 3 and 2000 characters."), 400
    try:
        ds, preview = save_manual_dataset(
            data.get("name", "manual_dataset"),
            data.get("columns", []),
            data.get("rows", []),
            current_user.id,
            current_app.config["STORAGE"],
        )
    except FileValidationError as e:
        return jsonify(error=str(e)), 400
    except Exception:
        log.exception("Manual dataset analysis failed")
        return jsonify(error="Could not process manual dataset."), 500
    r = create_run(current_user.id, ds, prompt)
    start_run(current_app._get_current_object(), r.id)
    return jsonify(run_id=r.id, dataset=ds.to_dict(), preview=preview), 202


@bp.route("/run/<int:run_id>/status")
@login_required
def status(run_id):
    r = _own_run(run_id)
    return jsonify(status=r.status, error=r.error, steps=[s.to_dict() for s in r.steps],
                   has_report=bool(r.report_path))


@bp.route("/run/<int:run_id>/result")
@login_required
def result(run_id):
    r = _own_run(run_id)
    if r.status != "completed":
        return jsonify(error="Run is not completed."), 409
    out = r.result()
    out.update(prompt=r.prompt, dataset=r.dataset.original_name, has_report=bool(r.report_path))
    return jsonify(out)


@bp.route("/run/<int:run_id>/download/<kind>")
@login_required
def download(run_id, kind):
    r = _own_run(run_id)
    stem = Path(r.dataset.original_name).stem

    if kind == "excel":
        if r.status != "completed":
            abort(404)
        out = r.result() or {}
        sheets = []
        if r.cleaned_path and Path(r.cleaned_path).exists():
            cdf = pd.read_csv(r.cleaned_path).fillna("")
            sheets.append(("Cleaned Data", [str(c) for c in cdf.columns], cdf.head(10000).to_dict(orient="records")))
        for idx, res in enumerate(out.get("results") or [], start=1):
            if not res.get("skipped") and res.get("columns") and res.get("rows"):
                sheets.append((f"{idx}_{res.get('op', 'result')}", res["columns"], res["rows"]))
        narr = out.get("narrative") or {}
        summary_rows = [{"Section": "Executive Summary", "Detail": narr.get("executive_summary", "")}]
        for f in narr.get("key_findings") or []:
            summary_rows.append({"Section": "Key Finding", "Detail": f})
        for rec in narr.get("recommendations") or []:
            summary_rows.append({"Section": "Recommendation", "Detail": rec})
        sheets.insert(0, ("AI Summary", ["Section", "Detail"], summary_rows))
        xlsx = export_rows_excel(sheets)
        return send_file(io.BytesIO(xlsx), as_attachment=True, download_name=f"analysis_report_{run_id}.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    if kind == "charts":
        charts_dir = Path(current_app.config["STORAGE"]) / "charts"
        pngs = sorted(charts_dir.glob(f"run_{run_id}_*.png"))
        if not pngs:
            abort(404)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in pngs:
                zf.write(p, arcname=p.name)
        buf.seek(0)
        return send_file(buf, as_attachment=True, download_name=f"charts_run_{run_id}.zip", mimetype="application/zip")

    if kind == "report" and (not r.report_path or not Path(r.report_path).exists()):
        if r.status != "completed":
            abort(404)
        out = r.result() or {}
        charts_dir = Path(current_app.config["STORAGE"]) / "charts"
        charts = []
        for ch in out.get("charts") or []:
            png_p = charts_dir / f"run_{run_id}_{ch.get('source_op', 0)}.png"
            charts.append({**ch, "png": str(png_p) if png_p.exists() else None})
        rep_path = Path(current_app.config["STORAGE"]) / "reports" / f"run_{run_id}.pdf"
        build_pdf(rep_path, r.dataset.original_name, r.prompt, out.get("cleaning", {}),
                  out.get("results", []), charts, out.get("narrative", {}))
        r.report_path = str(rep_path)
        db.session.commit()

    path = {"cleaned": r.cleaned_path, "report": r.report_path}.get(kind)
    if not path or not Path(path).exists():
        abort(404)
    name = f"cleaned_{stem}.csv" if kind == "cleaned" else f"analysis_report_{run_id}.pdf"
    return send_file(path, as_attachment=True, download_name=name)


# ---------- Upgraded Platform APIs ----------

@bp.route("/api/dashboard/charts")
@login_required
def api_dashboard_charts():
    ds_id = request.args.get("dataset_id", type=int)
    start_date = (request.args.get("start_date") or "").strip()
    end_date = (request.args.get("end_date") or "").strip()
    category = (request.args.get("category") or "").strip()
    payload = build_dashboard_charts(current_user.id, ds_id, start_date, end_date, category)
    payload["stats"] = get_dashboard_kpis(current_user.id)
    return jsonify(payload)


@bp.route("/api/datasets")
@login_required
def api_datasets():
    q = (request.args.get("q") or "").strip().lower()
    items = Dataset.query.filter_by(user_id=current_user.id).order_by(Dataset.id.desc()).all()
    if q:
        items = [d for d in items if q in d.original_name.lower()]
    return jsonify(datasets=[d.to_dict() for d in items])


@bp.route("/api/datasets/load-sample", methods=["POST"])
@login_required
def api_load_sample():
    sample_path = Path(current_app.config["BASE_DIR"]) / "sample_data" / "sales_data.csv"
    if not sample_path.exists():
        return jsonify(error="Sample dataset not found."), 404
    uploads_dir = Path(current_app.config["STORAGE"]) / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    dest = uploads_dir / f"{uuid.uuid4().hex}.csv"
    shutil.copy2(sample_path, dest)
    df = load_dataframe(dest)
    ds = Dataset(
        user_id=current_user.id,
        original_name="sales_data.csv",
        stored_path=str(dest),
        n_rows=len(df),
        n_cols=df.shape[1],
        file_size=dest.stat().st_size,
        file_type="csv",
        status="ready",
    )
    db.session.add(ds)
    db.session.add(Notification(
        user_id=current_user.id,
        title="Sample dataset loaded",
        message=f"sales_data.csv ({len(df):,} rows) added to your workspace.",
        kind="info",
        link="/datasets",
    ))
    db.session.commit()
    return jsonify(dataset=ds.to_dict())


@bp.route("/api/datasets/<int:ds_id>/schema")
@login_required
def api_dataset_schema(ds_id):
    ds = _own_dataset(ds_id)
    return jsonify(get_dataset_schema(ds))


@bp.route("/api/datasets/<int:ds_id>/preview")
@login_required
def api_dataset_preview(ds_id):
    ds = _own_dataset(ds_id)
    return jsonify(query_dataset_preview(
        ds,
        page=request.args.get("page", 1, type=int),
        per_page=request.args.get("per_page", 25, type=int),
        search=request.args.get("search", ""),
        sort_col=request.args.get("sort_col", ""),
        sort_dir=request.args.get("sort_dir", "asc"),
        filter_col=request.args.get("filter_col", ""),
        filter_val=request.args.get("filter_val", ""),
    ))


@bp.route("/api/datasets/<int:ds_id>", methods=["DELETE"])
@login_required
def api_dataset_delete(ds_id):
    ds = _own_dataset(ds_id)
    name = ds.original_name
    delete_dataset(ds)
    return jsonify(deleted=True, name=name)


@bp.route("/api/datasets/<int:ds_id>/export")
@login_required
def api_dataset_export(ds_id):
    ds = _own_dataset(ds_id)
    fmt = (request.args.get("format") or "xlsx").lower()
    df = load_dataframe(ds.stored_path).fillna("")
    stem = Path(ds.original_name).stem
    if fmt == "csv":
        data = df.to_csv(index=False).encode("utf-8-sig")
        return send_file(io.BytesIO(data), as_attachment=True, download_name=f"{stem}.csv", mimetype="text/csv")
    rows = [{str(k): (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
            for r in df.head(20000).to_dict(orient="records")]
    xlsx = export_rows_excel([(stem, [str(c) for c in df.columns], rows)])
    return send_file(io.BytesIO(xlsx), as_attachment=True, download_name=f"{stem}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/api/agents")
@login_required
def api_agents():
    return jsonify(get_agents_monitor(current_user.id))


@bp.route("/api/history/<int:run_id>", methods=["DELETE"])
@login_required
def api_history_delete(run_id):
    r = _own_run(run_id)
    for p in (r.cleaned_path, r.report_path):
        if p:
            Path(p).unlink(missing_ok=True)
    db.session.delete(r)
    db.session.commit()
    return jsonify(deleted=True)


@bp.route("/api/notifications")
@login_required
def api_notifications():
    items = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.id.desc()).limit(20).all()
    unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify(notifications=[n.to_dict() for n in items], unread=unread)


@bp.route("/api/notifications/read", methods=["POST"])
@login_required
def api_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return jsonify(ok=True)


@bp.route("/api/chat/history")
@login_required
def api_chat_history():
    msgs = ChatMessage.query.filter_by(user_id=current_user.id).order_by(ChatMessage.id.asc()).limit(60).all()
    return jsonify(messages=[m.to_dict() for m in msgs])


@bp.route("/api/chat/history", methods=["DELETE"])
@login_required
def api_chat_clear():
    ChatMessage.query.filter_by(user_id=current_user.id).delete()
    db.session.commit()
    return jsonify(cleared=True)


@bp.route("/api/chat", methods=["POST"])
@login_required
def api_chat():
    data = request.get_json(silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    ds_id = data.get("dataset_id")
    try:
        ds_id = int(ds_id) if ds_id else None
    except (TypeError, ValueError):
        ds_id = None
    try:
        res = handle_assistant_prompt(current_user.id, prompt, dataset_id=ds_id,
                                      create_dashboard=bool(data.get("create_dashboard")))
        return jsonify(res)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        log.exception("Chat assistant error")
        return jsonify(error=f"Assistant error: {e}"), 500


@bp.route("/api/chat/<int:msg_id>/download")
@login_required
def api_chat_download(msg_id):
    msg = db.session.get(ChatMessage, msg_id)
    if msg is None or msg.user_id != current_user.id:
        abort(404)
    payload = json.loads(msg.payload_json) if msg.payload_json else {}
    fmt = (request.args.get("format") or "json").lower()
    tables = payload.get("tables") or []
    if fmt == "xlsx" and tables:
        sheets = [(t.get("title", "Table"), t.get("columns", []), t.get("rows", [])) for t in tables]
        xlsx = export_rows_excel(sheets)
        return send_file(io.BytesIO(xlsx), as_attachment=True, download_name=f"ai_analysis_{msg_id}.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    out = json.dumps({"content": msg.content, **payload}, indent=2, default=str).encode("utf-8")
    return send_file(io.BytesIO(out), as_attachment=True, download_name=f"ai_analysis_{msg_id}.json",
                     mimetype="application/json")


# ---------- Conversational Data Input -> Excel -> LangGraph ----------

@bp.route("/api/chat-excel/session")
@login_required
def api_chat_excel_session():
    sess = get_or_create_chat_session(current_user.id)
    d = sess.to_dict()
    val = validate_extracted_table(d["columns"], d["records"])
    return jsonify(session=d, validation=val)


@bp.route("/api/chat-excel/session/reset", methods=["POST"])
@login_required
def api_chat_excel_reset():
    sess = reset_chat_session(current_user.id)
    d = sess.to_dict()
    return jsonify(session=d, validation=validate_extracted_table(d["columns"], d["records"]))


@bp.route("/api/chat-excel/message", methods=["POST"])
@login_required
def api_chat_excel_message():
    data = request.get_json(silent=True) or {}
    try:
        res = process_chat_message(current_app._get_current_object(), current_user.id, data.get("message", ""))
        return jsonify(res)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        log.exception("Chat-to-Excel message error")
        return jsonify(error=f"Extraction failed: {e}"), 500


@bp.route("/api/chat-excel/preview", methods=["PUT"])
@login_required
def api_chat_excel_preview():
    sess = get_or_create_chat_session(current_user.id)
    data = request.get_json(silent=True) or {}
    try:
        res = update_preview_data(sess, data.get("dataset_name"), data.get("columns"), data.get("records"))
        return jsonify(res)
    except ValueError as e:
        return jsonify(error=str(e)), 400


@bp.route("/api/chat-excel/generate-excel", methods=["POST"])
@login_required
def api_chat_excel_generate():
    sess = get_or_create_chat_session(current_user.id)
    try:
        res = generate_session_excel(sess, current_app.config["STORAGE"])
        return jsonify(res)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        log.exception("Excel generation error")
        return jsonify(error=f"Could not generate Excel: {e}"), 500


@bp.route("/api/chat-excel/analyze", methods=["POST"])
@login_required
def api_chat_excel_analyze():
    sess = get_or_create_chat_session(current_user.id)
    data = request.get_json(silent=True) or {}
    try:
        res = trigger_session_analysis(current_app._get_current_object(), sess, data.get("prompt", ""))
        return jsonify(res), 202
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        log.exception("Chat-to-Excel analysis error")
        return jsonify(error=f"Analysis failed: {e}"), 500


@bp.route("/api/chat-excel/download/excel")
@login_required
def api_chat_excel_download():
    sess = get_or_create_chat_session(current_user.id)
    if not sess.excel_path or not Path(sess.excel_path).exists():
        try:
            generate_session_excel(sess, current_app.config["STORAGE"])
        except ValueError:
            abort(404)
    elif sess.run_id:
        # Refresh workbook with Analysis Results sheet if run completed
        run_obj = db.session.get(AnalysisRun, sess.run_id)
        if run_obj and run_obj.status == "completed":
            generate_session_excel(sess, current_app.config["STORAGE"])
    ds = db.session.get(Dataset, sess.dataset_id) if sess.dataset_id else None
    dl_name = ds.original_name if ds else "extracted_dataset.xlsx"
    return send_file(sess.excel_path, as_attachment=True, download_name=dl_name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
