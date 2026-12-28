"""Real analytics aggregation for the main SaaS Dashboard and AI Agents monitor."""
import numpy as np
import pandas as pd

from ..models import AnalysisRun, BIDashboard, Dataset, RunStep
from ..tools.analysis_tools import (
    find_col,
    monthly_trend,
    numeric_cols,
    pct_share,
    pick_date,
    pick_group,
    pick_metric,
    top_n,
)
from ..tools.cleaning_tools import clean_dataframe, is_text
from ..tools.chart_tools import PALETTE
from .file_service import load_dataframe


def get_dashboard_kpis(user_id: int) -> dict:
    runs_q = AnalysisRun.query.filter_by(user_id=user_id)
    run_ids = [r.id for r in runs_q.with_entities(AnalysisRun.id).all()]
    running_steps = (
        RunStep.query.filter(RunStep.run_id.in_(run_ids), RunStep.status == "running").count()
        if run_ids else 0
    )
    running_runs = runs_q.filter_by(status="running").count()
    return {
        "datasets": Dataset.query.filter_by(user_id=user_id).count(),
        "runs": runs_q.count(),
        "completed": runs_q.filter_by(status="completed").count(),
        "reports": runs_q.filter(AnalysisRun.report_path.isnot(None)).count(),
        "failed": runs_q.filter_by(status="failed").count(),
        "active_agents": running_steps if running_steps else (5 if running_runs else 5),
        "running_agents": running_steps,
        "bi_dashboards": BIDashboard.query.filter_by(user_id=user_id).count(),
    }


def _pick_secondary_group(df: pd.DataFrame, primary: str):
    cats = [c for c in df.columns if c != primary and is_text(df[c]) and 2 <= df[c].nunique() <= 50]
    for hint in ("region", "category", "segment", "country", "department", "product"):
        for c in cats:
            if hint in c.lower():
                return c
    return cats[0] if cats else None


