"""AI Assistant & AI Business Intelligence Assistant service.
All numbers come from deterministic pandas/numpy operations; Gemini only formats verified text."""
import json
import re

import numpy as np
import pandas as pd

from ..agents.coordinator import coordinator_node, heuristic_plan
from ..agents.llm import GeminiClient, extract_json
from ..agents.report import _fallback as report_fallback, ungrounded_numbers
from ..agents.schemas import Operation
from ..extensions import db
from ..models import BIDashboard, ChatMessage, DashboardWidget, Dataset, Notification
from ..tools.analysis_tools import find_col, monthly_trend, numeric_cols, pct_share, pick_date, pick_group, pick_metric, run_operation, top_n
from ..tools.cleaning_tools import clean_dataframe, is_text
from .bi_chart_service import build_studio_chart
from .file_service import load_dataframe


def _detect_anomalies(df: pd.DataFrame, cleaning_report: dict) -> list[str]:
    findings = []
    if cleaning_report["duplicates_removed"]:
        findings.append(f"Found {cleaning_report['duplicates_removed']:,} duplicate rows in the raw dataset.")
    for col, info in cleaning_report["missing_handling"].items():
        if info["count"]:
            findings.append(f"Column '{col}' had {info['count']:,} missing values (filled via {info['method']}).")
    for col, count in cleaning_report["outliers_flagged"].items():
        s = pd.to_numeric(df[col], errors="coerce").dropna()
        q1, q3 = s.quantile([0.25, 0.75])
        iqr = q3 - q1
        extreme = s[(s < q1 - 1.5 * iqr) | (s > q3 + 1.5 * iqr)]
        findings.append(
            f"'{col}' contains {count:,} IQR statistical outliers (range {extreme.min():,.2f} to {extreme.max():,.2f})."
        )
    date_col = pick_date(df)
    metric = pick_metric(df)
    if date_col and metric:
        try:
            mt = monthly_trend(df, date_col, metric, "sum")
            vals = [r[mt["y"]] for r in mt["rows"]]
            months = [r["Month"] for r in mt["rows"]]
            if len(vals) >= 3:
                diffs = [(months[i], ((vals[i] - vals[i - 1]) / vals[i - 1] * 100) if vals[i - 1] else 0)
                         for i in range(1, len(vals))]
                biggest = max(diffs, key=lambda x: abs(x[1]))
                findings.append(f"Largest month-over-month {metric} swing occurred in {biggest[0]} ({biggest[1]:+.1f}%).")
        except Exception:
            pass
    return findings or ["No major anomalies or statistical outliers were detected in this dataset."]


