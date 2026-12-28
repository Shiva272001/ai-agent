import pandas as pd

from ..tools.analysis_tools import run_operation
from .schemas import Plan


def analyst_node(state):
    rep = state["cleaning_report"]
    df = pd.read_csv(state["cleaned_path"], parse_dates=rep["datetime_columns"])
    plan = Plan.model_validate(state["plan"])
    results = [run_operation(df, op) for op in plan.operations]
    ok = sum(1 for r in results if not r.get("skipped"))
    return {"results": results, "_msg": f"{ok}/{len(results)} operations computed"}
