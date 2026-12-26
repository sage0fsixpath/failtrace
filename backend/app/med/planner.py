"""FailTrace-MED: Minimum Evidence Discovery (spec section 16).

When a diagnosis is withheld, ambiguous or unstable, MED recommends the **one** next artifact that
best separates the competing hypotheses per unit of collection cost:

    EIG(k)     = H(belief) - E_o[ H(belief | observation o of artifact k) ]
    Utility(k) = EIG(k) / (cost(k) + epsilon)

The parts are explicit, so each can be inspected and replaced:

* **Belief** over root causes comes from the backend's ranked candidates and an *empirical*
  rank-hit table: how often the true cause was ranked 1st, 2nd, 3rd or not at all, measured on
  lab data (``params/belief-<backend>.json``, fitted by ``training/fit_med_belief.py``). The
  remaining mass is spread over the other categories. Raw model scores are never treated as
  probabilities.
* **Observation model**: requesting artifact k gives one of two observations, "shows a fault" or
  "normal". ``P(shows a fault | cause c) = HIT`` when k is a discriminating artifact for c,
  else ``FALSE_ALARM``. Which artifacts discriminate which cause comes from FailTrace-Lab's
  scenario design (``LAB_DISCRIMINATORS``, mirrored from ``failure_lab/scenarios.py`` and
  checked by a test); four categories the lab doesn't simulate use a hand-written mapping
  (``MANUAL_DISCRIMINATORS``). HIT and FALSE_ALARM are **assumptions**, not measured on real
  artifacts. That is the main limitation of MED v0 and is stated wherever its output is shown.
* **Cost**: collection minutes, effort, privacy risk and operational risk from the lab's artifact
  table, normalised to [0, 1] and combined with documented weights (``COST_WEIGHTS``).
  Computational cost is ~0 for every artifact here.

Only artifacts from a fixed list can be requested, and none of them asks for a secret.
Environment-variable presence explicitly asks for names, never values.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.inference.slm import EVIDENCE_KIND_TEXT
from app.schemas.diagnosis import CATEGORY_LABELS, RootCauseCategory

PARAMS_DIR = Path(__file__).resolve().parent / "params"
CATEGORIES: tuple[str, ...] = tuple(c.value for c in RootCauseCategory if c is not RootCauseCategory.UNKNOWN)

# Mirrors failure_lab/scenarios.py ARTIFACT_COSTS (a research test checks they match).
ARTIFACT_COSTS: dict[str, dict[str, float]] = {
    "db_connection_metrics": {"minutes": 5, "effort": 2, "privacy": 0.1, "operational": 0.0},
    "pool_configuration": {"minutes": 3, "effort": 1, "privacy": 0.1, "operational": 0.0},
    "database_server_logs": {"minutes": 10, "effort": 3, "privacy": 0.4, "operational": 0.0},
    "container_restart_history": {"minutes": 2, "effort": 1, "privacy": 0.0, "operational": 0.0},
    "service_port_configuration": {"minutes": 3, "effort": 1, "privacy": 0.0, "operational": 0.0},
    "network_connectivity": {"minutes": 5, "effort": 2, "privacy": 0.0, "operational": 0.1},
    "migration_logs": {"minutes": 5, "effort": 2, "privacy": 0.1, "operational": 0.0},
    "environment_variable_presence": {"minutes": 2, "effort": 1, "privacy": 0.2, "operational": 0.0},
    "configuration_snapshot": {"minutes": 3, "effort": 1, "privacy": 0.3, "operational": 0.0},
    "dependency_versions": {"minutes": 3, "effort": 1, "privacy": 0.0, "operational": 0.0},
    "memory_usage": {"minutes": 5, "effort": 2, "privacy": 0.0, "operational": 0.0},
    "upstream_logs": {"minutes": 10, "effort": 3, "privacy": 0.3, "operational": 0.0},
    "trace_samples": {"minutes": 8, "effort": 3, "privacy": 0.2, "operational": 0.0},
}
# Mirrors the scenarios' missing_evidence: artifacts that would show each lab fault.
LAB_DISCRIMINATORS: dict[str, tuple[str, ...]] = {
    "db_connection_refused": ("container_restart_history", "database_server_logs", "service_port_configuration"),
    "db_migration_failure": ("migration_logs",),
    "db_pool_exhaustion": ("db_connection_metrics", "pool_configuration"),
    "dependency_incompatibility": ("dependency_versions",),
    "dns_resolution_failure": ("configuration_snapshot", "network_connectivity"),
    "incorrect_service_port": ("service_port_configuration",),
    "invalid_configuration": ("configuration_snapshot",),
    "memory_exhaustion": ("memory_usage",),
    "missing_env_var": ("environment_variable_presence",),
    "network_failure": ("network_connectivity", "upstream_logs"),
    "request_timeout": ("trace_samples", "upstream_logs"),
}
# Categories FailTrace-Lab doesn't simulate: hand-written, not lab-derived.
MANUAL_DISCRIMINATORS: dict[str, tuple[str, ...]] = {
    "db_auth_failure": ("database_server_logs", "environment_variable_presence"),
    "upstream_unavailable": ("upstream_logs", "container_restart_history"),
    "failed_health_check": ("container_restart_history", "configuration_snapshot"),
    "application_startup_failure": ("container_restart_history", "configuration_snapshot", "dependency_versions"),
}
DISCRIMINATORS = {**LAB_DISCRIMINATORS, **MANUAL_DISCRIMINATORS}

HIT = 0.9  # assumed P(artifact shows a fault | it discriminates the true cause)
FALSE_ALARM = 0.1  # assumed P(artifact shows a fault | it doesn't)
COST_WEIGHTS = {"minutes": 0.3, "effort": 0.3, "privacy": 0.3, "operational": 0.1}  # sum to 1
EPSILON = 0.05
MIN_EIG_BITS = 0.05  # below this a request isn't worth the user's time
STOP_BELIEF = 0.9  # stop when one cause has at least this belief (lab-derived belief, see above)
DEFAULT_RANK_HIT = {"rank_hit": [0.5, 0.15, 0.07], "source": "default (no fitted table for this backend)"}


@dataclass(frozen=True)
class Candidate:
    artifact: str
    description: str
    eig_bits: float
    cost: float
    utility: float
    cost_breakdown: dict[str, float]
    rationale: str


def cost_of(artifact: str) -> tuple[float, dict[str, float]]:
    c = ARTIFACT_COSTS[artifact]
    parts = {"minutes": min(c["minutes"], 10) / 10, "effort": (c["effort"] - 1) / 4,
             "privacy": c["privacy"], "operational": c["operational"]}
    return round(sum(COST_WEIGHTS[k] * v for k, v in parts.items()), 4), {k: round(v, 3) for k, v in parts.items()}


def load_rank_hit(backend: str, abstained: bool) -> dict:
    """Rank-hit table for a backend, for the state MED starts from (diagnosis answered or withheld)."""
    path = PARAMS_DIR / f"belief-{backend}.json"
    if not path.exists():
        return dict(DEFAULT_RANK_HIT)
    tables = json.loads(path.read_text(encoding="utf-8"))
    return tables.get("abstained" if abstained else "answered") or dict(DEFAULT_RANK_HIT)


def belief_from_ranking(ranked: Sequence[str], rank_hit: Sequence[float],
                        excluded: Iterable[str] = ()) -> dict[str, float]:
    """P(true cause) from the backend's ranking and its empirical rank-hit rates."""
    ranked = [c for c in dict.fromkeys(ranked) if c in CATEGORIES][: len(rank_hit)]
    belief = {c: rank_hit[i] for i, c in enumerate(ranked)}
    others = [c for c in CATEGORIES if c not in belief]
    rest = max(0.0, 1.0 - sum(belief.values()))
    for c in others:
        belief[c] = rest / len(others) if others else 0.0
    for c in excluded:
        belief[c] = 0.0
    return normalise(belief)


