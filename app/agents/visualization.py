from pathlib import Path

from ..tools.chart_tools import DEFAULT_KIND, build_plotly, build_png, can_plot
from .schemas import Plan


def visualization_node(state):
    plan = Plan.model_validate(state["plan"])
    chosen = {c.source_op: c.kind for c in plan.charts}
    charts = []
    for i, r in enumerate(state["results"]):
        if r.get("skipped") or r["op"] not in DEFAULT_KIND:
            continue
        kind = chosen.get(i, DEFAULT_KIND[r["op"]])
        if not can_plot(r, kind):
            kind = DEFAULT_KIND[r["op"]]
            if not can_plot(r, kind):
                continue
        png = Path(state["storage_dir"]) / "charts" / f"run_{state['run_id']}_{i}.png"
        build_png(r, kind, r["title"], png)
        charts.append({"source_op": i, "kind": kind, "title": r["title"],
                       "plotly": build_plotly(r, kind, r["title"]), "png": str(png)})
    return {"charts": charts, "_msg": f"{len(charts)} charts generated"}