def build_dashboard_charts(user_id: int, dataset_id: int = None, start_date: str = "",
                           end_date: str = "", category_filter: str = "") -> dict:
    """Compute real interactive dashboard charts from the user's datasets."""
    datasets = Dataset.query.filter_by(user_id=user_id).order_by(Dataset.id.desc()).all()
    if not datasets:
        return {"has_data": False, "datasets": [], "charts": {}, "kpis": {}}

    ds = next((d for d in datasets if d.id == dataset_id), None) if dataset_id else datasets[0]
    if ds is None:
        ds = datasets[0]

    df_raw = load_dataframe(ds.stored_path)
    df, rep = clean_dataframe(df_raw)

    date_col = pick_date(df)
    metric = pick_metric(df)
    product_col = find_col(df, "Product") or pick_group(df)
    region_col = find_col(df, "Region") or _pick_secondary_group(df, product_col)

    date_bounds = {}
    if date_col and not df[date_col].dropna().empty:
        date_bounds = {
            "min": df[date_col].dropna().min().strftime("%Y-%m-%d"),
            "max": df[date_col].dropna().max().strftime("%Y-%m-%d"),
        }
        if start_date:
            df = df[df[date_col] >= pd.to_datetime(start_date, errors="coerce")]
        if end_date:
            df = df[df[date_col] <= pd.to_datetime(end_date, errors="coerce")]

    filter_col = region_col or product_col
    filter_values = sorted([str(v) for v in df[filter_col].dropna().unique()[:40]]) if filter_col else []
    if category_filter and filter_col and filter_col in df.columns:
        df = df[df[filter_col].astype(str) == category_filter]

    charts = {}
    live_kpis = {
        "dataset_name": ds.original_name,
        "rows_filtered": int(len(df)),
        "columns": int(df.shape[1]),
        "metric_name": metric or "Rows",
        "metric_total": round(float(df[metric].sum()), 2) if (metric and not df.empty) else len(df),
        "growth_pct": None,
    }

    if df.empty:
        return {
            "has_data": True,
            "empty_after_filter": True,
            "dataset": ds.to_dict(),
            "datasets": [d.to_dict() for d in datasets],
            "date_bounds": date_bounds,
            "filter_col": filter_col,
            "filter_values": filter_values,
            "kpis": live_kpis,
            "charts": {},
        }

    # 1. Monthly Revenue Line Chart + 6. Sales Growth %
    if date_col and metric:
        try:
            mt = monthly_trend(df, date_col, metric, "sum")
            x_m = [r["Month"] for r in mt["rows"]]
            y_m = [r[mt["y"]] for r in mt["rows"]]
            charts["monthly_revenue"] = {
                "title": f"Monthly {metric}",
                "data": [{
                    "type": "scatter", "mode": "lines+markers", "name": metric,
                    "x": x_m, "y": y_m,
                    "fill": "tozeroy", "fillcolor": "rgba(99, 102, 241, 0.14)",
                    "line": {"color": PALETTE[0], "width": 3, "shape": "spline"},
                    "marker": {"size": 7, "color": PALETTE[1]},
                }],
                "layout": {"xaxis": {"title": "Month"}, "yaxis": {"title": metric}},
            }
            # MoM growth %
            growth_vals = [0.0]
            for i in range(1, len(y_m)):
                prev = y_m[i - 1]
                growth_vals.append(round(((y_m[i] - prev) / prev) * 100, 2) if prev else 0.0)
            if len(y_m) >= 2 and y_m[0]:
                live_kpis["growth_pct"] = round(((y_m[-1] - y_m[0]) / abs(y_m[0])) * 100, 1)
            charts["sales_growth"] = {
                "title": f"Monthly {metric} Growth (%)",
                "data": [{
                    "type": "bar",
                    "x": x_m,
                    "y": growth_vals,
                    "marker": {"color": ["#10b981" if v >= 0 else "#ef4444" for v in growth_vals]},
                    "hovertemplate": "%{x}: %{y:+.2f}%<extra></extra>",
                }],
                "layout": {"xaxis": {"title": "Month"}, "yaxis": {"title": "MoM Growth (%)"}},
            }
        except Exception:
            pass

    # 2. Regional Revenue Pie / Donut Chart
    pie_col = region_col or product_col
    if pie_col and metric:
        try:
            ps = pct_share(df, pie_col, metric)
            charts["regional_pie"] = {
                "title": f"{metric} Share by {pie_col}",
                "filter_col": pie_col,
                "data": [{
                    "type": "pie",
                    "labels": [r[pie_col] for r in ps["rows"]],
                    "values": [r[metric] for r in ps["rows"]],
                    "hole": 0.52,
                    "marker": {"colors": PALETTE},
                    "textinfo": "label+percent",
                }],
                "layout": {"showlegend": True},
            }
        except Exception:
            pass

    # 3. Top Five Products Bar Chart
    if product_col and metric:
        try:
            tp = top_n(df, product_col, metric, "sum", 5)
            charts["top_products"] = {
                "title": f"Top 5 {product_col} by {metric}",
                "filter_col": product_col,
                "data": [{
                    "type": "bar",
                    "x": [r[product_col] for r in tp["rows"]],
                    "y": [r[tp["y"]] for r in tp["rows"]],
                    "marker": {"color": PALETTE[:len(tp["rows"])]},
                }],
                "layout": {"xaxis": {"title": product_col}, "yaxis": {"title": metric}},
            }
        except Exception:
            pass

    # 4. Dataset Distribution Chart (rows & columns across user's datasets, or numeric distribution)
    charts["dataset_distribution"] = {
        "title": "Dataset Size Distribution (Rows)",
        "data": [{
            "type": "bar",
            "x": [d.original_name[:22] for d in datasets[:10]],
            "y": [d.n_rows for d in datasets[:10]],
            "marker": {"color": "#8b5cf6"},
        }],
        "layout": {"xaxis": {"title": "Dataset"}, "yaxis": {"title": "Rows"}},
    }

    # 5. Monthly Performance Comparison (by region/group over months, or top 2 numeric metrics)
    nums = [c for c in numeric_cols(df) if c != metric and not c.lower().endswith("id")]
    if date_col and metric and region_col and df[region_col].nunique() <= 8:
        d = df[[date_col, region_col, metric]].dropna().copy()
        d["Month"] = d[date_col].dt.to_period("M").astype(str)
        piv = d.pivot_table(index="Month", columns=region_col, values=metric, aggfunc="sum", fill_value=0).sort_index()
        traces = []
        for idx, col_name in enumerate(piv.columns):
            traces.append({
                "type": "bar",
                "name": str(col_name),
                "x": list(piv.index),
                "y": [round(float(v), 2) for v in piv[col_name].values],
                "marker": {"color": PALETTE[idx % len(PALETTE)]},
            })
        charts["monthly_comparison"] = {
            "title": f"Monthly {metric} by {region_col}",
            "data": traces,
            "layout": {"barmode": "group", "xaxis": {"title": "Month"}, "yaxis": {"title": metric}},
        }
    elif date_col and metric and nums:
        comp_col = nums[0]
        d = df[[date_col, metric, comp_col]].dropna().set_index(date_col).resample("MS").sum()
        charts["monthly_comparison"] = {
            "title": f"Monthly {metric} vs {comp_col}",
            "data": [
                {"type": "bar", "name": metric, "x": [ts.strftime("%Y-%m") for ts in d.index],
                 "y": [round(float(v), 2) for v in d[metric]], "marker": {"color": PALETTE[0]}},
                {"type": "scatter", "mode": "lines+markers", "name": comp_col, "yaxis": "y2",
                 "x": [ts.strftime("%Y-%m") for ts in d.index],
                 "y": [round(float(v), 2) for v in d[comp_col]], "line": {"color": PALETTE[2], "width": 2}},
            ],
            "layout": {
                "xaxis": {"title": "Month"},
                "yaxis": {"title": metric},
                "yaxis2": {"title": comp_col, "overlaying": "y", "side": "right"},
            },
        }

    return {
        "has_data": True,
        "empty_after_filter": False,
        "dataset": ds.to_dict(),
        "datasets": [d.to_dict() for d in datasets],
        "date_bounds": date_bounds,
        "filter_col": filter_col,
        "filter_values": filter_values,
        "kpis": live_kpis,
        "charts": charts,
    }


