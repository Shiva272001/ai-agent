"""Tableau-style Visualization Studio & Power BI widget rendering engine.
All computations run deterministically via pandas/numpy."""
import numpy as np
import pandas as pd
from pandas.api.types import is_datetime64_any_dtype, is_numeric_dtype

from ..models import CalculatedField, Dataset, TableRelationship
from ..tools.analysis_tools import numeric_cols, pick_date, pick_group, pick_metric
from ..tools.chart_tools import PALETTE
from ..tools.cleaning_tools import clean_dataframe, is_text
from .expression_engine import apply_calculated_fields
from .file_service import load_dataframe

SUPPORTED_CHARTS = [
    {"id": "bar", "label": "Bar Chart", "icon": "bar-chart-2"},
    {"id": "stacked_bar", "label": "Stacked Bar", "icon": "bar-chart-horizontal"},
    {"id": "line", "label": "Line Chart", "icon": "trending-up"},
    {"id": "area", "label": "Area Chart", "icon": "area-chart"},
    {"id": "pie", "label": "Pie Chart", "icon": "pie-chart"},
    {"id": "donut", "label": "Donut Chart", "icon": "circle-dot"},
    {"id": "scatter", "label": "Scatter Plot", "icon": "scatter-chart"},
    {"id": "bubble", "label": "Bubble Chart", "icon": "circle"},
    {"id": "heatmap", "label": "Heatmap", "icon": "grid-3x3"},
    {"id": "treemap", "label": "Treemap", "icon": "layout-grid"},
    {"id": "histogram", "label": "Histogram", "icon": "bar-chart"},
    {"id": "funnel", "label": "Funnel Chart", "icon": "filter"},
    {"id": "waterfall", "label": "Waterfall Chart", "icon": "sliders-vertical"},
    {"id": "geo", "label": "Geographic Map", "icon": "globe"},
    {"id": "kpi", "label": "KPI Card", "icon": "gauge"},
    {"id": "table", "label": "Data Table", "icon": "table"},
    {"id": "pivot", "label": "Pivot Table", "icon": "table-2"},
]


def load_modeled_dataframe(dataset: Dataset, user_id: int, use_model: bool = False):
    """Load cleaned dataset, optionally joining related datasets & applying calculated fields."""
    df_raw = load_dataframe(dataset.stored_path)
    df, rep = clean_dataframe(df_raw)

    if use_model:
        rels = TableRelationship.query.filter_by(user_id=user_id, left_dataset_id=dataset.id).all()
        for rel in rels:
            if rel.right_dataset and rel.left_column in df.columns:
                rdf, _ = clean_dataframe(load_dataframe(rel.right_dataset.stored_path))
                if rel.right_column in rdf.columns:
                    how = rel.join_type if rel.join_type in ("left", "inner", "outer") else "left"
                    suffix = f"_{rel.right_dataset.id}"
                    if rel.cardinality in ("one_to_one", "one_to_many"):
                        rdf = rdf.drop_duplicates(subset=[rel.right_column])
                    df = df.merge(rdf, left_on=rel.left_column, right_on=rel.right_column, how=how, suffixes=("", suffix))

    fields = CalculatedField.query.filter_by(user_id=user_id, dataset_id=dataset.id).all()
    df, measures = apply_calculated_fields(df, fields)
    return df, rep, measures


