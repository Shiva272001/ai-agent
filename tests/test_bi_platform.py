import io
import json

import pandas as pd
from reportlab.pdfgen import canvas

from app.services.expression_engine import ExpressionError, evaluate_expression
from conftest import SAMPLE_CSV


def _register_and_upload(client):
    client.post("/register", data={
        "username": "bi_tester", "email": "bi@example.com",
        "password": "password123", "confirm": "password123",
    })
    with open(SAMPLE_CSV, "rb") as f:
        r = client.post("/upload", data={"file": (f, "sales_data.csv")}, headers={"Accept": "application/json"})
    assert r.status_code == 200
    return r.get_json()["dataset"]["id"]


def test_expression_engine_safe_and_blocks_code_exec():
    df = pd.DataFrame({"Revenue": [100.0, 200.0], "Quantity": [2, 4], "Region": ["North", "South"]})
    col = evaluate_expression(df, "DIVIDE([Revenue], [Quantity], 0)", kind="column")
    assert list(col) == [50.0, 50.0]
    meas = evaluate_expression(df, "CALCULATE(SUM([Revenue]), [Region] == 'North')", kind="measure")
    assert meas == 100.0
    try:
        evaluate_expression(df, "__import__('os').system('echo hi')", kind="column")
        assert False, "Unsafe expression should fail"
    except ExpressionError:
        pass


def test_pdf_and_json_upload_and_preview_delete(app):
    c = app.test_client()
    r_reg = c.post("/register", data={"username": "user_one", "email": "u1@example.com", "password": "password123", "confirm": "password123"})
    assert r_reg.status_code in (200, 302)

    # Create real PDF in memory
    pdf_buf = io.BytesIO()
    p = canvas.Canvas(pdf_buf)
    p.drawString(50, 750, "Quarterly Sales Summary 2025")
    p.drawString(50, 730, "North Region Revenue 45000")
    p.save()
    pdf_buf.seek(0)
    r_pdf = c.post("/upload", data={"file": (pdf_buf, "summary.pdf")}, headers={"Accept": "application/json"})
    assert r_pdf.status_code == 200
    ds_id = r_pdf.get_json()["dataset"]["id"]

    # JSON upload
    j_bytes = io.BytesIO(json.dumps([{"Product": "A", "Revenue": 100}, {"Product": "B", "Revenue": 250}]).encode())
    r_json = c.post("/upload", data={"file": (j_bytes, "items.json")}, headers={"Accept": "application/json"})
    assert r_json.status_code == 200
    j_id = r_json.get_json()["dataset"]["id"]

    prev = c.get(f"/api/datasets/{j_id}/preview?search=B&sort_col=Revenue&sort_dir=desc").get_json()
    assert prev["total"] == 1 and prev["rows"][0]["Product"] == "B"

    assert c.delete(f"/api/datasets/{ds_id}").status_code == 200


def test_dashboard_charts_agents_and_notifications(app):
    c = app.test_client()
    ds_id = _register_and_upload(c)

    for page in ("/dashboard", "/datasets", "/agents", "/history", "/bi/studio", "/bi/dashboards", "/bi/modeling", "/bi/sql", "/bi/reports", "/bi/insights"):
        assert c.get(page).status_code == 200, f"Page {page} failed"

    charts = c.get(f"/api/dashboard/charts?dataset_id={ds_id}").get_json()
    assert charts["has_data"] is True
    assert "monthly_revenue" in charts["charts"]
    assert "regional_pie" in charts["charts"]
    assert "top_products" in charts["charts"]

    agents = c.get("/api/agents").get_json()
    assert len(agents["agents"]) == 5

    notifs = c.get("/api/notifications").get_json()
    assert notifs["unread"] >= 1


