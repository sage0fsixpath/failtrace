"""Causal failure graph construction (spec section 23).

The graph is built from a *verified* diagnosis plus the evidence it cites:

* hypothesis nodes, one per ranked hypothesis; several can coexist, so multiple independent root
  causes are representable instead of being forced into one linear chain;
* event nodes for every cited event; events that are the target of an inferred ``causes`` edge
  are labelled ``failure`` (cascading failure);
* service nodes, linked from the events they emitted (``occurred_in``, observed).

Edge origin is never upgraded: citations and cause-to-effect links are ``inferred``; temporal
precedence, shared request/trace IDs and "emitted by service" are ``observed``.
"""

from __future__ import annotations

import io
from collections import defaultdict
from collections.abc import Sequence

import networkx as nx

from app.schemas.diagnosis import CATEGORY_LABELS, CausalGraph, DiagnosisOutput, GraphEdge, GraphNode
from app.schemas.events import NormalizedEvent

MAX_LABEL = 90


def _event_node_id(key: str) -> str:
    return f"ev:{key}"


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_LABEL else text[: MAX_LABEL - 1] + "…"


def build_graph(diagnosis: DiagnosisOutput, events: Sequence[NormalizedEvent]) -> nx.MultiDiGraph:
    by_key = {e.event_key: e for e in events}
    g = nx.MultiDiGraph()

    def add_event(key: str) -> str | None:
        e = by_key.get(key)
        if e is None:  # verifier already removed unknown references; never invent nodes
            return None
        nid = _event_node_id(key)
        if nid not in g:
            g.add_node(nid, kind="event", label=f"{key} · {_short(e.message)}", event_key=key,
                       service=e.service, severity=e.severity)
        return nid

    def add_edge(src: str, dst: str, relationship: str, origin: str, evidence: list[str], contradicted=False) -> None:
        if g.has_edge(src, dst, key=relationship):
            return
        g.add_edge(src, dst, key=relationship, relationship=relationship, origin=origin,
                   evidence_ids=list(evidence), contradicted=contradicted)

    for rank, h in enumerate(diagnosis.root_cause_hypotheses):
        hid = f"hyp:{h.category.value}"
        g.add_node(hid, kind="hypothesis", label=CATEGORY_LABELS[h.category], category=h.category.value,
                   primary=(rank == 0 and not diagnosis.abstain), rank=rank)
        for key in h.supporting_evidence_ids:
            if (eid := add_event(key)) is not None:
                add_edge(hid, eid, "supported_by", "inferred", [key])
        for key in h.contradictory_evidence_ids:
            if (eid := add_event(key)) is not None:
                add_edge(eid, hid, "contradicts", "inferred", [key], contradicted=True)

    for edge in diagnosis.failure_chain:
        src, dst = add_event(edge.source), add_event(edge.target)
        if src and dst:
            add_edge(src, dst, edge.relationship, edge.origin, edge.evidence_ids)
            if edge.relationship == "causes" and g.nodes[dst]["kind"] == "event":
                g.nodes[dst]["kind"] = "failure"

    for nid, data in list(g.nodes(data=True)):
        if data["kind"] in ("event", "failure") and data.get("service"):
            sid = f"svc:{data['service']}"
            if sid not in g:
                g.add_node(sid, kind="service", label=data["service"], service=data["service"])
            add_edge(nid, sid, "occurred_in", "observed", [data["event_key"]])

    _layout(g, by_key)
    return g


