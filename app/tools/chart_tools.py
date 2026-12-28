import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import plotly.graph_objects as go

PALETTE = ["#6366f1", "#06b6d4", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#ec4899", "#14b8a6", "#f97316", "#64748b", "#84cc16"]

DEFAULT_KIND = {
    "top_n": "bar",
    "bottom_n": "bar",
    "group_agg": "bar",
    "pct_share": "pie",
    "monthly_trend": "line",
    "correlation": "heatmap",
    "distribution": "histogram",
    "scale_metric": "bar",
    "threshold_filter": "bar",
}


def can_plot(result, kind):
    if kind == "heatmap":
        return "matrix" in result
    if kind == "histogram":
        return bool(result.get("values"))
    return bool(result.get("rows")) and result.get("x") and result.get("y")


def _xy(result):
    return [r[result["x"]] for r in result["rows"]], [r[result["y"]] for r in result["rows"]]


def build_plotly(result, kind, title):
    """Interactive Plotly figure as a plain dict (rendered by Plotly.js in the browser)."""
    if kind == "heatmap":
        m = result["matrix"]
        fig = go.Figure(go.Heatmap(z=m["z"], x=m["labels"], y=m["labels"], zmin=-1, zmax=1, colorscale="RdBu", reversescale=True))
    elif kind == "histogram":
        fig = go.Figure(go.Histogram(x=result["values"], marker={"color": PALETTE[0]}))
        fig.update_xaxes(title=result.get("x") or "Value")
        fig.update_yaxes(title="Count")
    else:
        x, y = _xy(result)
        if kind == "pie":
            fig = go.Figure(go.Pie(labels=x, values=y, hole=0.4, marker={"colors": PALETTE}))
        elif kind == "line":
            fig = go.Figure(go.Scatter(x=x, y=y, mode="lines+markers", line={"color": PALETTE[0], "width": 3}))
            fig.update_xaxes(title=result["x"])
            fig.update_yaxes(title=result["y"])
        else:
            fig = go.Figure(go.Bar(x=x, y=y, marker={"color": PALETTE[0]}))
            fig.update_xaxes(title=result["x"])
            fig.update_yaxes(title=result["y"])
    fig.update_layout(title=title, margin={"l": 50, "r": 20, "t": 50, "b": 50})
    return json.loads(fig.to_json())


def build_png(result, kind, title, path):
    """Static Matplotlib image used inside the PDF report."""
    fig, ax = plt.subplots(figsize=(7.5, 4))
    if kind == "heatmap":
        m = result["matrix"]
        z = np.array(m["z"], dtype=float)
        im = ax.imshow(z, cmap="RdBu_r", vmin=-1, vmax=1)
        ax.set_xticks(range(len(m["labels"])), m["labels"], rotation=45, ha="right")
        ax.set_yticks(range(len(m["labels"])), m["labels"])
        for i in range(z.shape[0]):
            for j in range(z.shape[1]):
                ax.text(j, i, f"{z[i, j]:.2f}", ha="center", va="center", fontsize=7)
        fig.colorbar(im, ax=ax)
    elif kind == "histogram":
        ax.hist(result["values"], bins=min(15, max(5, len(set(result["values"])))), color=PALETTE[0], edgecolor="white")
        ax.set_xlabel(result.get("x") or "Value")
        ax.set_ylabel("Count")
        ax.grid(axis="y", alpha=0.3)
    else:
        x, y = _xy(result)
        if kind == "pie":
            ax.pie(y, labels=x, autopct="%1.1f%%", colors=PALETTE[:len(y)], startangle=90, textprops={"fontsize": 8})
            ax.axis("equal")
        elif kind == "line":
            ax.plot(x, y, marker="o", color=PALETTE[0], linewidth=2)
            ax.set_xlabel(result["x"]); ax.set_ylabel(result["y"])
            step = max(1, len(x) // 12)
            ax.set_xticks(range(0, len(x), step), [x[i] for i in range(0, len(x), step)], rotation=45, ha="right")
            ax.grid(alpha=0.3)
        else:
            ax.bar(x, y, color=PALETTE[0])
            ax.set_xlabel(result["x"]); ax.set_ylabel(result["y"])
            plt.setp(ax.get_xticklabels(), rotation=30, ha="right")
            ax.grid(axis="y", alpha=0.3)
    ax.set_title(title, fontsize=11, fontweight="bold")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
