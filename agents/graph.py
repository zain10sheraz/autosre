"""The incident graph: triage -> (investigate)* -> conclude. Fixer and Reviewer join on Day 9.

START -> triage -> investigate --diagnosed--> END
                      |  ^
                      |  +-- more evidence needed (loop, bounded by max_investigation_steps)
                      +-- budget spent / unparseable --> conclude -> END
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from agents.nodes.nodes import AgentDeps, conclude, investigate_step, triage
from agents.state import Alert, IncidentState


def route_after_investigate(state: IncidentState, deps: AgentDeps) -> str:
    if state.diagnosis is not None:
        return "done"
    if state.steps >= deps.cfg.graph.max_investigation_steps:
        return "conclude"
    return "investigate"


def build_graph(deps: AgentDeps) -> Any:
    graph = StateGraph(IncidentState)
    graph.add_node("triage", lambda s: triage(s, deps))
    graph.add_node("investigate", lambda s: investigate_step(s, deps))
    graph.add_node("conclude", lambda s: conclude(s, deps))
    graph.add_edge(START, "triage")
    graph.add_edge("triage", "investigate")
    graph.add_conditional_edges(
        "investigate",
        lambda s: route_after_investigate(s, deps),
        {"investigate": "investigate", "conclude": "conclude", "done": END},
    )
    graph.add_edge("conclude", END)
    return graph.compile()


def run_incident(alert: Alert, deps: AgentDeps) -> IncidentState:
    out = build_graph(deps).invoke(
        IncidentState(alert=alert),
        config={"recursion_limit": 10 + 2 * deps.cfg.graph.max_investigation_steps},
    )
    return out if isinstance(out, IncidentState) else IncidentState.model_validate(out)
