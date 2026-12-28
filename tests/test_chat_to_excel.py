import io
import json

import openpyxl

from app.extensions import db
from app.models import AnalysisRun
from app.services.run_service import execute_run


def _login(c, uname="ce_user", email="ce@example.com"):
    c.post("/register", data={
        "username": uname, "email": email, "password": "password123", "confirm": "password123"
    })


def test_chat_to_excel_conversational_workflow_and_excel_sheets(app):
    c = app.test_client()
    _login(c)

    assert c.get("/chat-to-excel").status_code == 200
    assert c.get("/analyze?mode=chat_excel").status_code == 200

    # 1. Initial paragraph extraction
    r1 = c.post("/api/chat-excel/message", json={
        "message": (
            "Today I want to record student travel expenses from school to home. "
            "Rahul is in class 6 and spends 30 rupees on the school bus. "
            "Aman is in class 7 and spends 40 rupees on an auto. "
            "Priya is in class 8 and spends 25 rupees on an e-rickshaw. "
            "Simran is in class 9 and walks home without spending money."
        )
    })
    assert r1.status_code == 200
    s1 = r1.get_json()["session"]
    assert s1["row_count"] == 4
    assert s1["records"][0][0] == "Rahul" and s1["records"][0][3] == 30
    assert s1["records"][3][0] == "Simran" and s1["records"][3][3] == 0

    # 2. Follow-up add record
    r2 = c.post("/api/chat-excel/message", json={
        "message": "Add another student named Karan, class 8, who spends ₹50 on an auto."
    })
    assert r2.status_code == 200
    assert r2.get_json()["session"]["row_count"] == 5

    # 3. Follow-up update record
    r3 = c.post("/api/chat-excel/message", json={
        "message": "Change Rahul's expense from ₹30 to ₹35."
    })
    assert r3.status_code == 200
    recs3 = r3.get_json()["session"]["records"]
    rahul_row = next(r for r in recs3 if r[0] == "Rahul")
    assert rahul_row[3] == 35

    # 4. Add column without inventing values
    r4 = c.post("/api/chat-excel/message", json={"message": "Add a distance column."})
    assert r4.status_code == 200
    s4 = r4.get_json()["session"]
    assert "Distance" in s4["columns"]
    assert s4["records"][0][-1] is None
    assert r4.get_json()["validation"]["missing_cells"] >= 5

    # 5. Edit extracted preview directly
    s4["records"][0][-1] = 5
    r_edit = c.put("/api/chat-excel/preview", json={
        "dataset_name": "Student Travel Expenses",
        "columns": s4["columns"],
        "records": s4["records"],
    })
    assert r_edit.status_code == 200

    # 6. Confirm & Generate Excel
    r_gen = c.post("/api/chat-excel/generate-excel")
    assert r_gen.status_code == 200
    assert r_gen.get_json()["dataset"]["file_type"] == "xlsx"

    xl_resp = c.get("/api/chat-excel/download/excel")
    assert xl_resp.status_code == 200 and xl_resp.data[:2] == b"PK"
    wb = openpyxl.load_workbook(io.BytesIO(xl_resp.data))
    assert "Raw Data" in wb.sheetnames and "Statistical Summary" in wb.sheetnames
    ws = wb["Raw Data"]
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref is not None
    assert ws.cell(1, 1).value == "Student_Name"

    # 7. Run LangGraph analysis and verify Analysis Results sheet + PDF
    r_an = c.post("/api/chat-excel/analyze", json={"prompt": "Which student has the highest expense and generate a PDF report?"})
    assert r_an.status_code == 202
    rid = r_an.get_json()["run_id"]
    with app.app_context():
        execute_run(rid, app.config["STORAGE"])
        run_obj = db.session.get(AnalysisRun, rid)
        assert run_obj.status == "completed", run_obj.error
        top_op = next(x for x in run_obj.result()["results"] if x["op"] == "top_n")
        assert top_op["meta"]["leader"] == "Karan"

    xl_after = c.get("/api/chat-excel/download/excel")
    wb2 = openpyxl.load_workbook(io.BytesIO(xl_after.data))
    assert "Analysis Results" in wb2.sheetnames

    pdf_resp = c.get(f"/run/{rid}/download/report?generate=1")
    assert pdf_resp.status_code == 200 and pdf_resp.data[:4] == b"%PDF"


def test_chat_to_excel_gemini_mock_and_isolation(app, monkeypatch):
    from app.agents import llm as llm_mod

    def fake_gen(self, prompt, system=None, json_mode=False, retries=2):
        return json.dumps({
            "dataset_name": "Hinglish Expenses",
            "columns": ["Student_Name", "Class", "Transport_Mode", "Daily_Expense"],
            "records": [["Rohan", "6th", "Bus", 30], ["Meera", "8th", "Auto", 45]],
            "missing_info": [],
            "action": "extract",
            "analysis_prompt": None,
            "assistant_reply": "Extracted 2 student records.",
        })

    monkeypatch.setattr(llm_mod.GeminiClient, "generate", fake_gen)
    monkeypatch.setattr(llm_mod.GeminiClient, "available", property(lambda self: True))

    c1 = app.test_client()
    _login(c1, "hinglish_u", "h@example.com")
    r = c1.post("/api/chat-excel/message", json={"message": "Rohan class 6 me bus pe 30 rs aur Meera class 8 auto 45 rs"})
    assert r.status_code == 200
    assert r.get_json()["session"]["row_count"] == 2

    # Second user sees empty isolated session
    c2 = app.test_client()
    _login(c2, "other_ce_u", "o2@example.com")
    s2 = c2.get("/api/chat-excel/session").get_json()["session"]
    assert s2["row_count"] == 0