def test_visualization_studio_all_chart_types(app):
    c = app.test_client()
    ds_id = _register_and_upload(c)
    for ctype in ("bar", "stacked_bar", "line", "area", "pie", "donut", "scatter", "bubble",
                  "heatmap", "treemap", "histogram", "funnel", "waterfall", "kpi", "table", "pivot"):
        r = c.post("/api/bi/chart/render", json={
            "dataset_id": ds_id, "chart_type": ctype,
            "x": "Product", "y": "Revenue", "group_by": "Region", "size": "Quantity",
        })
        assert r.status_code == 200, f"Chart {ctype} failed: {r.get_json()}"


def test_dashboard_builder_share_duplicate_and_pdf(app):
    c = app.test_client()
    ds_id = _register_and_upload(c)

    d_res = c.post("/api/bi/dashboards", json={"title": "Exec BI"}).get_json()["dashboard"]
    did = d_res["id"]
    w_res = c.post(f"/api/bi/dashboards/{did}/widgets", json={
        "dataset_id": ds_id, "title": "Revenue by Product", "widget_type": "bar",
        "config": {"chart_type": "bar", "x": "Product", "y": "Revenue"},
    })
    assert w_res.status_code == 201

    rend = c.post(f"/api/bi/dashboards/{did}/render", json={}).get_json()
    assert len(rend["items"]) == 1

    dup = c.post(f"/api/bi/dashboards/{did}/duplicate").get_json()["dashboard"]
    assert dup["id"] != did and len(dup["widgets"]) == 1

    sh = c.post(f"/api/bi/dashboards/{did}/share", json={"permission": "view"}).get_json()
    assert c.get(f"/bi/shared/{sh['share_token']}").status_code == 200

    pdf = c.get(f"/api/bi/dashboards/{did}/export/pdf")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"


def test_sql_workspace_security_and_export(app):
    c = app.test_client()
    _register_and_upload(c)

    schema = c.get("/api/bi/sql/schema").get_json()
    assert schema["tables"]
    tname = schema["tables"][0]["table"]

    ok = c.post("/api/bi/sql/execute", json={"sql": f"SELECT Product, COUNT(*) AS cnt FROM {tname} GROUP BY Product LIMIT 5"})
    assert ok.status_code == 200 and ok.get_json()["row_count"] > 0

    bad = c.post("/api/bi/sql/execute", json={"sql": f"DROP TABLE {tname}"})
    assert bad.status_code == 400

    csv_exp = c.post("/api/bi/sql/export", json={"sql": f"SELECT * FROM {tname} LIMIT 5", "format": "csv"})
    assert csv_exp.status_code == 200
    xlsx_exp = c.post("/api/bi/sql/export", json={"sql": f"SELECT * FROM {tname} LIMIT 5", "format": "xlsx"})
    assert xlsx_exp.status_code == 200 and xlsx_exp.data[:2] == b"PK"


def test_modeling_reports_and_ai_insights(app):
    c = app.test_client()
    ds_id = _register_and_upload(c)

    rel = c.post("/api/bi/modeling/relationships", json={
        "left_dataset_id": ds_id, "left_column": "Product",
        "right_dataset_id": ds_id, "right_column": "Product", "cardinality": "one_to_many",
    })
    assert rel.status_code == 201

    fld = c.post("/api/bi/modeling/fields", json={
        "dataset_id": ds_id, "name": "Unit_Check", "field_kind": "column", "expression": "[Quantity] * [UnitPrice]",
    })
    assert fld.status_code == 201

    ai = c.post("/api/bi/insights/ask", json={"dataset_id": ds_id, "prompt": "Create a sales dashboard", "save_dashboard": True})
    assert ai.status_code == 200
    assert ai.get_json()["payload"]["saved_dashboard"]["id"] > 0

    rep_pdf = c.post("/api/bi/reports/export/pdf", json={
        "title": "Board Report", "company_name": "Acme BI",
        "blocks": [{"type": "heading", "text": "Summary"}, {"type": "chart", "dataset_id": ds_id, "chart_type": "bar", "x": "Product", "y": "Revenue"}],
    })
    assert rep_pdf.status_code == 200 and rep_pdf.data[:4] == b"%PDF"

