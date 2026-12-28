from app.extensions import db
from app.models import AnalysisRun, Dataset
from app.services.run_service import execute_run

STUDENT_COLS = ["Student ID", "Student Name", "Class", "Transport", "Distance KM", "Daily Expense"]
STUDENT_ROWS = [
    ["ST001", "Rahul", "6th", "School Bus", "5", "30"],
    ["ST002", "Aman", "7th", "Auto", "3", "40"],
    ["ST003", "Priya", "8th", "E-Rickshaw", "4", "25"],
    ["ST004", "Simran", "9th", "Bicycle", "2", "0"],
    ["ST005", "Arjun", "6th", "Public Bus", "6", "20"],
    ["ST006", "Kabir", "10th", "Cab", "15", "180"],
]


def _login(c, uname="manual_user", email="manual@example.com"):
    c.post("/register", data={
        "username": uname, "email": email, "password": "password123", "confirm": "password123"
    })


def test_manual_data_validation(app):
    c = app.test_client()
    _login(c)

    # Empty columns
    r1 = c.post("/api/datasets/manual", json={"name": "bad", "columns": [], "rows": [["1"]]})
    assert r1.status_code == 400

    # Duplicate column name
    r2 = c.post("/api/datasets/manual", json={"name": "bad", "columns": ["Col", "col"], "rows": [["1", "2"]]})
    assert r2.status_code == 400

    # All blank rows
    r3 = c.post("/api/datasets/manual", json={"name": "bad", "columns": ["A", "B"], "rows": [["", ""]]})
    assert r3.status_code == 400


def test_manual_save_and_pages(app):
    c = app.test_client()
    _login(c)
    assert c.get("/manual-analysis").status_code == 200
    assert c.get("/analyze?mode=manual").status_code == 200

    r = c.post("/api/datasets/manual", json={
        "name": "Student Travel Expenses",
        "columns": STUDENT_COLS,
        "rows": STUDENT_ROWS,
    })
    assert r.status_code == 201
    ds = r.get_json()["dataset"]
    assert ds["rows"] == 6 and ds["cols"] == 6 and ds["file_type"] == "manual"


def test_manual_nl_queries_and_exports(app):
    c = app.test_client()
    _login(c)

    r = c.post("/api/datasets/manual", json={
        "name": "Student Travel Expenses",
        "columns": STUDENT_COLS,
        "rows": STUDENT_ROWS,
    })
    ds_id = r.get_json()["dataset"]["id"]

    prompts = [
        "Analyze the maximum expense of students and lowest travel expense, compare transportation expenses, identify students spending more than ₹50 daily, calculate monthly expenses assuming 22 working days, find relationship between distance and travel expense, and identify unusual expense records with a PDF report."
    ]
    with app.app_context():
        ds = db.session.get(Dataset, ds_id)
        from app.services.run_service import create_run
        run = create_run(ds.user_id, ds, prompts[0])
        execute_run(run.id, app.config["STORAGE"])
        run = db.session.get(AnalysisRun, run.id)
        assert run.status == "completed", run.error
        rid = run.id
        res = run.result()

    ops = {x["op"]: x for x in res["results"] if not x.get("skipped")}
    assert "describe" in ops
    assert ops["describe"]["meta"]["max_label"] == "Kabir"
    assert ops["describe"]["meta"]["primary_max"] == 180.0
    assert ops["describe"]["meta"]["min_label"] == "Simran"
    assert ops["describe"]["meta"]["primary_min"] == 0.0
    assert "threshold_filter" in ops and ops["threshold_filter"]["rows"][0]["Student Name"] == "Kabir"
    assert "scale_metric" in ops
    assert "correlation" in ops
    assert "outliers" in ops
    assert "distribution" in ops

    # Exports: PDF, Excel, CSV, Charts ZIP
    pdf = c.get(f"/run/{rid}/download/report")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
    xlsx = c.get(f"/run/{rid}/download/excel")
    assert xlsx.status_code == 200 and xlsx.data[:2] == b"PK"
    csv_r = c.get(f"/run/{rid}/download/cleaned")
    assert csv_r.status_code == 200
    charts_zip = c.get(f"/run/{rid}/download/charts")
    assert charts_zip.status_code == 200 and charts_zip.data[:2] == b"PK"


def test_manual_analyze_endpoint_and_user_isolation(app):
    c1 = app.test_client()
    _login(c1, "alpha_u", "a@example.com")
    r = c1.post("/api/manual/analyze", json={
        "name": "My Manual Data",
        "columns": STUDENT_COLS,
        "rows": STUDENT_ROWS[:5],
        "prompt": "Which student has the highest daily travel expense?",
    })
    assert r.status_code == 202
    ds_id = r.get_json()["dataset"]["id"]

    c2 = app.test_client()
    _login(c2, "beta_u", "b@example.com")
    assert c2.get(f"/api/datasets/{ds_id}/preview").status_code == 404