def normalise(belief: Mapping[str, float]) -> dict[str, float]:
    total = sum(belief.values())
    return {c: p / total for c, p in belief.items()} if total > 0 else dict(belief)


def entropy(belief: Mapping[str, float]) -> float:
    return -sum(p * math.log2(p) for p in belief.values() if p > 0)


# artifact -> cause -> P(shows a fault | cause); only its artifacts can be requested. None means the
# assumed model described above.
ObservationTable = Mapping[str, Mapping[str, float]]


def p_fault(artifact: str, cause: str, table: ObservationTable | None = None) -> float:
    if table is not None:
        return table[artifact][cause]
    return HIT if artifact in DISCRIMINATORS.get(cause, ()) else FALSE_ALARM


def update(belief: Mapping[str, float], artifact: str, shows_fault: bool,
           table: ObservationTable | None = None) -> dict[str, float]:
    return normalise({c: p * (p_fault(artifact, c, table) if shows_fault else 1 - p_fault(artifact, c, table))
                      for c, p in belief.items()})


def expected_information_gain(belief: Mapping[str, float], artifact: str,
                              table: ObservationTable | None = None) -> float:
    p_yes = sum(p * p_fault(artifact, c, table) for c, p in belief.items())
    gain = entropy(belief)
    for shows, p_o in ((True, p_yes), (False, 1 - p_yes)):
        if p_o > 0:
            gain -= p_o * entropy(update(belief, artifact, shows, table))
    return max(0.0, gain)


def rank_requests(belief: Mapping[str, float], asked: Iterable[str] = (), use_cost: bool = True,
                  table: ObservationTable | None = None) -> list[Candidate]:
    asked = set(asked)
    top = sorted(belief.items(), key=lambda kv: -kv[1])[:3]
    out = []
    for artifact in ARTIFACT_COSTS if table is None else table:
        if artifact in asked:
            continue
        eig = expected_information_gain(belief, artifact, table)
        cost, parts = cost_of(artifact)
        separates = [c for c, _ in top if artifact in DISCRIMINATORS.get(c, ())]
        names = [CATEGORY_LABELS[RootCauseCategory(c)].lower() for c in separates]
        rationale = (f"Would show a fault if the cause is {' or '.join(names)}, and look normal otherwise."
                     if separates else "Helps rule out causes outside the current top candidates.")
        out.append(Candidate(artifact, EVIDENCE_KIND_TEXT[artifact], round(eig, 4), cost,
                             round(eig / (cost + EPSILON) if use_cost else eig, 4), parts, rationale))
    return sorted(out, key=lambda c: (-c.utility, c.cost, c.artifact))


def stop_reason(belief: Mapping[str, float], candidates: Sequence[Candidate], requests_made: int,
                budget: int, accepted_by_gate: bool = False) -> str | None:
    """Why MED should stop now, or None to continue (spec: stopping conditions)."""
    if accepted_by_gate:
        return "The diagnosis passed the calibrated reliability gate."
    if max(belief.values(), default=0.0) >= STOP_BELIEF:
        return f"One cause has at least {STOP_BELIEF:.0%} belief."
    if requests_made >= budget:
        return "The evidence request budget is used up."
    if not candidates or candidates[0].eig_bits < MIN_EIG_BITS:
        return "No remaining artifact is expected to change the picture meaningfully; the incident is underdetermined."
    return None
