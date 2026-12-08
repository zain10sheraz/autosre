"""Service dependency graph, mined from trace-correlated logs.

Every outbound call a service makes is logged by its HTTP client with the callee's host in the
message ("HTTP Request: POST http://payments:8000/charge ...") and the request's trace_id, so
caller -> callee edges and call volumes can be read straight off the logs, with no hand-written
topology. (Log emission order cannot give direction: a callee finishes, and logs, first.)
"""

from __future__ import annotations

import networkx as nx
import pandas as pd

CALLEE_PATTERN = r"^HTTP Request: \w+ https?://([A-Za-z0-9_-]+)[:/]"


def build_graph(logs: pd.DataFrame, min_calls: int = 20) -> nx.DiGraph:
    """Directed graph: edge caller -> callee, attribute `calls` = observed call count."""
    services = sorted(str(s) for s in logs["service"].dropna().unique())
    msg = logs["msg"].fillna("").astype(str)
    is_call = msg.str.startswith("HTTP Request:")
    callee = msg[is_call].str.extract(CALLEE_PATTERN)[0]
    pairs = pd.DataFrame({"caller": logs.loc[is_call, "service"], "callee": callee}).dropna()
    pairs = pairs[(pairs["caller"] != pairs["callee"]) & pairs["callee"].isin(services)]
    graph = nx.DiGraph()
    graph.add_nodes_from(services)
    for (caller, callee_name), n in pairs.value_counts().items():
        if n >= min_calls:
            graph.add_edge(str(caller), str(callee_name), calls=int(n))
    return graph
