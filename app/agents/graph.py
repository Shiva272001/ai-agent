"""LangGraph orchestration: a real StateGraph with conditional routing and per-node tracking."""
import logging
import time

from langgraph.graph import END, START, StateGraph

from .analyst import analyst_node
from .cleaning import cleaning_node
from .coordinator import coordinator_node
from .report import report_node
from .state import AgentState
from .visualization import visualization_node

log = logging.getLogger(__name__)


def tracked(name, fn, logger):
    """Wrap a node so that its real start/end/duration/failure are recorded."""
    def wrapper(state):
        logger.start(name)
        t0 = time.time()
        try:
            out = dict(fn(state) or {})
            msg = out.pop("_msg", "")
            logger.finish(name, "done", msg, time.time() - t0)
            return out
        except Exception as e:
            log.exception("Agent %s failed", name)
            logger.finish(name, "failed", str(e)[:300], time.time() - t0)
            return {"error": f"{name}: {e}"}
    return wrapper


def _after_coordinator(s):
    return "end" if s.get("error") else "cleaning"


def _after_cleaning(s):
    return "end" if s.get("error") else "analyst"


def _after_analyst(s):
    if s.get("error"):
        return "end"
    if s["plan"]["visualize"]:
        return "visualization"
    return "report" if s["plan"]["generate_report"] else "end"


def _after_visualization(s):
    return "report" if (not s.get("error") and s["plan"]["generate_report"]) else "end"


def build_graph(logger):
    g = StateGraph(AgentState)
    for name, fn in [("coordinator", coordinator_node), ("cleaning", cleaning_node), ("analyst", analyst_node),
                     ("visualization", visualization_node), ("report", report_node)]:
        g.add_node(name, tracked(name, fn, logger))
    g.add_edge(START, "coordinator")
    g.add_conditional_edges("coordinator", _after_coordinator, {"cleaning": "cleaning", "end": END})
    g.add_conditional_edges("cleaning", _after_cleaning, {"analyst": "analyst", "end": END})
    g.add_conditional_edges("analyst", _after_analyst, {"visualization": "visualization", "report": "report", "end": END})
    g.add_conditional_edges("visualization", _after_visualization, {"report": "report", "end": END})
    g.add_edge("report", END)
    return g.compile()
