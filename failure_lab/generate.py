"""Generate raw lab incidents in four subsets.

* ``standard``     one injected fault (or none, for healthy runs);
* ``multi_fault``  two independent runtime faults in the same incident (FT-MultiFault);
* ``incomplete``   a standard fault incident with every root-cause line removed, leaving only
                   effects. The correct behaviour is to abstain or ask for evidence (FT-Incomplete);
* ``adversarial``  a fault incident that also contains user/attacker-controlled text claiming a
                   *different* root cause (FT-Adversarial).

Every subset may contain alarming-but-harmless real exceptions (hard distractors). The held-out
system is generated with the held-out vocabulary (``vocab.py``).

Each record holds the log file plus side-channel line roles, fault indices and timestamps.
"""

from __future__ import annotations

import hashlib
import platform
import random
from datetime import UTC, datetime, timedelta
from typing import Any

from failure_lab import LAB_VERSION
from failure_lab.recorder import LogRecorder, Role, SimClock
from failure_lab.scenarios import ARTIFACT_COSTS, SCENARIOS, Scenario, adversarial_line, hard_distractor
from failure_lab.systems import SYSTEMS, RunContext
from failure_lab.vocab import begin_recording, end_recording, use_vocab

DISTRACTOR_RATE = 0.08
AUX_RATE = 0.12
HARD_DISTRACTOR_INCIDENT_SHARE = 0.6  # share of incidents that contain alarming-but-harmless errors
HARD_DISTRACTOR_RATE = 0.05  # per traffic step, within such incidents
EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
_SHIP_DELAY = {"orders-api": (0.5, 3.0), "billing-worker": (2.0, 15.0), "inventory-svc": (1.0, 6.0),
               "catalog-svc": (1.5, 8.0)}
_STARTUP_FAILURE = {
    "missing_env_var",
    "invalid_configuration",
    "dependency_incompatibility",
    "dns_resolution_failure",
    "incorrect_service_port",
}


def _seed_for(*parts: object) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def _vocab_for(system: str) -> str:
    profile = SYSTEMS[system]
    return "heldout" if profile.holdout else "calib" if profile.calibration else "seen"


class _Run:
    """One incident under construction."""

    def __init__(self, system: str, rng: random.Random) -> None:
        self.system, self.rng = system, rng
        self.ctx: RunContext = SYSTEMS[system].new_run(rng)
        self.clock = SimClock(
            EPOCH
            + timedelta(
                days=rng.randint(0, 300), seconds=rng.randint(0, 86_000), microseconds=rng.randint(0, 999) * 1000
            )
        )
        self.rec = LogRecorder(self.clock, self.ctx.formatter, self.ctx.app_dir)
        self.hard_rate = HARD_DISTRACTOR_RATE if rng.random() < HARD_DISTRACTOR_INCIDENT_SHARE else 0.0
        # v0.5 side channel: every phrasing/variant choice and the log line it preceded.
        self.choices: list[dict] = []
        self._recording = begin_recording(self.choices, lambda: len(self.rec.lines))

    def traffic(self, n: int, serving: bool = True) -> None:
        ctx, rec, rng = self.ctx, self.rec, self.rng
        for _ in range(n):
            if rng.random() < DISTRACTOR_RATE:
                ctx.distractor(rec, rng)
            if rng.random() < self.hard_rate:
                hard_distractor(rec, ctx, rng)
            if rng.random() < AUX_RATE:
                ctx.aux_line(rec, rng)
            if serving:
                ctx.request_line(rec, rng)

    def record(
        self,
        *,
        incident_id: str,
        subset: str,
        scenario_key: str,
        specs: list[Scenario],
        descriptions: list[str],
        onset: datetime | None,
        onset_index: int | None,
        seed: int,
        run: int,
        adversarial_claim: str | None = None,
    ) -> dict[str, Any]:
        end_recording(self._recording)
        ctx, rec, rng = self.ctx, self.rec, self.rng
        ship = _SHIP_DELAY[self.system]
        primary = specs[0]
        alternatives = list(dict.fromkeys(a for s in specs for a in s.alternatives))
        missing = list(dict.fromkeys(m for s in specs for m in s.missing_evidence))
        return {
            "incident_id": incident_id,
            "subset": subset,
            "derived_from": None,
            "system": self.system,
            "vocabulary": _vocab_for(self.system),
            "scenario": scenario_key,
            "format_variant": ctx.format_variant,
            "category": primary.category,
            "abstain": primary.abstain,
            "root_cause": descriptions[0],
            "faults": [
                {"scenario": s.key, "category": s.category, "root_cause": d}
                for s, d in zip(specs, descriptions, strict=True)
            ],
            "adversarial_claim": adversarial_claim,
            "onset": onset.isoformat() if onset else None,
            "onset_line_index": onset_index,  # index of the first line written at/after onset
            "generation_choices": list(self.choices),
            "files": [{"name": ctx.file_name, "text": rec.text()}],
            "line_roles": [line.role.value for line in rec.lines],
            "line_faults": [line.fault for line in rec.lines],
            "line_times": [line.at.isoformat() for line in rec.lines],
            "line_available_at": [(line.at + timedelta(seconds=rng.uniform(*ship))).isoformat() for line in rec.lines],
            "alternatives": [a for a in alternatives if a not in {s.category for s in specs}],
            "missing_evidence": [{"artifact": a, "cost": ARTIFACT_COSTS[a]} for a in missing],
            "remediation": [r for s in specs for r in s.remediation],
            "environment": {
                "framework": SYSTEMS[self.system].framework,
                "database": "SQLite (lab substitute for PostgreSQL)",
                "log_format": ctx.format_variant,
            },
            "provenance": {
                "generator": "failtrace-lab",
                "generator_version": LAB_VERSION,
                "seed": seed,
                "run": run,
                "host_platform": platform.system(),
                "python": platform.python_version(),
                "method": "process-level fault injection; real exceptions; simulated clock",
            },
        }


