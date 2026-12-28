"""Whitelisted statistical operations. All numbers come from pandas/numpy, never from an LLM."""
import re

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_datetime64_any_dtype, is_numeric_dtype

from .cleaning_tools import is_text

METRIC_HINTS = ("revenue", "expense", "cost", "amount", "sales", "total", "profit", "income", "price", "value", "distance", "quantity")
GROUP_HINTS = ("student", "name", "product", "transport", "category", "item", "region", "customer", "class", "segment", "country", "department")


def fmt(x) -> str:
    return f"{x:,.2f}"


def _r(v):
    return None if v is None or pd.isna(v) else round(float(v), 2)


def _norm(s):
    return re.sub(r"[\s_\-]+", "", str(s).lower())


def find_col(df, name):
    """Map an LLM/user supplied name to a REAL column, or None."""
    if not name:
        return None
    key = _norm(name)
    for c in df.columns:
        if _norm(c) == key:
            return c
    return None


def match_cols_in_prompt(df, prompt: str) -> tuple[str | None, str | None]:
    """Match partial column tokens from a natural-language prompt to real numeric and text columns."""
    p = (prompt or "").lower()
    tokens = set(re.findall(r"[a-z0-9]+", p))
    best_num, best_num_score = None, 0
    best_cat, best_cat_score = None, 0
    for c in df.columns:
        if _is_id(str(c)):
            continue
        clow = str(c).lower()
        ctoks = [t for t in re.findall(r"[a-z0-9]+", clow) if len(t) >= 3]
        score = 3 if clow in p else sum(1 for t in ctoks if t in tokens or any(t in tok or tok in t for tok in tokens if len(tok) >= 4))
        if score == 0:
            continue
        if is_numeric_dtype(df[c]) and not is_bool_dtype(df[c]):
            if score > best_num_score:
                best_num, best_num_score = c, score
        elif is_text(df[c]):
            if score > best_cat_score:
                best_cat, best_cat_score = c, score
    return best_num, best_cat


def _is_id(c):
    return bool(re.search(r"(^|_|\s)id$", c, re.I) or re.search(r"[a-z]ID$", c))


def numeric_cols(df):
    return [c for c in df.columns if is_numeric_dtype(df[c]) and not is_bool_dtype(df[c]) and not is_datetime64_any_dtype(df[c])]


def pick_metric(df):
    nums = [c for c in numeric_cols(df) if not _is_id(c)]
    for h in METRIC_HINTS:
        for c in nums:
            if h in c.lower():
                return c
    return nums[0] if nums else None


def pick_group(df):
    cats = [c for c in df.columns if is_text(df[c]) and not _is_id(c) and 2 <= df[c].nunique() <= 100]
    for h in GROUP_HINTS:
        for c in cats:
            if h in c.lower():
                return c
    return cats[0] if cats else None


def pick_date(df):
    for c in df.columns:
        if is_datetime64_any_dtype(df[c]):
            return c
    return None


def _result(op, title, rows, columns, x=None, y=None, facts=None, kind="bar", meta=None, matrix=None, values=None):
    out = {"op": op, "title": title, "columns": columns, "rows": rows, "x": x, "y": y,
           "facts": facts or [], "kind_hint": kind, "meta": meta or {}}
    if matrix:
        out["matrix"] = matrix
    if values is not None:
        out["values"] = values
    return out


def _grouped(df, group, metric, agg, ascending=False):
    g = df.groupby(group, dropna=False)
    s = g.size() if agg == "count" else getattr(g[metric], agg)()
    return s.sort_values(ascending=ascending)


