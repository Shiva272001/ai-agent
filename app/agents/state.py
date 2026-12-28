from typing import TypedDict


class AgentState(TypedDict, total=False):
    """Shared state passed between LangGraph nodes."""
    run_id: int
    prompt: str
    raw_path: str
    storage_dir: str
    plan: dict
    plan_source: str          # "gemini" or "rule-based"
    cleaned_path: str
    cleaning_report: dict
    results: list
    charts: list
    narrative: dict
    report_path: str
    error: str