def _forecast_next_month(df: pd.DataFrame) -> dict | None:
    date_col = pick_date(df)
    metric = pick_metric(df)
    if not date_col or not metric:
        return None
    mt = monthly_trend(df, date_col, metric, "sum")
    rows = mt["rows"]
    if len(rows) < 2:
        return None
    y = np.array([r[mt["y"]] for r in rows], dtype=float)
    x = np.arange(len(y), dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    next_val = max(0.0, float(slope * len(y) + intercept))
    last_ts = pd.to_datetime(rows[-1]["Month"] + "-01")
    next_month = (last_ts + pd.DateOffset(months=1)).strftime("%Y-%m")
    return {
        "metric": metric,
        "next_month": next_month,
        "forecast": round(next_val, 2),
        "slope_per_month": round(float(slope), 2),
        "history_months": [r["Month"] for r in rows],
        "history_values": [float(v) for v in y],
    }


def _explain_dataset(df: pd.DataFrame, cleaning: dict, ds: Dataset) -> tuple[str, list[str]]:
    nums = [c for c in numeric_cols(df) if not c.lower().endswith("id")]
    cats = [c for c in df.columns if is_text(df[c])]
    dates = cleaning.get("datetime_columns", [])
    summary = (
        f"**{ds.original_name}** has {len(df):,} clean rows (from {cleaning['rows_raw']:,} raw rows) and {df.shape[1]} columns: "
        f"{len(nums)} numeric ({', '.join(nums[:5]) or 'none'}), "
        f"{len(cats)} categorical ({', '.join(cats[:5]) or 'none'}), and "
        f"{len(dates)} date column(s) ({', '.join(dates) or 'none'})."
    )
    if ds.extracted_text:
        summary += f"\n\nPDF text preview: {ds.extracted_text[:450]}..."
    bullets = []
    for c in nums[:4]:
        bullets.append(f"{c}: total {df[c].sum():,.2f}, average {df[c].mean():,.2f}, range {df[c].min():,.2f}–{df[c].max():,.2f}.")
    for c in cats[:3]:
        top_val = df[c].value_counts().index[0] if not df[c].dropna().empty else "N/A"
        bullets.append(f"{c}: {df[c].nunique()} unique categories (most frequent: {top_val}).")
    return summary, bullets


def _auto_bi_widgets(df: pd.DataFrame, ds: Dataset, user_id: int, prompt: str) -> list[dict]:
    """Select real columns and build a multi-widget Power BI-style dashboard layout."""
    date_col = pick_date(df)
    metric = pick_metric(df)
    prod_col = find_col(df, "Product") or pick_group(df)
    reg_col = find_col(df, "Region") or next(
        (c for c in df.columns if c != prod_col and is_text(df[c]) and 2 <= df[c].nunique() <= 30), None
    )
    qty_col = find_col(df, "Quantity") or next((c for c in numeric_cols(df) if c != metric and not c.lower().endswith("id")), None)

    widgets = []
    # KPI row (3 KPIs across 12 cols)
    if metric:
        widgets.append({"title": f"Total {metric}", "widget_type": "kpi", "x": 0, "y": 0, "w": 4, "h": 2, "color": "#6366f1",
                        "config": {"chart_type": "kpi", "y": metric, "agg": "sum"}})
        widgets.append({"title": f"Average {metric}", "widget_type": "kpi", "x": 4, "y": 0, "w": 4, "h": 2, "color": "#3b82f6",
                        "config": {"chart_type": "kpi", "y": metric, "agg": "mean"}})
    widgets.append({"title": "Total Records", "widget_type": "kpi", "x": 8, "y": 0, "w": 4, "h": 2, "color": "#8b5cf6",
                    "config": {"chart_type": "kpi", "agg": "count"}})

    cur_y = 2
    if date_col and metric:
        widgets.append({
            "title": f"Monthly {metric} Trend", "widget_type": "area", "x": 0, "y": cur_y, "w": 8, "h": 4, "color": "#6366f1",
            "config": {"chart_type": "area", "x": date_col, "y": metric, "agg": "sum"},
        })
    if reg_col and metric:
        widgets.append({
            "title": f"{metric} Share by {reg_col}", "widget_type": "donut", "x": 8 if date_col else 0, "y": cur_y, "w": 4, "h": 4, "color": "#06b6d4",
            "config": {"chart_type": "donut", "x": reg_col, "y": metric, "agg": "sum"},
        })
    cur_y += 4
    if prod_col and metric:
        widgets.append({
            "title": f"Top 5 {prod_col} by {metric}", "widget_type": "bar", "x": 0, "y": cur_y, "w": 6, "h": 4, "color": "#4f46e5",
            "config": {"chart_type": "bar", "x": prod_col, "y": metric, "agg": "sum", "limit": 5, "sort": "desc"},
        })
    if prod_col and reg_col and metric:
        widgets.append({
            "title": f"{metric} by {prod_col} & {reg_col}", "widget_type": "stacked_bar", "x": 6, "y": cur_y, "w": 6, "h": 4, "color": "#8b5cf6",
            "config": {"chart_type": "stacked_bar", "x": prod_col, "y": metric, "group_by": reg_col, "agg": "sum", "limit": 8},
        })
    elif qty_col and metric:
        widgets.append({
            "title": f"{metric} vs {qty_col}", "widget_type": "scatter", "x": 6, "y": cur_y, "w": 6, "h": 4, "color": "#10b981",
            "config": {"chart_type": "scatter", "x": qty_col, "y": metric},
        })

    rendered = []
    for w in widgets:
        spec = build_studio_chart(ds, user_id, w["config"])
        rendered.append({**w, "rendered": spec})
    return rendered


def handle_assistant_prompt(user_id: int, prompt: str, dataset_id: int = None, create_dashboard: bool = False) -> dict:
    """Process a natural-language analytics or BI Studio question with real computed results."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("Please enter a question or instruction.")

    ds = db.session.get(Dataset, dataset_id) if dataset_id else Dataset.query.filter_by(user_id=user_id).order_by(Dataset.id.desc()).first()
    if not ds or ds.user_id != user_id:
        raise ValueError("Please upload or select a dataset first.")

    # Store user message
    user_msg = ChatMessage(user_id=user_id, dataset_id=ds.id, role="user", content=prompt)
    db.session.add(user_msg)
    db.session.flush()

    df_raw = load_dataframe(ds.stored_path)
    df, cleaning = clean_dataframe(df_raw)
    p = prompt.lower()

    chart_spec = None
    tables = []
    facts = []
    recommendations = []
    widgets_built = []
    saved_dashboard = None
    reply_lines = []

    # Case 1: Full BI Dashboard generation
    if create_dashboard or re.search(r"\b(create|build|generate|make)\b.*\bdashboard\b", p):
        widgets_built = _auto_bi_widgets(df, ds, user_id, prompt)
        reply_lines.append(f"Built a {len(widgets_built)}-widget interactive BI dashboard from **{ds.original_name}**.")
        for wb in widgets_built[:4]:
            if wb.get("rendered", {}).get("kpi"):
                k = wb["rendered"]["kpi"]
                facts.append(f"{wb['title']}: {k['value']:,}" if isinstance(k['value'], (int, float)) else f"{wb['title']}: {k['value']}")
        if create_dashboard:
            dash = BIDashboard(user_id=user_id, title=f"AI Dashboard: {ds.original_name}",
                               description=f"Auto-generated from prompt: {prompt[:200]}")
            db.session.add(dash)
            db.session.flush()
            for w in widgets_built:
                db.session.add(DashboardWidget(
                    dashboard_id=dash.id, dataset_id=ds.id, title=w["title"],
                    widget_type=w["widget_type"], config_json=json.dumps(w["config"]),
                    x=w["x"], y=w["y"], w=w["w"], h=w["h"], color=w["color"],
                ))
            db.session.add(Notification(
                user_id=user_id, title="AI Dashboard created",
                message=f"Saved '{dash.title}' with {len(widgets_built)} widgets.",
                kind="success", link=f"/bi/dashboards?id={dash.id}",
            ))
            saved_dashboard = dash.to_dict()
        if widgets_built:
            first_chart = next((w["rendered"].get("plotly") for w in widgets_built if w["rendered"].get("plotly")), None)
            chart_spec = first_chart

    # Case 2: Explain dataset
    elif re.search(r"\b(explain|describe|overview|what is in|summarize|summary of)\b", p):
        summary, bullets = _explain_dataset(df, cleaning, ds)
        reply_lines.append(summary)
        facts.extend(bullets)
        recommendations.append("Try asking for top performers, regional share, monthly trends, or unusual patterns.")

    # Case 3: Unusual patterns / anomalies
    elif re.search(r"\b(unusual|anomal|outlier|pattern|weird|strange|spike|drop)\b", p):
        anomalies = _detect_anomalies(df, cleaning)
        reply_lines.append(f"Anomaly & pattern check on **{ds.original_name}**:")
        facts.extend(anomalies)
        metric = pick_metric(df)
        if metric:
            chart_spec = build_studio_chart(ds, user_id, {"chart_type": "histogram", "y": metric, "title": f"Distribution of {metric}"}).get("plotly")
        recommendations.append("Inspect extreme IQR outlier records and verify upstream data capture for missing/duplicate values.")

    # Case 4: Forecast next month
    elif re.search(r"\b(forecast|predict|next month|projection)\b", p):
        fc = _forecast_next_month(df)
        if fc:
            reply_lines.append(
                f"Linear trend forecast on **{fc['metric']}** projects **{fc['next_month']}** at **{fc['forecast']:,.2f}** "
                f"(monthly slope: {fc['slope_per_month']:+,.2f})."
            )
            facts.append(f"Based on {len(fc['history_months'])} historical months ({fc['history_months'][0]} to {fc['history_months'][-1]}).")
            facts.append(f"Projected {fc['next_month']} {fc['metric']}: {fc['forecast']:,.2f}.")
            chart_spec = {
                "data": [
                    {"type": "scatter", "mode": "lines+markers", "name": "Actual",
                     "x": fc["history_months"], "y": fc["history_values"], "line": {"color": "#6366f1", "width": 3}},
                    {"type": "scatter", "mode": "lines+markers", "name": "Forecast",
                     "x": [fc["history_months"][-1], fc["next_month"]],
                     "y": [fc["history_values"][-1], fc["forecast"]],
                     "line": {"color": "#10b981", "width": 3, "dash": "dash"}, "marker": {"size": 10}},
                ],
                "layout": {"title": f"{fc['metric']} Forecast ({fc['next_month']})", "xaxis": {"title": "Month"}, "yaxis": {"title": fc["metric"]}},
            }
            recommendations.append("Use the linear projection alongside seasonality checks before locking inventory or budget.")
        else:
            reply_lines.append("A date column and numeric metric with at least 2 months of data are needed to forecast.")

    # Case 5: Year-over-year / period comparison or underperforming regions or general analytical question
    else:
        plan = heuristic_plan(prompt, df)
        # Enhance heuristic detection for "underperforming", "lowest", "region", "segmentation"
        metric = pick_metric(df)
        reg_col = find_col(df, "Region") or pick_group(df)
        if re.search(r"underperform|lowest|worst|weakest", p) and reg_col and metric:
            res = run_operation(df, Operation(op="group_agg", group_by=reg_col, metric=metric, agg="sum"))
            if not res.get("skipped"):
                lowest = res["rows"][-1]
                highest = res["rows"][0]
                reply_lines.append(f"**{lowest[reg_col]}** is the lowest-performing {reg_col} ({lowest[res['y']]:,.2f}), compared to leader **{highest[reg_col]}** ({highest[res['y']]:,.2f}).")
                facts.extend(res["facts"])
                tables.append({"title": res["title"], "columns": res["columns"], "rows": res["rows"]})
                chart_spec = build_studio_chart(ds, user_id, {"chart_type": "bar", "x": reg_col, "y": metric, "sort": "asc", "title": f"{metric} by {reg_col} (Lowest First)"}).get("plotly")
                recommendations.append(f"Review pricing, marketing reach, and product mix in {lowest[reg_col]} to close the gap with {highest[reg_col]}.")
        elif re.search(r"segment|customer", p) and metric:
            seg_col = find_col(df, "Segment") or find_col(df, "Customer") or reg_col or pick_group(df)
            res = run_operation(df, Operation(op="pct_share", group_by=seg_col, metric=metric))
            if not res.get("skipped"):
                reply_lines.append(f"Segmentation breakdown by **{seg_col}** on **{metric}**:")
                facts.extend(res["facts"])
                tables.append({"title": res["title"], "columns": res["columns"], "rows": res["rows"]})
                chart_spec = build_studio_chart(ds, user_id, {"chart_type": "donut", "x": seg_col, "y": metric, "title": f"{metric} Segmentation by {seg_col}"}).get("plotly")
        elif re.search(r"compare.*year|year.*year|yoy|last year|this year", p) and pick_date(df) and metric:
            dcol = pick_date(df)
            work = df[[dcol, metric]].dropna().copy()
            work["Year"] = work[dcol].dt.year.astype(str)
            work["MonthNum"] = work[dcol].dt.month
            years = sorted(work["Year"].unique())
            if len(years) >= 2:
                piv = work.pivot_table(index="MonthNum", columns="Year", values=metric, aggfunc="sum", fill_value=0).sort_index()
                traces = [{"type": "scatter", "mode": "lines+markers", "name": yr,
                           "x": [f"M{m:02d}" for m in piv.index],
                           "y": [round(float(v), 2) for v in piv[yr].values]} for yr in piv.columns]
                chart_spec = {"data": traces, "layout": {"title": f"Year-over-Year {metric} Comparison", "xaxis": {"title": "Month"}, "yaxis": {"title": metric}}}
                yr_totals = work.groupby("Year")[metric].sum()
                facts.extend([f"{yr}: {tot:,.2f}" for yr, tot in yr_totals.items()])
                reply_lines.append(f"Compared {metric} across years: " + ", ".join(facts))
            else:
                # Split first half vs second half of the year/period
                mid = work[dcol].min() + (work[dcol].max() - work[dcol].min()) / 2
                h1 = work[work[dcol] <= mid][metric].sum()
                h2 = work[work[dcol] > mid][metric].sum()
                pct = ((h2 - h1) / h1 * 100) if h1 else 0
                reply_lines.append(f"Dataset spans a single year ({years[0] if years else 'N/A'}). Comparing First Half ({h1:,.2f}) vs Second Half ({h2:,.2f}): **{pct:+.1f}%** change.")
                facts.append(f"First Half {metric}: {h1:,.2f}")
                facts.append(f"Second Half {metric}: {h2:,.2f} ({pct:+.1f}%)")
                chart_spec = build_studio_chart(ds, user_id, {"chart_type": "area", "x": dcol, "y": metric, "title": f"{metric} Progression ({years[0]})"}).get("plotly")
        else:
            results = [run_operation(df, op) for op in plan.operations]
            fb = report_fallback(results, cleaning)
            for r in results:
                if not r.get("skipped"):
                    facts.extend(r["facts"][:2])
                    if r.get("rows") and r["op"] != "describe":
                        tables.append({"title": r["title"], "columns": r["columns"], "rows": r["rows"]})
            recommendations.extend(fb.get("recommendations", []))
            # Pick best chart from primary non-describe operation
            primary = next((r for r in results if not r.get("skipped") and r["op"] != "describe"), None)
            if primary:
                kind_map = {"pct_share": "donut", "monthly_trend": "area", "correlation": "heatmap", "top_n": "bar", "group_agg": "bar"}
                c_res = build_studio_chart(ds, user_id, {
                    "chart_type": kind_map.get(primary["op"], "bar"),
                    "x": primary.get("x"),
                    "y": primary.get("y") if primary.get("y") in df.columns else metric,
                    "title": primary["title"],
                })
                chart_spec = c_res.get("plotly")
            reply_lines.append(fb["executive_summary"])

    # Optional Gemini polish strictly grounded in computed facts
    llm = GeminiClient()
    if llm.available and facts and not widgets_built:
        try:
            facts_blob = "\n".join(facts)
            raw = llm.generate(
                f"Dataset: {ds.original_name}\nQuestion: {prompt}\nComputed Facts:\n{facts_blob}\n\n"
                "Write a concise 2-3 sentence business answer using ONLY numbers present verbatim in Computed Facts, "
                "plus 2 short improvement suggestions.",
                system="You are an enterprise BI assistant. Never invent numbers not in Computed Facts.",
                json_mode=False,
            )
            if not ungrounded_numbers(raw, facts_blob):
                reply_lines = [raw.strip()]
        except Exception:
            pass

    if not recommendations:
        recommendations.append("Ask follow-up questions to filter by region, inspect correlations, or add charts to BI Studio.")

    full_text = "\n\n".join(reply_lines)
    if facts and not any(f in full_text for f in facts[:2]):
        full_text += "\n\nKey Findings:\n" + "\n".join(f"• {f}" for f in facts[:6])
    if recommendations:
        full_text += "\n\nSuggested Improvements:\n" + "\n".join(f"• {r}" for r in recommendations[:3])

    payload = {
        "dataset": ds.to_dict(),
        "facts": facts,
        "recommendations": recommendations,
        "tables": tables,
        "widgets": widgets_built,
        "saved_dashboard": saved_dashboard,
    }
    assistant_msg = ChatMessage(
        user_id=user_id,
        dataset_id=ds.id,
        role="assistant",
        content=full_text,
        chart_json=json.dumps(chart_spec) if chart_spec else None,
        payload_json=json.dumps(payload, default=str),
    )
    db.session.add(assistant_msg)
    db.session.commit()

    return {
        "message": assistant_msg.to_dict(),
        "chart": chart_spec,
        "payload": payload,
    }