def describe(df):
    nums = [c for c in numeric_cols(df) if not _is_id(c)]
    rows = []
    for c in nums:
        s = df[c]
        rows.append({"column": c, "count": int(s.count()), "mean": _r(s.mean()), "median": _r(s.median()),
                     "std": _r(s.std()), "min": _r(s.min()), "max": _r(s.max()), "sum": _r(s.sum())})
    n_cat = sum(1 for c in df.columns if is_text(df[c]))
    facts = [f"The cleaned dataset has {len(df):,} rows and {df.shape[1]} columns "
             f"({len(nums)} numeric, {n_cat} text)."]
    for r in rows[:6]:
        facts.append(f"{r['column']}: total {fmt(r['sum'])}, mean {fmt(r['mean'])}, median {fmt(r['median'])}, "
                     f"min {fmt(r['min'])}, max {fmt(r['max'])}.")
    primary = pick_metric(df)
    grp = pick_group(df)
    meta = {"total_rows": int(len(df)), "primary_metric": primary}
    if primary and primary in df.columns and not df[primary].dropna().empty:
        imax = df[primary].idxmax()
        imin = df[primary].idxmin()
        meta["primary_total"] = _r(df[primary].sum())
        meta["primary_mean"] = _r(df[primary].mean())
        meta["primary_max"] = _r(df[primary].loc[imax])
        meta["primary_min"] = _r(df[primary].loc[imin])
        if grp and grp in df.columns:
            meta["max_label"] = str(df.loc[imax, grp])
            meta["min_label"] = str(df.loc[imin, grp])
            facts.append(f"Highest {primary}: {meta['max_label']} ({fmt(meta['primary_max'])}); lowest {primary}: {meta['min_label']} ({fmt(meta['primary_min'])}).")
    cols = ["column", "count", "mean", "median", "std", "min", "max", "sum"]
    return _result("describe", "Summary statistics", rows, cols, facts=facts, kind="none", meta=meta)


def top_n(df, group, metric, agg="sum", n=5, ascending=False):
    s = _grouped(df, group, metric, agg, ascending=ascending)
    top = s.head(n)
    ylab = "Count" if agg == "count" else (metric if agg == "sum" else f"{metric} ({agg})")
    rows = [{group: str(k), ylab: _r(v)} for k, v in top.items()]
    leader, lead_v = str(top.index[0]), float(top.iloc[0])
    prefix = "Lowest" if ascending else f"Top {len(top)}"
    facts = [f"{prefix} {group} by {agg} of {ylab}: " + ", ".join(f"{k} ({fmt(v)})" for k, v in top.items()) + "."]
    if not ascending and agg in ("sum", "count") and s.sum() != 0:
        facts.append(f"These {len(top)} account for {top.sum() / s.sum() * 100:.1f}% of the total ({fmt(s.sum())}).")
    facts.append(f"There are {len(s)} distinct {group} values in total.")
    op_name = "bottom_n" if ascending else "top_n"
    return _result(op_name, f"{prefix} {group} by {ylab}", rows, [group, ylab], x=group, y=ylab,
                   facts=facts, kind="bar", meta={"leader": leader, "leader_value": _r(lead_v), "group": group, "metric": ylab})


def group_agg(df, group, metric, agg="sum"):
    s = _grouped(df, group, metric, agg).head(50)
    ylab = "Count" if agg == "count" else f"{metric} ({agg})"
    rows = [{group: str(k), ylab: _r(v)} for k, v in s.items()]
    facts = [f"{str(s.index[0])} has the highest {agg} of {metric} ({fmt(s.iloc[0])}); "
             f"{str(s.index[-1])} has the lowest ({fmt(s.iloc[-1])})."]
    return _result("group_agg", f"{ylab} by {group}", rows, [group, ylab], x=group, y=ylab, facts=facts,
                   kind="bar", meta={"group": group, "metric": ylab, "leader": str(s.index[0])})


def pct_share(df, group, metric):
    s = df.groupby(group, dropna=False)[metric].sum().sort_values(ascending=False)
    total = float(s.sum())
    if total == 0:
        raise ValueError("total is zero, cannot compute shares")
    top = s.head(10)
    other = float(s.iloc[10:].sum())
    rows = [{group: str(k), metric: _r(v), "Share (%)": _r(v / total * 100)} for k, v in top.items()]
    if other:
        rows.append({group: "Other", metric: _r(other), "Share (%)": _r(other / total * 100)})
    facts = [f"{r[group]} contributes {r['Share (%)']:.1f}% of total {metric}." for r in rows[:3]]
    facts.append(f"Total {metric} across all {group} values is {fmt(total)}.")
    return _result("pct_share", f"Share of {metric} by {group}", rows, [group, metric, "Share (%)"],
                   x=group, y="Share (%)", facts=facts, kind="pie",
                   meta={"leader": rows[0][group], "leader_share": rows[0]["Share (%)"]})


