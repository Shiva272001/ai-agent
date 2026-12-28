import numpy as np
import pandas as pd

from app.agents.schemas import Operation
from app.tools.analysis_tools import find_col, run_operation


def frame():
    return pd.DataFrame({
        "Date": pd.to_datetime(["2024-01-10", "2024-01-20", "2024-02-05", "2024-03-01", "2024-03-15"]),
        "Product": ["A", "B", "A", "C", "A"],
        "Revenue": [100.0, 50.0, 200.0, 30.0, 70.0],
    })


def test_top_n_matches_pandas():
    r = run_operation(frame(), Operation(op="top_n", group_by="Product", metric="Revenue", n=2))
    assert r["rows"][0] == {"Product": "A", "Revenue": 370.0}
    assert len(r["rows"]) == 2


def test_monthly_trend_totals():
    r = run_operation(frame(), Operation(op="monthly_trend", metric="Revenue"))
    assert [x["Revenue"] for x in r["rows"]] == [150.0, 200.0, 100.0]


def test_pct_share_sums_to_100():
    r = run_operation(frame(), Operation(op="pct_share", group_by="Product", metric="Revenue"))
    assert abs(sum(x["Share (%)"] for x in r["rows"]) - 100) < 0.05


def test_hallucinated_column_is_never_trusted():
    assert find_col(frame(), "Profit") is None
    r = run_operation(frame(), Operation(op="top_n", group_by="Nope", metric="Nope"))
    assert not r.get("skipped") and r["rows"][0]["Product"] == "A"   # safe defaults


def test_missing_date_is_skipped_not_crash():
    df = frame().drop(columns="Date")
    r = run_operation(df, Operation(op="monthly_trend"))
    assert r.get("skipped")