def _layout(g: nx.MultiDiGraph, by_key: dict[str, NormalizedEvent]) -> None:
    """Left-to-right columns: hypotheses | events by causal depth | services."""
    event_nodes = [n for n, d in g.nodes(data=True) if d["kind"] in ("event", "failure")]
    chain = nx.DiGraph()
    chain.add_nodes_from(event_nodes)
    chain.add_edges_from(
        (u, v) for u, v, d in g.edges(data=True)
        if u in chain and v in chain and d["relationship"] in ("causes", "precedes", "same_request", "propagates_to")
    )
    depth: dict[str, int] = {}
    if nx.is_directed_acyclic_graph(chain):
        for node in nx.topological_sort(chain):
            preds = list(chain.predecessors(node))
            depth[node] = 1 + max((depth[p] for p in preds), default=-1)
    else:  # cycles are not expected from the verifier, but never fail layout because of them
        depth = dict.fromkeys(event_nodes, 0)

    event_cols = (max(depth.values()) + 1) if depth else 0
    columns: dict[int, list[str]] = defaultdict(list)
    for n, d in g.nodes(data=True):
        if d["kind"] == "hypothesis":
            columns[0].append(n)
        elif d["kind"] == "service":
            columns[event_cols + 1].append(n)
        else:
            columns[depth[n] + 1].append(n)

    def order(n: str) -> tuple:
        d = g.nodes[n]
        if d["kind"] == "hypothesis":
            return (d["rank"], n)
        e = by_key.get(d.get("event_key") or "")
        ts = e.occurred_at.isoformat() if e and e.occurred_at else ""
        return (ts, n)

    for layer, nodes in columns.items():
        for row, n in enumerate(sorted(nodes, key=order)):
            g.nodes[n]["layer"] = layer
            g.nodes[n]["row"] = row


def independent_root_causes(g: nx.MultiDiGraph) -> int:
    """Count hypotheses whose supporting evidence is disjoint from every higher-ranked one."""
    seen: set[str] = set()
    count = 0
    hyps = sorted((n for n, d in g.nodes(data=True) if d["kind"] == "hypothesis"), key=lambda n: g.nodes[n]["rank"])
    for h in hyps:
        support = {v for _, v, d in g.out_edges(h, data=True) if d["relationship"] == "supported_by"}
        if support and not support & seen:
            count += 1
        seen |= support
    return count


def to_schema(g: nx.MultiDiGraph) -> CausalGraph:
    nodes = [
        GraphNode(id=n, kind=d["kind"], label=d["label"], event_key=d.get("event_key"), service=d.get("service"),
                  severity=d.get("severity"), category=d.get("category"), primary=d.get("primary", False),
                  layer=d["layer"], row=d["row"])
        for n, d in g.nodes(data=True)
    ]
    edges = [
        GraphEdge(id=f"{u}->{v}:{k}", source=u, target=v, relationship=d["relationship"], origin=d["origin"],
                  evidence_ids=d["evidence_ids"], contradicted=d["contradicted"])
        for u, v, k, d in g.edges(keys=True, data=True)
    ]
    causal = nx.DiGraph([(u, v) for u, v, d in g.edges(data=True) if d["relationship"] != "occurred_in"])
    return CausalGraph(nodes=nodes, edges=edges, root_cause_count=independent_root_causes(g),
                       is_acyclic=nx.is_directed_acyclic_graph(causal))


def from_schema(graph: CausalGraph) -> nx.MultiDiGraph:
    g = nx.MultiDiGraph()
    for n in graph.nodes:
        g.add_node(n.id, **n.model_dump(exclude={"id"}, mode="json"))
    for e in graph.edges:
        g.add_edge(e.source, e.target, key=e.relationship, **e.model_dump(exclude={"source", "target"}, mode="json"))
    return g


def to_graphml(graph: CausalGraph) -> str:
    """GraphML export. GraphML attributes must be scalars, so lists are comma-joined and None dropped."""
    g = from_schema(graph)
    flat = nx.MultiDiGraph()
    for n, d in g.nodes(data=True):
        flat.add_node(n, **{k: v for k, v in d.items() if v is not None})
    for u, v, k, d in g.edges(keys=True, data=True):
        attrs = {kk: (",".join(vv) if isinstance(vv, list) else vv) for kk, vv in d.items() if vv is not None}
        flat.add_edge(u, v, key=k, **attrs)
    buf = io.BytesIO()
    nx.write_graphml(flat, buf, encoding="utf-8")
    return buf.getvalue().decode("utf-8")


def normalized_edges(graph: CausalGraph) -> set[tuple[str, str, str]]:
    """Edges as comparable triples, for graph-stability metrics (RCSI, Phase 8)."""
    return {(e.source, e.target, e.relationship) for e in graph.edges if e.relationship != "occurred_in"}