def apply_filters(df: pd.DataFrame, filters: dict) -> pd.DataFrame:
    """Apply date range, multi-select, search, and cross-filter rules to a DataFrame."""
    if not filters:
        return df
    out = df.copy()
    date_col = filters.get("date_column") or pick_date(out)
    start_date = filters.get("start_date")
    end_date = filters.get("end_date")
    if date_col and date_col in out.columns and (start_date or end_date):
        dt = pd.to_datetime(out[date_col], errors="coerce")
        if start_date:
            out = out[dt >= pd.to_datetime(start_date, errors="coerce")]
            dt = dt.loc[out.index]
        if end_date:
            out = out[dt <= pd.to_datetime(end_date, errors="coerce")]

    for col, vals in (filters.get("values") or {}).items():
        if col in out.columns and vals:
            if isinstance(vals, (list, tuple, set)):
                allowed = {str(v) for v in vals if str(v) != ""}
                if allowed:
                    out = out[out[col].astype(str).isin(allowed)]
            elif str(vals):
                out = out[out[col].astype(str) == str(vals)]

    cross = filters.get("cross_filter") or {}
    if cross.get("column") in out.columns and cross.get("value") not in (None, ""):
        out = out[out[cross["column"]].astype(str) == str(cross["value"])]

    q = (filters.get("search") or "").strip().lower()
    if q:
        mask = out.apply(lambda col: col.astype(str).str.lower().str.contains(q, regex=False, na=False)).any(axis=1)
        out = out[mask]
    return out


def _agg_series(df: pd.DataFrame, group_cols: list[str], metric: str, agg: str) -> pd.DataFrame:
    agg = (agg or "sum").lower()
    if agg == "count":
        g = df.groupby(group_cols, dropna=False).size().reset_index(name="Count")
        return g
    s = pd.to_numeric(df[metric], errors="coerce")
    tmp = df[group_cols].copy()
    tmp[metric] = s
    fn = {"sum": "sum", "mean": "mean", "avg": "mean", "median": "median", "min": "min", "max": "max"}.get(agg, "sum")
    return getattr(tmp.groupby(group_cols, dropna=False)[metric], fn)().reset_index()


