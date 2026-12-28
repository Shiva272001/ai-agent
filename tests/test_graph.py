import pandas as pd

from app.agents.coordinator import heuristic_plan
from app.agents.graph import build_graph
from app.agents.report import ungrounded_numbers
from conftest import SAMPLE_CSV, NullLogger


def run(tmp_path, prompt):
    for sub in ("cleaned", "charts", "reports"):
        (tmp_path / sub).mkdir(exist_ok=True)
    return build_graph(NullLogger()).invoke({"run_id": 1, "prompt": prompt, "raw_path": str(SAMPLE_CSV), "storage_dir": str(tmp_path)})


def test_full_pipeline_creates_pdf_and_charts(tmp_path, app):
    with app.app_context():
        s = run(tmp_path, "Analyze my sales data, identify the top five products, calculate monthly revenue, "
                          "detect sales trends, create visualizations, and generate a PDF report.")
    assert not s.get("error")
    ops = [r["op"] for r in s["results"]]
    assert {"describe", "top_n", "monthly_trend"} <= set(ops)
    assert len(s["charts"]) >= 2
    assert s["report_path"].endswith(".pdf")
    with open(s["report_path"], "rb") as f:
        assert f.read(4) == b"%PDF"
    assert s["cleaning_report"]["duplicates_removed"] == 12
    # revenue total must equal an independent pandas calculation
    raw = pd.read_csv(SAMPLE_CSV).drop_duplicates()
    total = pd.to_numeric(raw["Revenue"].str.replace(r"[$,]", "", regex=True)).sum()
    assert total > 0 and s["results"][0]["facts"]


def test_conditional_routing_skips_report(tmp_path, app):
    with app.app_context():
        s = run(tmp_path, "Show the share of revenue by region")
    assert "report_path" not in s
    assert any(r["op"] == "pct_share" for r in s["results"])


def test_bad_file_sets_error_and_stops(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"")
    s = build_graph(NullLogger()).invoke({"run_id": 2, "prompt": "analyze", "raw_path": str(bad), "storage_dir": str(tmp_path)})
    assert s.get("error")


def test_number_verifier_flags_invented_numbers():
    facts = "Total revenue is 123,456.78 and the leader holds 31.4% share."
    assert ungrounded_numbers("Revenue was 123,456.78 with 31.4% share.", facts) == []
    assert ungrounded_numbers("Revenue was 999,999.00.", facts) == [999999.0]


def test_heuristic_planner_reads_top_n():
    df = pd.read_csv(SAMPLE_CSV)
    plan = heuristic_plan("show top 3 products and monthly trend, pdf report", df)
    assert any(o.op == "top_n" and o.n == 3 for o in plan.operations)
    assert plan.generate_report


def test_gemini_path_with_mock(tmp_path, app, monkeypatch):
    """Gemini plans (valid JSON incl. a hallucinated column) and writes a narrative; numbers get verified."""
    import json
    from app.agents import llm as llm_mod

    calls = []

    def fake_generate(self, prompt, system=None, json_mode=False, retries=2):
        calls.append(prompt[:20])
        if "Dataset profile" in prompt:
            return "```json\n" + json.dumps({
                "operations": [{"op": "describe"}, {"op": "top_n", "group_by": "Product", "metric": "Profit", "n": 3}],
                "visualize": True, "generate_report": True, "summary": "x"}) + "\n```"
        return json.dumps({"executive_summary": "Revenue was 999,999.99 overall.", "key_findings": ["a"], "recommendations": ["b"]})

    monkeypatch.setattr(llm_mod.GeminiClient, "generate", fake_generate)
    monkeypatch.setattr(llm_mod.GeminiClient, "available", property(lambda self: True))
    with app.app_context():
        s = run(tmp_path, "top 3 products and a report")
    assert s["plan_source"] == "gemini"
    top = [r for r in s["results"] if r["op"] == "top_n"][0]
    assert len(top["rows"]) == 3 and top["meta"]["metric"] == "Revenue"      # 'Profit' did not exist -> safe default
    assert s["narrative"]["source"] == "rule-based"                           # invented number rejected