def monthly_trend(df, date_col, metric, agg="sum"):
    d = df[[date_col, metric]].dropna().set_index(date_col).sort_index()
    if d.empty:
        raise ValueError("no valid dates to build a trend")
    m = getattr(d[metric].resample("MS"), "count" if agg == "count" else agg)()
    ylab = "Count" if agg == "count" else (metric if agg == "sum" else f"{metric} ({agg})")
    rows = [{"Month": ts.strftime("%Y-%m"), ylab: _r(v)} for ts, v in m.items()]
    best, worst = m.idxmax(), m.idxmin()
    facts = [f"Monthly {agg} of {metric} covers {len(m)} months ({rows[0]['Month']} to {rows[-1]['Month']}).",
             f"Average per month: {fmt(m.mean())}; best month {best.strftime('%Y-%m')} ({fmt(m.max())}); "
             f"weakest month {worst.strftime('%Y-%m')} ({fmt(m.min())})."]
    direction = "flat"
    if agg == "sum":
        facts.insert(1, f"Total over the period: {fmt(m.sum())}.")
    if len(m) >= 3:
        slope = float(np.polyfit(np.arange(len(m)), m.values.astype(float), 1)[0])
        mean = float(m.mean()) or 1.0
        direction = "upward" if slope > 0.01 * abs(mean) else ("downward" if slope < -0.01 * abs(mean) else "flat")
        facts.append(f"The linear trend is {direction} (slope {fmt(slope)} per month).")
    if len(m) >= 2 and m.iloc[0] != 0:
        facts.append(f"From the first to the last month the value changed by {(m.iloc[-1] / m.iloc[0] - 1) * 100:.1f}%.")
    return _result("monthly_trend", f"Monthly {ylab} trend", rows, ["Month", ylab], x="Month", y=ylab,
                   facts=facts, kind="line", meta={"direction": direction, "best": best.strftime("%Y-%m"), "worst": worst.strftime("%Y-%m")})


def correlation(df):
    cols = [c for c in numeric_cols(df) if not _is_id(c) and df[c].std() > 0][:12]
    if len(cols) < 2:
        raise ValueError("need at least two non-constant numeric columns")
    corr = df[cols].corr()
    pairs = []
    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            v = corr.iloc[i, j]
            if pd.notna(v):
                pairs.append((cols[i], cols[j], float(v)))
    pairs.sort(key=lambda t: abs(t[2]), reverse=True)
    rows = [{"Variable A": a, "Variable B": b, "Correlation": _r(v)} for a, b, v in pairs[:10]]
    facts = [f"{a} and {b} have a correlation of {v:.2f}." for a, b, v in pairs[:3]]
    matrix = {"labels": cols, "z": [[_r(v) for v in row] for row in corr.values.tolist()]}
    return _result("correlation", "Correlation between numeric columns", rows, ["Variable A", "Variable B", "Correlation"],
                   facts=facts, kind="heatmap", matrix=matrix)


def distribution(df, metric):
    s = pd.to_numeric(df[metric], errors="coerce").dropna()
    if s.empty:
        raise ValueError(f"no numeric values in {metric}")
    vals = [round(float(v), 2) for v in s.tolist()]
    rows = [{"Metric": metric, "Count": len(vals), "Mean": _r(s.mean()), "Median": _r(s.median()),
             "Std Dev": _r(s.std() if len(s) > 1 else 0), "Min": _r(s.min()), "Max": _r(s.max())}]
    facts = [f"Distribution of {metric} across {len(vals):,} records: mean {fmt(s.mean())}, median {fmt(s.median())}, min {fmt(s.min())}, max {fmt(s.max())}." ]
    return _result("distribution", f"Distribution of {metric}", rows, list(rows[0].keys()), x=metric, y="Count",
                   facts=facts, kind="histogram", values=vals)


def threshold_filter(df, metric, threshold: float, operator: str = "gt", group: str = None):
    s = pd.to_numeric(df[metric], errors="coerce")
    op_map = {
        "gt": (s > threshold, ">"),
        "gte": (s >= threshold, ">="),
        "lt": (s < threshold, "<"),
        "lte": (s <= threshold, "<="),
    }
    mask, sym = op_map.get(operator, (s > threshold, ">"))
    sub = df[mask.fillna(False)].copy()
    cols = [c for c in ([group] if group and group in sub.columns else []) + [c for c in sub.columns if c != group]][:6]
    rows = sub[cols].head(50).fillna("").to_dict(orient="records")
    for r in rows:
        for k, v in r.items():
            if isinstance(v, (float, np.floating)):
                r[k] = round(float(v), 2)
    facts = [f"{len(sub):,} out of {len(df):,} records have {metric} {sym} {fmt(threshold)} ({(len(sub) / len(df) * 100) if len(df) else 0:.1f}%)."]
    if not sub.empty and group and group in sub.columns:
        names = ", ".join(sub[group].astype(str).head(10).tolist())
        facts.append(f"Matching {group}: {names}.")
    return _result("threshold_filter", f"Records where {metric} {sym} {fmt(threshold)}", rows, cols,
                   x=group or cols[0], y=metric, facts=facts, kind="bar" if not sub.empty and group else "none")


