import io

from app.extensions import db
from app.models import AnalysisRun, Dataset
from app.services.run_service import create_run, execute_run
from conftest import SAMPLE_CSV

XLSX = SAMPLE_CSV.with_name("sales_data.xlsx")


def login(client):
    client.post("/register", data={"username": "tester", "email": "t@example.com", "password": "password123", "confirm": "password123"})


def test_auth_required(client):
    assert client.get("/dashboard").status_code == 302
    assert client.post("/upload", headers={"Accept": "application/json"}).status_code == 401


def test_register_validation(client):
    r = client.post("/register", data={"username": "a", "email": "bad", "password": "x", "confirm": "y"})
    assert r.status_code == 400


def test_upload_validation(app):
    c = app.test_client(); login(c)
    h = {"Accept": "application/json"}
    r = c.post("/upload", data={"file": (io.BytesIO(b"hello"), "evil.exe")}, headers=h)
    assert r.status_code == 400 and "Unsupported" in r.get_json()["error"]
    r = c.post("/upload", data={"file": (io.BytesIO(b"not a zip"), "fake.xlsx")}, headers=h)
    assert r.status_code == 400
    r = c.post("/upload", data={"file": (io.BytesIO(b""), "empty.csv")}, headers=h)
    assert r.status_code == 400
    r = c.post("/upload", data={"file": (io.BytesIO(b"a,b\n"), "headeronly.csv")}, headers=h)
    assert r.status_code == 400


def test_upload_csv_and_xlsx_and_full_run(app):
    c = app.test_client(); login(c)
    h = {"Accept": "application/json"}
    for path in (SAMPLE_CSV, XLSX):
        r = c.post("/upload", data={"file": (open(path, "rb"), path.name)}, headers=h)
        assert r.status_code == 200, r.get_json()
        assert r.get_json()["dataset"]["rows"] == 432
    with app.app_context():
        ds = Dataset.query.first()
        run = create_run(ds.user_id, ds, "top 5 products, monthly revenue trend and a pdf report")
        execute_run(run.id, app.config["STORAGE"])
        run = db.session.get(AnalysisRun, run.id)
        assert run.status == "completed", run.error
        rid = run.id
        assert [s.status for s in run.steps] == ["done"] * 5
    assert c.get(f"/run/{rid}/status", headers=h).get_json()["status"] == "completed"
    assert c.get(f"/run/{rid}/result", headers=h).get_json()["results"]
    assert c.get(f"/run/{rid}/download/cleaned").data.startswith(b"OrderID")
    assert c.get(f"/run/{rid}/download/report").data[:4] == b"%PDF"


def test_users_cannot_see_each_others_runs(app):
    c1 = app.test_client(); login(c1)
    c1.post("/upload", data={"file": (open(SAMPLE_CSV, "rb"), "s.csv")}, headers={"Accept": "application/json"})
    with app.app_context():
        ds = Dataset.query.first()
        rid = create_run(ds.user_id, ds, "describe").id
    c2 = app.test_client()
    c2.post("/register", data={"username": "other", "email": "o@example.com", "password": "password123", "confirm": "password123"})
    assert c2.get(f"/run/{rid}/status").status_code == 404
