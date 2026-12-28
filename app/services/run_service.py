import json
import logging
import threading

from ..extensions import db
from ..models import AnalysisRun, Notification, RunStep, utcnow

log = logging.getLogger(__name__)
AGENTS = ["coordinator", "cleaning", "analyst", "visualization", "report"]


class DbStepLogger:
    """Writes REAL agent execution status to the database (read by the UI)."""

    def __init__(self, run_id):
        self.run_id = run_id

    def _step(self, agent):
        return RunStep.query.filter_by(run_id=self.run_id, agent=agent).first()

    def start(self, agent):
        s = self._step(agent)
        s.status, s.started_at = "running", utcnow()
        db.session.commit()

    def finish(self, agent, status, message, duration):
        s = self._step(agent)
        s.status, s.message, s.duration = status, message, duration
        db.session.commit()


def create_run(user_id, dataset, prompt):
    run = AnalysisRun(user_id=user_id, dataset_id=dataset.id, prompt=prompt)
    db.session.add(run)
    db.session.flush()
    for a in AGENTS:
        db.session.add(RunStep(run_id=run.id, agent=a))
    db.session.commit()
    return run


def execute_run(run_id, storage_dir):
    """Run the LangGraph workflow synchronously (must be called inside an app context)."""
    from ..agents.graph import build_graph

    run = db.session.get(AnalysisRun, run_id)
    run.status = "running"
    db.session.commit()
    try:
        graph = build_graph(DbStepLogger(run_id))
        state = graph.invoke({"run_id": run_id, "prompt": run.prompt, "raw_path": run.dataset.stored_path,
                              "storage_dir": str(storage_dir)})
        for s in RunStep.query.filter_by(run_id=run_id, status="pending"):
            s.status, s.message = "skipped", "Not required by the plan" if not state.get("error") else "Not reached"
        run = db.session.get(AnalysisRun, run_id)
        if state.get("error"):
            run.status, run.error = "failed", state["error"]
            db.session.add(Notification(
                user_id=run.user_id,
                title="Analysis failed",
                message=f"Run #{run.id} ({run.dataset.original_name}): {state['error'][:120]}",
                kind="danger",
                link=f"/analyze?run={run.id}",
            ))
        else:
            charts = [{k: v for k, v in c.items() if k != "png"} for c in state.get("charts", [])]
            run.result_json = json.dumps({
                "plan": state["plan"], "plan_source": state["plan_source"], "cleaning": state["cleaning_report"],
                "results": state["results"], "charts": charts, "narrative": state.get("narrative", {}),
            }, default=str)
            run.cleaned_path = state.get("cleaned_path")
            run.report_path = state.get("report_path")
            run.status = "completed"
            db.session.add(Notification(
                user_id=run.user_id,
                title="Analysis completed" + (" (PDF ready)" if run.report_path else ""),
                message=f"Run #{run.id} on {run.dataset.original_name} finished with {len(charts)} chart(s).",
                kind="success",
                link=f"/analyze?run={run.id}",
            ))
    except Exception as e:
        log.exception("Run %s crashed", run_id)
        db.session.rollback()
        run = db.session.get(AnalysisRun, run_id)
        run.status, run.error = "failed", f"Unexpected error: {e}"
        db.session.add(Notification(
            user_id=run.user_id,
            title="Analysis failed",
            message=f"Run #{run.id} encountered an unexpected error.",
            kind="danger",
            link=f"/analyze?run={run.id}",
        ))
    run.finished_at = utcnow()
    db.session.commit()


def start_run(app, run_id):
    def worker():
        with app.app_context():
            execute_run(run_id, app.config["STORAGE"])
    threading.Thread(target=worker, daemon=True, name=f"run-{run_id}").start()
