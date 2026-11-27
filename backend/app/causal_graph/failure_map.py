"""Service-level failure map: which component failed, in what order, and why.

One bubble per service (events without a service are grouped by source file). For each it records
how many errors it logged, when it first failed, its status, its most frequent error messages, and
an explanation of *why* it is failing, traced back to the root cause.

Status:
* ``root_cause``: the service that emitted the evidence cited for the diagnosed root cause;
* ``failed``: it logged errors after the root cause, so it was probably affected by it;
* ``failing``: it logged errors but no root cause was diagnosed (cause not determined);
* ``degraded``: warnings only;
* ``healthy``: no warnings or errors.

Links follow the causal graph's rule that an edge's origin is never upgraded:
* **observed**: the two services handled the same request or trace id, with the direction taken from
  which side saw the id first, or the diagnosis's own failure chain links their events;
* **inferred**: the root-cause service failed first and the other service failed later. Timing
  suggests propagation but doesn't prove it, and the UI says so.

Pure function over plain data: no database, no model calls.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.schemas.diagnosis import CATEGORY_LABELS, DiagnosisOutput, RootCauseCategory
from app.schemas.events import NormalizedEvent

ERROR_LEVELS = {"ERROR", "CRITICAL"}
MAX_MESSAGES = 5


@dataclass
class _Svc:
    id: str
    name: str
    events: list[NormalizedEvent]


def _service_key(e: NormalizedEvent, file_names: dict[str, str]) -> tuple[str, str]:
    if e.service:
        return f"svc:{e.service}", e.service
    name = file_names.get(e.source_file, e.source_file)
    return f"file:{e.source_file}", f"{name} (no service)"


def _first(times: Sequence[datetime | None]) -> datetime | None:
    ts = [t for t in times if t is not None]
    return min(ts) if ts else None


def _secs(t: datetime | None, t0: datetime | None) -> float | None:
    return round((t - t0).total_seconds(), 3) if t is not None and t0 is not None else None


def build_failure_map(events: Sequence[NormalizedEvent], diagnosis: DiagnosisOutput | None,
                      file_names: dict[str, str] | None = None) -> dict:
    file_names = file_names or {}
    services: dict[str, _Svc] = {}
    svc_of: dict[str, str] = {}
    for e in events:
        sid, name = _service_key(e, file_names)
        services.setdefault(sid, _Svc(sid, name, [])).events.append(e)
        svc_of[e.event_key] = sid
    t0 = _first([e.occurred_at for e in events])

    # Root cause: the services that emitted the evidence cited for the diagnosis given (the top
    # hypothesis). Lower-ranked candidates are alternatives, not causes; their evidence is only
    # listed as cited.
    given = diagnosis is not None and not diagnosis.abstain and bool(diagnosis.root_cause_hypotheses)
    # The same cause often shows up in several services (pool exhaustion in the database *and* in
    # every client of it). The root is where its evidence appears first; services that show it
    # later are affected, and their explanation says they carry root-cause evidence too.
    root_categories: dict[str, list[str]] = defaultdict(list)
    cited: dict[str, set[str]] = defaultdict(set)
    by_key = {e.event_key: e for e in events}
    if diagnosis is not None:
        for h in diagnosis.root_cause_hypotheses:
            for k in h.supporting_evidence_ids:
                if k in svc_of:
                    cited[svc_of[k]].add(k)
    if given:
        top = diagnosis.root_cause_hypotheses[0]
        keys = [k for k in top.supporting_evidence_ids if k in svc_of]
        timed = [by_key[k].occurred_at for k in keys if by_key[k].occurred_at is not None]
        earliest = min(timed) if timed else None
        for k in keys:
            if earliest is None or by_key[k].occurred_at == earliest:
                root_categories[svc_of[k]] = [top.category.value]
    root_start = earliest if given else None  # when the root cause first showed up in the logs
    roots = set(root_categories)
    top_cited = set(diagnosis.root_cause_hypotheses[0].supporting_evidence_ids) if given else set()

    nodes = []
    first_error: dict[str, datetime | None] = {}
    for sid, s in services.items():
        errs = [e for e in s.events if (e.severity or "").upper() in ERROR_LEVELS]
        warns = [e for e in s.events if (e.severity or "").upper() == "WARNING"]
        first_error[sid] = _first([e.occurred_at for e in errs])
        first_problem = _first([e.occurred_at for e in errs + warns])
        if sid in roots:
            status = "root_cause"
        elif errs:
            status = "failed" if given else "failing"
        elif warns:
            status = "degraded"
        else:
            status = "healthy"
        # Group by template, but show a real example line (templates read like "status=<NUM>").
        msgs: Counter[str] = Counter()
        keys: dict[str, list[str]] = defaultdict(list)
        example: dict[str, str] = {}
        for e in errs or warns:
            group = e.template or e.message
            msgs[group] += e.occurrence_count
            keys[group].append(e.event_key)
            example.setdefault(group, e.message)
        nodes.append({
            "id": sid, "name": s.name, "status": status,
            "events": len(s.events), "errors": sum(e.occurrence_count for e in errs),
            "warnings": sum(e.occurrence_count for e in warns),
            "first_seen_s": _secs(_first([e.occurred_at for e in s.events]), t0),
            "first_error_s": _secs(first_error[sid], t0),
            "first_problem_s": _secs(first_problem, t0),  # first warning or error
            "first_error_key": min(errs, key=lambda x: (x.occurred_at is None, x.occurred_at, x.event_key)).event_key
            if errs else None,
            "root_cause_categories": root_categories.get(sid, []),
            "cited_evidence": sorted(cited.get(sid, ())),
            "shows_root_cause_evidence": sid not in roots and bool(cited.get(sid, set()) & top_cited),
            "top_messages": [{"text": example[t][:200], "count": c, "event_keys": keys[t][:6]}
                             for t, c in msgs.most_common(MAX_MESSAGES)],
        })

    edges = _edges(services, svc_of, diagnosis, roots, first_error, root_start)
    by_id = {n["id"]: n for n in nodes}
    for n in nodes:
        n["explanation"] = _explain(n, by_id, edges, roots, given)
    span = _secs(max(e.occurred_at for e in events if e.occurred_at), t0) if t0 else None
    problems = [n["first_problem_s"] for n in nodes if n["first_problem_s"] is not None]
    return {
        "nodes": nodes, "edges": edges, "span_s": span, "diagnosis_given": given,
        # the window in which services went wrong, for colouring and labels
        "problem_window_s": [min(problems), max(problems)] if problems else None,
        "root_start_s": _secs(root_start, t0),
        "root_cause": None if not given else {
            "category": diagnosis.root_cause_hypotheses[0].category.value,
            "label": CATEGORY_LABELS[diagnosis.root_cause_hypotheses[0].category],
            "services": sorted(roots)},
    }


def _edges(services, svc_of, diagnosis, roots, first_error, root_start) -> list[dict]:
    out: dict[tuple[str, str], dict] = {}

    def add(src: str, dst: str, kind: str, origin: str, evidence: list[str], note: str) -> None:
        if src == dst:
            return
        e = out.get((src, dst))
        if e is None:
            out[(src, dst)] = {"source": src, "target": dst, "kind": kind, "origin": origin,
                               "evidence": evidence[:8], "weight": 1, "note": note}
        else:
            e["weight"] += 1
            e["evidence"] = list(dict.fromkeys(e["evidence"] + evidence))[:8]
            if origin == "observed" and e["origin"] != "observed":
                e.update(kind=kind, origin=origin, note=note)

    # Observed: the same request/trace id seen in two services; direction = who saw it first.
    seen: dict[str, dict[str, NormalizedEvent]] = defaultdict(dict)
    for sid, s in services.items():
        for e in sorted(s.events, key=lambda x: (x.occurred_at is None, x.occurred_at, x.event_key)):
            for rid in {e.request_id, e.trace_id} - {None}:
                seen[rid].setdefault(sid, e)
    for rid, per in seen.items():
        if len(per) < 2:
            continue
        ordered = sorted(per.items(), key=lambda kv: (kv[1].occurred_at is None, kv[1].occurred_at, kv[1].event_key))
        for (a, ea), (b, eb) in zip(ordered, ordered[1:], strict=False):
            add(a, b, "same_request", "observed", [ea.event_key, eb.event_key],
                f"Both handled request {rid}; {services[a].name} saw it first.")

    # Observed or inferred links taken from the verified diagnosis's own failure chain.
    if diagnosis is not None:
        for c in diagnosis.failure_chain:
            a, b = svc_of.get(c.source), svc_of.get(c.target)
            if a and b and c.relationship in ("causes", "propagates_to", "same_request"):
                add(a, b, "propagates_to" if c.relationship != "same_request" else "same_request", c.origin,
                    [c.source, c.target], f"From the diagnosis's failure chain ({c.relationship}, {c.origin}).")

    # Inferred: the root cause showed up first, another service failed afterwards.
    for r in roots:
        t_r = root_start or first_error.get(r)
        for sid in services:
            if sid in roots or (r, sid) in out or first_error.get(sid) is None:
                continue
            if t_r is None or first_error[sid] >= t_r:
                lag = (first_error[sid] - t_r).total_seconds() if t_r else None
                add(r, sid, "propagates_to", "inferred", [],
                    f"{services[sid].name} started failing "
                    + (f"{lag:.1f} s after" if lag is not None else "after")
                    + f" the root cause appeared in {services[r].name}; "
                    "timing suggests propagation but does not prove it.")
    return list(out.values())


def _explain(n: dict, by_id: dict, edges: list[dict], roots: set[str], given: bool) -> list[str]:
    """Why this service is in this state, as short sentences from the root cause to it."""
    if n["status"] == "healthy":
        return ["No warnings or errors were logged by this service."]
    if n["status"] == "root_cause":
        cats = ", ".join(CATEGORY_LABELS[RootCauseCategory(c)] for c in n["root_cause_categories"])
        ev = ", ".join(n["cited_evidence"][:4])
        return [f"Root cause: {cats}.", f"The diagnosis cites its own log events as evidence ({ev})."]
    if not given:
        return ["This service logged errors, but no root cause was diagnosed with enough evidence.",
                "Collect the evidence suggested under “Evidence to collect” and re-run the diagnosis."]
    # The path back to a root-cause service with the fewest inferred links, then the largest share of
    # observed links (more of the story is proven), then the shortest.
    incoming = defaultdict(list)
    for e in edges:
        incoming[e["target"]].append(e)
    candidates: list[list[dict]] = []

    def walk(node: str, trail: list[dict], visited: set[str]) -> None:
        if len(trail) >= 4:
            return
        for e in incoming[node]:
            if e["source"] in visited:
                continue
            step = [e, *trail]
            if e["source"] in roots:
                candidates.append(step)
            else:
                walk(e["source"], step, visited | {e["source"]})

    walk(n["id"], [], {n["id"]})
    path = min(candidates, key=lambda p: (sum(e["origin"] != "observed" for e in p),
                                          -sum(e["origin"] == "observed" for e in p) / len(p), len(p)), default=None)
    if n["status"] == "degraded":
        lead = "Only warnings here; it may be feeling the effects of the failure."
    else:
        lead = f"It logged {n['errors']} error(s) after the root cause appeared."
    if n.get("shows_root_cause_evidence"):
        lead += (f" Its own logs show the same root cause ({', '.join(n['cited_evidence'][:3])}), "
                 "but it appeared here later than in the root-cause service.")
    if not path:
        return [lead, "No link to the root-cause service was found in the logs; it may be a separate problem."]
    steps = [lead]
    for e in path:
        steps.append(f"{by_id[e['source']]['name']} → {by_id[e['target']]['name']}: {e['note']}"
                     + (" (observed)" if e["origin"] == "observed" else " (inferred)"))
    return steps