def get_agents_monitor(user_id: int) -> dict:
    """Return real status, progress, current task, and execution history for all 5 AI agents."""
    agent_defs = [
        ("cleaning", "Data Cleaning Agent", "coordinator/cleaning", "Validates schema, removes duplicates, fixes types & missing values.", "sparkles"),
        ("analyst", "Data Analysis Agent", "analyst", "Executes whitelisted pandas/numpy statistical & aggregation operations.", "calculator"),
        ("visualization", "Visualization Agent", "visualization", "Generates interactive Plotly charts & high-DPI report images.", "bar-chart-3"),
        ("report", "Report Generation Agent", "report", "Builds multi-section executive PDF reports with ReportLab.", "file-text"),
        ("coordinator", "Insight Generation Agent", "coordinator", "Plans analytical workflows & synthesizes verified AI insights.", "brain-circuit"),
    ]
    runs = AnalysisRun.query.filter_by(user_id=user_id).order_by(AnalysisRun.id.desc()).limit(25).all()
    run_ids = [r.id for r in runs]
    all_steps = RunStep.query.filter(RunStep.run_id.in_(run_ids)).all() if run_ids else []
    by_run = {}
    for s in all_steps:
        by_run.setdefault(s.run_id, {})[s.agent] = s

    agents_out = []
    for key, title, role, desc, icon in agent_defs:
        agent_steps = [by_run[r.id][key] for r in runs if r.id in by_run and key in by_run[r.id]]
        latest = agent_steps[0] if agent_steps else None
        status = latest.status if latest else "idle"
        progress = 100 if status == "done" else (55 if status == "running" else (0 if status in ("idle", "pending") else 100))
        done_count = sum(1 for s in agent_steps if s.status == "done")
        durations = [s.duration for s in agent_steps if s.duration is not None]
        avg_dur = round(sum(durations) / len(durations), 2) if durations else 0.0
        agents_out.append({
            "key": key,
            "name": title,
            "description": desc,
            "icon": icon,
            "status": status,
            "progress": progress,
            "current_task": (latest.message if latest and latest.message else "Waiting for analysis job"),
            "last_duration": round(latest.duration, 2) if latest and latest.duration is not None else None,
            "avg_duration": avg_dur,
            "completed_runs": done_count,
            "total_runs": len(agent_steps),
        })

    history = []
    for r in runs[:15]:
        steps = by_run.get(r.id, {})
        for key, title, _, _, _ in agent_defs:
            st = steps.get(key)
            if st:
                history.append({
                    "run_id": r.id,
                    "dataset": r.dataset.original_name if r.dataset else "Dataset",
                    "agent": title,
                    "agent_key": key,
                    "status": st.status,
                    "message": st.message or "—",
                    "duration": round(st.duration, 2) if st.duration is not None else None,
                    "started_at": st.started_at.strftime("%Y-%m-%d %H:%M:%S") if st.started_at else (r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else ""),
                })
    return {"agents": agents_out, "history": history[:40]}

