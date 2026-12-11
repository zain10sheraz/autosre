"""The incident graph:
triage -> (investigate)* -> [conclude] -> fix -> review -> postmortem -> open_pr -> remember.

START -> triage -> investigate --diagnosed--> (fixable?) --yes--> fix -> review --approve-+
                      |  ^                         |no                  ^   |             |
                      |  +-- more evidence         |                    +---+ revise      |
                      |      (bounded loop)        v                  (attempts left)    v
                      +-- budget spent --> conclude ---------------> postmortem <---------+
                                                                          |
                          approved + tested fix: open_pr -> remember -> END   otherwise: END

Every run ends in a postmortem (also inconclusive ones). It is written before the PR so the PR
can carry it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from langgraph.graph import END, START, StateGraph

from agents.nodes.fix_nodes import fix, fixable, open_pr, remember, review, route_after_review
from agents.nodes.nodes import AgentDeps, conclude, investigate_step, triage
from agents.postmortem import postmortem
from agents.state import Alert, IncidentState

log = logging.getLogger("autosre.agents")


def route_after_investigate(state: IncidentState, deps: AgentDeps) -> str:
    if state.diagnosis is not None:
        return route_after_diagnosis(state, deps)
    if state.steps >= deps.cfg.graph.max_investigation_steps:
        return "conclude"
    return "investigate"


def route_after_diagnosis(state: IncidentState, deps: AgentDeps) -> str:
    return "fix" if fixable(state, deps) else "done"


def route_after_postmortem(state: IncidentState) -> str:
    """The postmortem is written before the PR so the PR can carry it; only an approved,
    tested fix goes on to open one."""
    approved = state.review is not None and state.review.verdict == "approve"
    return "open_pr" if approved and state.fix is not None else "done"


def build_graph(deps: AgentDeps) -> Any:
    graph = StateGraph(IncidentState)
    graph.add_node("triage", lambda s: triage(s, deps))
    graph.add_node("investigate", lambda s: investigate_step(s, deps))
    graph.add_node("conclude", lambda s: conclude(s, deps))
    graph.add_node("fix", lambda s: fix(s, deps))
    graph.add_node("review", lambda s: review(s, deps))
    graph.add_node("postmortem", lambda s: postmortem(s, deps))
    graph.add_node("open_pr", lambda s: open_pr(s, deps))
    graph.add_node("remember", lambda s: remember(s, deps))
    graph.add_edge(START, "triage")
    graph.add_edge("triage", "investigate")
    graph.add_conditional_edges(
        "investigate",
        lambda s: route_after_investigate(s, deps),
        {"investigate": "investigate", "conclude": "conclude", "fix": "fix", "done": "postmortem"},
    )
    graph.add_conditional_edges(
        "conclude",
        lambda s: route_after_diagnosis(s, deps),
        {"fix": "fix", "done": "postmortem"},
    )
    graph.add_edge("fix", "review")
    graph.add_conditional_edges(
        "review",
        lambda s: route_after_review(s, deps),
        {"fix": "fix", "open_pr": "postmortem", "done": "postmortem"},
    )
    graph.add_conditional_edges(
        "postmortem",
        route_after_postmortem,
        {"open_pr": "open_pr", "done": END},
    )
    graph.add_edge("open_pr", "remember")
    graph.add_edge("remember", END)
    return graph.compile()


def run_incident(
    alert: Alert, deps: AgentDeps, on_state: Callable[[IncidentState], None] | None = None
) -> IncidentState:
    """Run the graph; `on_state` sees the state after every node (the console's live trace)."""
    steps = deps.cfg.graph.max_investigation_steps + 2 * deps.cfg.graph.max_fix_attempts
    last: IncidentState | None = None
    stream = build_graph(deps).stream(
        IncidentState(alert=alert),
        config={"recursion_limit": 20 + 2 * steps},
        stream_mode="values",
    )
    for snapshot in stream:
        last = (
            snapshot
            if isinstance(snapshot, IncidentState)
            else IncidentState.model_validate(snapshot)
        )
        if on_state is not None:
            try:
                on_state(last)
            except Exception:  # progress reporting must never break an investigation
                log.warning("on_state callback failed", exc_info=True)
    if last is None:
        raise RuntimeError("the incident graph produced no state")
    return last