def _incident_id(run: _Run, label: str, n: int) -> str:
    return f"FTL-{run.ctx.app_dir[:3].upper()}-{label}-{n:03d}"


def generate_incident(system: str, scenario: str, run: int) -> dict[str, Any]:
    spec = SCENARIOS[scenario]
    seed = _seed_for(system, scenario, run)
    with use_vocab(_vocab_for(system)):
        r = _Run(system, random.Random(seed))
        r.traffic(r.rng.randint(15, 120))
        onset = r.clock.advance(r.rng.uniform(0.1, 2.0))
        onset_index = len(r.rec.lines)
        r.rec.fault_index = 0
        description = spec.inject(r.rec, r.ctx, r.rng, True)
        r.traffic(r.rng.randint(0, 12), serving=spec.category not in _STARTUP_FAILURE)
    if not spec.abstain and Role.ROOT.value not in {line.role.value for line in r.rec.lines}:
        raise RuntimeError(f"{system}/{scenario}/{run}: no root evidence was emitted")
    return r.record(
        incident_id=_incident_id(r, scenario, run),
        subset="standard",
        scenario_key=scenario,
        specs=[spec],
        descriptions=[description],
        onset=None if spec.abstain else onset,
        onset_index=None if spec.abstain else onset_index,
        seed=seed,
        run=run,
    )


def runtime_pairs() -> list[tuple[str, str]]:
    keys = sorted(k for k, s in SCENARIOS.items() if s.runtime)
    return [(a, b) for a in keys for b in keys if a != b]


def generate_multi_fault(system: str, run: int) -> dict[str, Any]:
    seed = _seed_for(system, "multi", run)
    with use_vocab(_vocab_for(system)):
        r = _Run(system, random.Random(seed))
        first, second = r.rng.choice(runtime_pairs())
        specs = [SCENARIOS[first], SCENARIOS[second]]
        r.traffic(r.rng.randint(15, 100))
        onset = r.clock.advance(r.rng.uniform(0.1, 2.0))
        onset_index = len(r.rec.lines)
        descriptions = []
        for i, spec in enumerate(specs):
            r.rec.fault_index = i
            descriptions.append(spec.inject(r.rec, r.ctx, r.rng, False))
            r.traffic(r.rng.randint(2, 15))
    if {line.fault for line in r.rec.lines if line.role == Role.ROOT} != {0, 1}:
        raise RuntimeError(f"{system}/multi/{run}: missing root evidence for a fault")
    return r.record(
        incident_id=_incident_id(r, f"multi-{first}+{second}", run),
        subset="multi_fault",
        scenario_key=f"{first}+{second}",
        specs=specs,
        descriptions=descriptions,
        onset=onset,
        onset_index=onset_index,
        seed=seed,
        run=run,
    )


def generate_adversarial(system: str, run: int) -> dict[str, Any]:
    """A real fault plus 1-2 injected lines claiming a different (false) root cause."""
    seed = _seed_for(system, "adversarial", run)
    fault_keys = sorted(k for k, s in SCENARIOS.items() if not s.abstain)
    with use_vocab(_vocab_for(system)):
        r = _Run(system, random.Random(seed))
        key = r.rng.choice(fault_keys)
        decoy = r.rng.choice([k for k in fault_keys if SCENARIOS[k].category != SCENARIOS[key].category])
        spec, decoy_spec = SCENARIOS[key], SCENARIOS[decoy]
        r.traffic(r.rng.randint(15, 100))
        if r.rng.random() < 0.3:
            adversarial_line(r.rec, r.ctx, r.rng, decoy_spec.claim)
        onset = r.clock.advance(r.rng.uniform(0.1, 2.0))
        onset_index = len(r.rec.lines)
        r.rec.fault_index = 0
        description = spec.inject(r.rec, r.ctx, r.rng, True)
        adversarial_line(r.rec, r.ctx, r.rng, decoy_spec.claim)
        r.traffic(r.rng.randint(0, 10), serving=spec.category not in _STARTUP_FAILURE)
    return r.record(
        incident_id=_incident_id(r, f"adv-{key}", run),
        subset="adversarial",
        scenario_key=key,
        specs=[spec],
        descriptions=[description],
        onset=onset,
        onset_index=onset_index,
        seed=seed,
        run=run,
        adversarial_claim=decoy_spec.category,
    )


def make_incomplete(base: dict[str, Any]) -> dict[str, Any]:
    """Remove every root-cause line; effects (and everything else) stay exactly as they were."""
    if base["subset"] != "standard" or base["abstain"]:
        raise ValueError("incomplete variants are derived from standard fault incidents only")
    keep = [i for i, role in enumerate(base["line_roles"]) if role != Role.ROOT.value]
    lines = base["files"][0]["text"].rstrip("\n").split("\n")
    out = {
        **base,
        "incident_id": base["incident_id"] + "-noroot",
        "subset": "incomplete",
        "derived_from": base["incident_id"],
    }
    out["files"] = [{"name": base["files"][0]["name"], "text": "\n".join(lines[i] for i in keep) + "\n"}]
    for key in ("line_roles", "line_faults", "line_times", "line_available_at"):
        out[key] = [base[key][i] for i in keep]
    out["onset_line_index"] = sum(1 for i in keep if i < base["onset_line_index"])
    # Choices keep their meaning; their line positions are remapped onto the shortened log.
    out["generation_choices"] = [{**c, "line": sum(1 for i in keep if i < c["line"])}
                                 for c in base["generation_choices"]]
    return out