def build_studio_chart(dataset: Dataset, user_id: int, spec: dict, filters: dict = None) -> dict:
    """Build a Plotly.js spec, KPI summary, or Table/Pivot payload for Visualization Studio / BI widgets."""
    df, _, measures = load_modeled_dataframe(dataset, user_id, use_model=bool(spec.get("use_model")))
    df = apply_filters(df, filters or spec.get("filters") or {})

    chart_type = (spec.get("chart_type") or "bar").lower()
    x_col = spec.get("x") if spec.get("x") in df.columns else None
    y_col = spec.get("y") if spec.get("y") in df.columns else None
    group_col = spec.get("group_by") if spec.get("group_by") in df.columns else None
    size_col = spec.get("size") if spec.get("size") in df.columns else None
    agg = (spec.get("agg") or "sum").lower()
    sort_dir = (spec.get("sort") or "desc").lower()
    limit = max(1, min(int(spec.get("limit") or 20), 200))
    color = spec.get("color") or PALETTE[0]
    title = spec.get("title") or ""

    if df.empty:
        return {"chart_type": chart_type, "title": title or "No matching records", "empty": True,
                "plotly": None, "rows": [], "columns": [], "measures": measures}

    if x_col is None:
        x_col = pick_date(df) if chart_type in ("line", "area") else pick_group(df)
        if x_col is None and len(df.columns):
            x_col = str(df.columns[0])
    if y_col is None:
        y_col = pick_metric(df)

    # KPI Card
    if chart_type == "kpi":
        measure_name = spec.get("measure")
        if measure_name and measure_name in measures:
            val = measures[measure_name]
            label = measure_name
        elif y_col and is_numeric_dtype(df[y_col]):
            s = pd.to_numeric(df[y_col], errors="coerce").dropna()
            fn_map = {"sum": s.sum, "mean": s.mean, "avg": s.mean, "median": s.median, "min": s.min, "max": s.max, "count": lambda: len(s)}
            val = round(float(fn_map.get(agg, s.sum)()), 2) if not s.empty else 0
            label = f"{agg.upper()}({y_col})" if agg != "sum" else y_col
        else:
            val = int(len(df))
            label = "Row Count"
        return {
            "chart_type": "kpi",
            "title": title or label,
            "kpi": {"value": val, "label": label, "rows": int(len(df)), "color": color},
            "measures": measures,
        }

    # Table
    if chart_type == "table":
        cols = [c for c in (spec.get("columns") or list(df.columns[:8])) if c in df.columns] or list(df.columns[:8])
        tdf = df[cols].copy()
        if sort_dir in ("asc", "desc") and (y_col or cols[0]) in tdf.columns:
            sc = y_col if y_col in tdf.columns else cols[0]
            tdf = tdf.sort_values(sc, ascending=(sort_dir == "asc"), na_position="last")
        tdf = tdf.head(limit).fillna("")
        rows = [{c: (v.isoformat() if hasattr(v, "isoformat") else (round(float(v), 2) if isinstance(v, float) else v))
                 for c, v in r.items()} for r in tdf.to_dict(orient="records")]
        return {"chart_type": "table", "title": title or f"{dataset.original_name} Table", "columns": cols, "rows": rows, "measures": measures}

    # Pivot Table
    if chart_type == "pivot":
        r_col = x_col or pick_group(df)
        c_col = group_col
        v_col = y_col or pick_metric(df)
        if not r_col or not v_col:
            raise ValueError("Pivot table requires at least a row dimension and a numeric measure.")
        fn = {"sum": "sum", "mean": "mean", "avg": "mean", "count": "count", "min": "min", "max": "max"}.get(agg, "sum")
        if c_col and c_col != r_col:
            piv = pd.pivot_table(df, index=r_col, columns=c_col, values=v_col, aggfunc=fn, fill_value=0)
            piv = piv.head(limit).reset_index()
            cols = [str(c) for c in piv.columns]
            rows = [{str(k): (round(float(v), 2) if isinstance(v, (float, np.floating)) else v) for k, v in row.items()}
                    for row in piv.to_dict(orient="records")]
        else:
            agg_df = _agg_series(df, [r_col], v_col, agg).head(limit)
            cols = [str(c) for c in agg_df.columns]
            rows = agg_df.to_dict(orient="records")
        return {"chart_type": "pivot", "title": title or f"Pivot: {v_col} by {r_col}", "columns": cols, "rows": rows, "measures": measures}

    # Correlation Heatmap when no categorical group or explicitly numeric heatmap
    if chart_type == "heatmap" and (not x_col or (is_numeric_dtype(df[x_col]) and not group_col)):
        nums = [c for c in numeric_cols(df) if not c.lower().endswith("id")][:12]
        if len(nums) >= 2:
            corr = df[nums].corr().round(2)
            fig = {
                "data": [{"type": "heatmap", "z": corr.values.tolist(), "x": nums, "y": nums,
                          "zmin": -1, "zmax": 1, "colorscale": "RdBu", "reversescale": True}],
                "layout": {"title": title or "Correlation Heatmap", "margin": {"l": 70, "r": 30, "t": 50, "b": 70}},
            }
            return {"chart_type": "heatmap", "title": title or "Correlation Heatmap", "plotly": fig, "rows": [], "columns": nums}

    if chart_type == "heatmap" and x_col and group_col and y_col:
        piv = pd.pivot_table(df, index=group_col, columns=x_col, values=y_col, aggfunc="sum", fill_value=0)
        fig = {
            "data": [{"type": "heatmap", "z": piv.values.tolist(), "x": [str(c) for c in piv.columns],
                      "y": [str(r) for r in piv.index], "colorscale": "Viridis"}],
            "layout": {"title": title or f"{y_col} Heatmap ({group_col} × {x_col})", "margin": {"l": 90, "r": 30, "t": 50, "b": 60}},
        }
        return {"chart_type": "heatmap", "title": title or "Heatmap", "plotly": fig, "rows": [], "columns": []}

    # Histogram
    if chart_type == "histogram":
        col = y_col or x_col
        vals = pd.to_numeric(df[col], errors="coerce").dropna().tolist()
        fig = {
            "data": [{"type": "histogram", "x": vals, "marker": {"color": color}}],
            "layout": {"title": title or f"Distribution of {col}", "xaxis": {"title": col}, "yaxis": {"title": "Count"},
                       "margin": {"l": 55, "r": 25, "t": 50, "b": 55}},
        }
        return {"chart_type": "histogram", "title": title or f"Distribution of {col}", "plotly": fig, "rows": [], "columns": [col]}

    # Scatter / Bubble
    if chart_type in ("scatter", "bubble"):
        sx = x_col if (x_col and is_numeric_dtype(df[x_col])) else (numeric_cols(df)[0] if numeric_cols(df) else x_col)
        sy = y_col or (numeric_cols(df)[1] if len(numeric_cols(df)) > 1 else sx)
        sdf = df[[c for c in dict.fromkeys([sx, sy, group_col, size_col]) if c]].dropna().head(400)
        traces = []
        if group_col and group_col in sdf.columns:
            for idx, (gname, sub) in enumerate(sdf.groupby(group_col)):
                marker = {"color": PALETTE[idx % len(PALETTE)], "opacity": 0.8}
                if chart_type == "bubble" and size_col and size_col in sub.columns:
                    sz = pd.to_numeric(sub[size_col], errors="coerce").fillna(1).clip(lower=1)
                    marker["size"] = (sz / (sz.max() or 1) * 38 + 6).tolist()
                else:
                    marker["size"] = 10
                traces.append({"type": "scatter", "mode": "markers", "name": str(gname),
                               "x": sub[sx].tolist(), "y": sub[sy].tolist(), "marker": marker})
        else:
            marker = {"color": color, "opacity": 0.8}
            if chart_type == "bubble" and size_col and size_col in sdf.columns:
                sz = pd.to_numeric(sdf[size_col], errors="coerce").fillna(1).clip(lower=1)
                marker["size"] = (sz / (sz.max() or 1) * 38 + 6).tolist()
            else:
                marker["size"] = 10
            traces.append({"type": "scatter", "mode": "markers", "name": sy,
                           "x": sdf[sx].tolist(), "y": sdf[sy].tolist(), "marker": marker})
        fig = {
            "data": traces,
            "layout": {"title": title or f"{sy} vs {sx}", "xaxis": {"title": sx}, "yaxis": {"title": sy},
                       "margin": {"l": 60, "r": 25, "t": 50, "b": 55}},
        }
        return {"chart_type": chart_type, "title": title or f"{sy} vs {sx}", "plotly": fig, "rows": [], "columns": [sx, sy]}

    if not y_col and agg != "count":
        agg = "count"

    # Time series formatting if x is datetime
    work = df.copy()
    is_dt = x_col and is_datetime64_any_dtype(work[x_col])
    if is_dt and chart_type in ("line", "area", "bar", "stacked_bar", "waterfall"):
        work["_period"] = work[x_col].dt.to_period("M").astype(str)
        x_key = "_period"
    else:
        x_key = x_col

    # Stacked bar / multi-series line/area
    if group_col and group_col != x_col and chart_type in ("bar", "stacked_bar", "line", "area"):
        gdf = _agg_series(work, [x_key, group_col], y_col, agg)
        val_col = "Count" if agg == "count" else y_col
        if is_dt:
            gdf = gdf.sort_values(x_key)
        traces = []
        for idx, (gname, sub) in enumerate(gdf.groupby(group_col)):
            t = {
                "name": str(gname),
                "x": sub[x_key].astype(str).tolist(),
                "y": [round(float(v), 2) for v in sub[val_col].tolist()],
            }
            if chart_type in ("line", "area"):
                t.update({"type": "scatter", "mode": "lines+markers", "line": {"color": PALETTE[idx % len(PALETTE)], "width": 2.5}})
                if chart_type == "area":
                    t["fill"] = "tonexty" if idx else "tozeroy"
            else:
                t.update({"type": "bar", "marker": {"color": PALETTE[idx % len(PALETTE)]}})
            traces.append(t)
        layout = {
            "title": title or f"{val_col} by {x_col} & {group_col}",
            "xaxis": {"title": x_col}, "yaxis": {"title": val_col},
            "barmode": "stack" if chart_type == "stacked_bar" else "group",
            "margin": {"l": 60, "r": 25, "t": 50, "b": 60},
        }
        return {"chart_type": chart_type, "title": layout["title"], "plotly": {"data": traces, "layout": layout},
                "rows": gdf.head(50).to_dict(orient="records"), "columns": list(gdf.columns)}

    # Single-series aggregation
    agg_df = _agg_series(work, [x_key], y_col, agg)
    val_col = "Count" if agg == "count" else y_col
    if is_dt:
        agg_df = agg_df.sort_values(x_key)
    else:
        agg_df = agg_df.sort_values(val_col, ascending=(sort_dir == "asc"))
    agg_df = agg_df.head(limit)
    x_vals = agg_df[x_key].astype(str).tolist()
    y_vals = [round(float(v), 2) for v in agg_df[val_col].tolist()]
    auto_title = title or f"{val_col} by {x_col}"

    if chart_type in ("pie", "donut"):
        fig = {
            "data": [{"type": "pie", "labels": x_vals, "values": y_vals,
                      "hole": 0.48 if chart_type == "donut" else 0.0,
                      "marker": {"colors": PALETTE}, "textinfo": "label+percent"}],
            "layout": {"title": auto_title, "margin": {"l": 20, "r": 20, "t": 50, "b": 20}},
        }
    elif chart_type == "treemap":
        fig = {
            "data": [{"type": "treemap", "labels": x_vals, "parents": [""] * len(x_vals), "values": y_vals,
                      "marker": {"colors": PALETTE[:len(x_vals)]}, "textinfo": "label+value+percent parent"}],
            "layout": {"title": auto_title, "margin": {"l": 15, "r": 15, "t": 50, "b": 15}},
        }
    elif chart_type == "funnel":
        fig = {
            "data": [{"type": "funnel", "y": x_vals, "x": y_vals, "marker": {"color": PALETTE[:len(x_vals)]}}],
            "layout": {"title": auto_title, "margin": {"l": 100, "r": 30, "t": 50, "b": 30}},
        }
    elif chart_type == "waterfall":
        fig = {
            "data": [{"type": "waterfall", "x": x_vals, "y": y_vals,
                      "increasing": {"marker": {"color": "#10b981"}},
                      "decreasing": {"marker": {"color": "#ef4444"}},
                      "totals": {"marker": {"color": color}}}],
            "layout": {"title": auto_title, "xaxis": {"title": x_col}, "yaxis": {"title": val_col},
                       "margin": {"l": 60, "r": 25, "t": 50, "b": 60}},
        }
    elif chart_type == "geo":
        fig = {
            "data": [{"type": "choropleth", "locations": x_vals, "locationmode": "country names",
                      "z": y_vals, "colorscale": "Purples", "colorbar": {"title": val_col}}],
            "layout": {"title": auto_title, "geo": {"projection": {"type": "natural earth"}},
                       "margin": {"l": 10, "r": 10, "t": 50, "b": 10}},
        }
    elif chart_type in ("line", "area"):
        trace = {
            "type": "scatter", "mode": "lines+markers", "name": val_col,
            "x": x_vals, "y": y_vals,
            "line": {"color": color, "width": 3, "shape": "spline"},
            "marker": {"size": 7, "color": PALETTE[1]},
        }
        if chart_type == "area":
            trace["fill"] = "tozeroy"
            trace["fillcolor"] = "rgba(99, 102, 241, 0.16)"
        fig = {
            "data": [trace],
            "layout": {"title": auto_title, "xaxis": {"title": x_col}, "yaxis": {"title": val_col},
                       "margin": {"l": 60, "r": 25, "t": 50, "b": 60}},
        }
    else:
        fig = {
            "data": [{"type": "bar", "x": x_vals, "y": y_vals,
                      "marker": {"color": color if len(x_vals) > 8 else PALETTE[:len(x_vals)]}}],
            "layout": {"title": auto_title, "xaxis": {"title": x_col}, "yaxis": {"title": val_col},
                       "margin": {"l": 60, "r": 25, "t": 50, "b": 60}},
        }

    rows_out = [{x_col: r[x_key], val_col: r[val_col]} for r in agg_df.to_dict(orient="records")]
    return {
        "chart_type": chart_type,
        "title": auto_title,
        "plotly": fig,
        "x": x_col,
        "y": val_col,
        "rows": rows_out,
        "columns": [x_col, val_col],
        "measures": measures,
    }