def scale_metric(df, metric, multiplier: float, group: str = None):
    col_label = f"Projected ({multiplier:g}x {metric})"
    work = df.copy()
    work[col_label] = pd.to_numeric(work[metric], errors="coerce").fillna(0) * multiplier
    total_scaled = float(work[col_label].sum())
    avg_scaled = float(work[col_label].mean()) if len(work) else 0.0
    if group and group in work.columns:
        cols = [group, metric, col_label]
        out_df = work[cols].sort_values(col_label, ascending=False).head(50)
    else:
        cols = [metric, col_label]
        out_df = work[cols].head(50)
    rows = [{k: (_r(v) if isinstance(v, (float, int, np.floating, np.integer)) else str(v)) for k, v in r.items()}
            for r in out_df.to_dict(orient="records")]
    facts = [
        f"Applying {multiplier:g}x multiplier to {metric}: total projected is {fmt(total_scaled)}, average per record is {fmt(avg_scaled)}.",
    ]
    return _result("scale_metric", f"{metric} × {multiplier:g} Projection", rows, cols,
                   x=group or cols[0], y=col_label, facts=facts, kind="bar" if group else "none")


def outliers_check(df, metric, group: str = None):
    s = pd.to_numeric(df[metric], errors="coerce")
    q1, q3 = s.quantile([0.25, 0.75])
    iqr = q3 - q1
    low_b, high_b = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    flagged = df[(s < low_b) | (s > high_b)].copy() if iqr > 0 else df.iloc[0:0]
    cols = [c for c in ([group] if group and group in df.columns else []) + [c for c in df.columns if c != group]][:6]
    rows = flagged[cols].head(30).fillna("").to_dict(orient="records")
    for r in rows:
        for k, v in r.items():
            if isinstance(v, (float, np.floating)):
                r[k] = round(float(v), 2)
    facts = [
        f"IQR bounds for {metric}: [{fmt(low_b)}, {fmt(high_b)}]. Found {len(flagged):,} unusual/outlier record(s)."
    ]
    if not flagged.empty and group and group in flagged.columns:
        facts.append("Flagged records: " + ", ".join(f"{r[group]} ({fmt(r[metric])})" for r in rows[:5] if metric in r) + ".")
    return _result("outliers", f"Unusual records in {metric}", rows, cols, facts=facts, kind="none")


def run_operation(df, op):
    """Resolve columns safely and run one whitelisted operation. Never raises."""
    try:
        if op.op == "describe":
            return describe(df)
        if op.op == "correlation":
            return correlation(df)
        agg = op.agg
        metric = find_col(df, op.metric) or pick_metric(df)
        needs_metric = not (agg == "count" and op.op in ("top_n", "bottom_n", "group_agg", "monthly_trend")) or op.op == "pct_share"
        if needs_metric:
            if metric is None or metric not in numeric_cols(df):
                raise ValueError(f"'{op.metric or 'metric'}' is not a numeric column")
        if op.op == "distribution":
            return distribution(df, metric)
        if op.op == "monthly_trend":
            date = find_col(df, op.date_column) or pick_date(df)
            if date is None or not is_datetime64_any_dtype(df[date]):
                raise ValueError("no date column found for a monthly trend")
            if agg == "count":
                metric = metric or date
            return monthly_trend(df, date, metric, agg)
        group = find_col(df, op.group_by) or pick_group(df)
        if op.op == "threshold_filter":
            return threshold_filter(df, metric, op.threshold if op.threshold is not None else 0.0, op.operator, group)
        if op.op == "scale_metric":
            return scale_metric(df, metric, op.multiplier if op.multiplier is not None else 1.0, group)
        if op.op == "outliers":
            return outliers_check(df, metric, group)
        if group is None:
            raise ValueError("no categorical column found to group by")
        if op.op == "top_n":
            return top_n(df, group, metric, agg, op.n, ascending=False)
        if op.op == "bottom_n":
            return top_n(df, group, metric, agg, op.n, ascending=True)
        if op.op == "group_agg":
            return group_agg(df, group, metric, agg)
        if op.op == "pct_share":
            return pct_share(df, group, metric)
        raise ValueError(f"unknown operation {op.op}")
    except Exception as e:
        return {"op": op.op, "title": op.op.replace("_", " ").title(), "skipped": str(e), "columns": [],
                "rows": [], "facts": [], "kind_hint": "none", "meta": {}, "x": None, "y": None}
