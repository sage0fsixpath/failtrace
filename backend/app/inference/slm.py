"""FailTrace-SLM diagnostic backend: the fine-tuned model, served by ``inference_server/server.py``.

The model only chooses categories, cites event ids, names alternatives and lists evidence to
collect (``slm_prompt`` answer format). Everything a person reads (explanations, verification
steps, remediation) comes from the fixed per-category templates in ``rules.py``. Free text from the
model never reaches the report, and every citation still goes through the deterministic verifier.

The server runs locally on 127.0.0.1. No proprietary or remote API is involved.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Sequence

from app.inference.base import DiagnosisRequest
from app.inference.rule_based import _failure_chain, _services
from app.inference.rules import RULES
from app.inference.slm_prompt import PROMPT_VERSION, parse_answer, render_prompt
from app.schemas.diagnosis import (
    CATEGORY_LABELS,
    DiagnosisOutput,
    EvidenceRequestSuggestion,
    Hypothesis,
    RemediationSuggestion,
    RootCauseCategory,
)
from app.schemas.events import NormalizedEvent

MAX_NEW_TOKENS = 160
_RULE_BY_CATEGORY = {r.category: r for r in RULES}
# What a responder should collect, for each evidence kind the model may list.
EVIDENCE_KIND_TEXT = {
    "configuration_snapshot": "The effective configuration of the failing service at the time of the failure",
    "container_restart_history": "Container restart and exit history (exit codes, OOM kills)",
    "database_server_logs": "Database server logs for the same time window",
    "db_connection_metrics": "Database connection metrics (active, idle and waiting connections)",
    "dependency_versions": "Installed dependency versions (lock file or pip freeze) of the failing build",
    "environment_variable_presence": "Which required environment variables were set (names only, not values)",
    "memory_usage": "Memory usage of the failing process or container over the incident window",
    "migration_logs": "Database migration logs and the current schema version",
    "network_connectivity": "Network connectivity checks between the service and its dependencies",
    "pool_configuration": "Connection pool settings (size, overflow, timeout)",
    "service_port_configuration": "Configured and actually listening ports of the services involved",
    "trace_samples": "Distributed traces of failing requests",
    "upstream_logs": "Logs from the upstream services the failing component calls",
}
LIMITATIONS = (
    "FailTrace-SLM v0.1: Qwen2.5-Coder-1.5B-Instruct fine-tuned with QLoRA on synthetic FailTrace-Lab incidents. "
    "It has not been validated on real production logs.",
    "The model chooses categories and cites events only. Explanations, verification steps and remediation are "
    "fixed templates for the predicted category.",
    "Known weakness (measured on an unseen lab system): a missing environment variable reported as a KeyError "
    "can be labelled invalid configuration, and DNS failures can be labelled network failures.",
    "A hypothesis score is the model's own probability for the category it wrote. It is a ranking signal, "
    "not a calibrated probability of being right; the reliability gate is what estimates that.",
    "Causal edges marked 'inferred' are hypotheses; temporal order alone does not prove causation.",
)


class SlmUnavailable(RuntimeError):
    pass


def cause_scores(n_causes: int, probs: Sequence[float] | None) -> list[float]:
    """Ranking score per cause: the model's own probability for the category it wrote (uncalibrated),
    or a fixed rank-based score when the server didn't report probabilities."""
    if probs is not None and len(probs) >= n_causes:
        return [round(float(p), 4) for p in probs[:n_causes]]
    return [round(1.0 - 0.2 * i, 2) for i in range(n_causes)]


class SlmClient:
    def __init__(self, url: str, token: str | None = None, timeout_s: float = 120.0) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.timeout_s = timeout_s

    def _call(self, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method="POST" if data else "GET")  # noqa: S310
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout_s) as resp:  # noqa: S310 - fixed local URL
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            raise SlmUnavailable(f"FailTrace-SLM server returned {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SlmUnavailable(f"FailTrace-SLM server is not reachable at {self.url}: {exc}") from exc

    def health(self) -> dict:
        return self._call("/health", timeout=5)

    def generate(self, messages: list[dict], max_new_tokens: int = MAX_NEW_TOKENS) -> dict:
        return self._call("/generate", {"messages": messages, "max_new_tokens": max_new_tokens})


def _summary(events: Sequence[NormalizedEvent], verdict: str) -> str:
    errors = [e for e in events if e.severity in ("ERROR", "CRITICAL")]
    if not errors:
        return f"{len(events)} events reviewed; no error-level events were found. {verdict}"
    services = ", ".join(_services(errors)) or "unidentified services"
    return f"{len(errors)} error-level event{'s' if len(errors) != 1 else ''} across {services}. {verdict}"


class SlmDiagnoser:
    name = "failtrace-slm"
    is_baseline = False

    def __init__(self, client: SlmClient) -> None:
        self.client = client
        ident = client.health()  # fails fast (503 at the API) when the server isn't running
        if ident.get("prompt_version") != PROMPT_VERSION:
            raise SlmUnavailable(f"server prompt format {ident.get('prompt_version')!r} != backend {PROMPT_VERSION!r}")
        self.identity = ident
        sha = (ident.get("adapter_sha256") or "")[:12]
        self.version = f"{ident.get('adapter') or 'base'}@{sha or ident.get('revision', '')[:12]}"

    def diagnose(self, request: DiagnosisRequest) -> DiagnosisOutput:
        events = request.events
        prompt = render_prompt(events, environment=request.environment or None,
                               line_counts=request.file_line_counts or None)
        reply = self.client.generate(prompt.messages())
        parsed = parse_answer(reply.get("text", ""))
        by_key = {e.event_key: e for e in events}
        shown = set(prompt.shown_keys)
        limitations = list(LIMITATIONS)
        if prompt.omitted:
            limitations.append(f"{prompt.omitted} lower-severity selected events were left out of the model's input "
                               "to fit its context length.")
        if parsed is None:
            limitations.append("The model's output could not be parsed, so no diagnosis is given.")
            return DiagnosisOutput(incident_summary=_summary(events, "The model produced no usable answer."),
                                   uncertainty_level="high", abstain=True, limitations=limitations)

        hypotheses: list[Hypothesis] = []
        # parse_answer drops unknown categories, so probabilities are only aligned when nothing was dropped.
        raw_probs = reply.get("cause_probs")
        aligned = raw_probs if raw_probs is not None and len(raw_probs) == len(parsed["causes"]) else None
        scores = cause_scores(len(parsed["causes"]), aligned)
        for rank, c in enumerate(parsed["causes"]):
            cat = RootCauseCategory(c["category"])
            rule = _RULE_BY_CATEGORY.get(cat)
            cited = [k for k in c["evidence"] if k in shown]  # the verifier re-checks; unseen ids never count
            hypotheses.append(Hypothesis(
                category=cat,
                explanation=(rule.explanation if rule else CATEGORY_LABELS[cat])
                + f" FailTrace-SLM cited {len(cited)} event{'s' if len(cited) != 1 else ''} for this cause.",
                score=scores[rank],
                supporting_evidence_ids=cited,
                alternative_explanations=[CATEGORY_LABELS[RootCauseCategory(a)] for a in parsed["alternatives"]],
                missing_information=list(rule.missing_information) if rule else [],
                verification_requirements=list(rule.verification) if rule else [],
                affected_services=_services([by_key[k] for k in cited if k in by_key]),
            ))
        listed = {h.category for h in hypotheses}
        for a in parsed["alternatives"]:
            cat = RootCauseCategory(a)
            if cat in listed:
                continue
            listed.add(cat)
            hypotheses.append(Hypothesis(category=cat, score=0.0,
                                         explanation="Considered by the model as an alternative; it cited no "
                                                     "evidence for it."))

        abstain = parsed["abstain"] or not parsed["causes"]
        top = hypotheses[0] if hypotheses and not abstain else None
        missing = [EVIDENCE_KIND_TEXT[k] for k in parsed["missing"]]
        requests = [EvidenceRequestSuggestion(artifact_type=k, description=EVIDENCE_KIND_TEXT[k])
                    for k in parsed["missing"]]
        fixes, chain, steps = [], [], []
        if top is not None:
            rule = _RULE_BY_CATEGORY.get(top.category)
            if rule and rule.remediation:
                key, title, rsteps = rule.remediation
                fixes.append(RemediationSuggestion(template_key=key, title=title, steps=list(rsteps)))
            if rule:
                requests += [EvidenceRequestSuggestion(artifact_type=a, description=d)
                             for a, d in rule.evidence_requests]
                missing = missing or list(rule.missing_information)
            root = [by_key[k] for k in top.supporting_evidence_ids if k in by_key]
            cited_all = {k for h in hypotheses for k in h.supporting_evidence_ids}
            effects = [e for e in events if e.severity in ("ERROR", "CRITICAL") and e.event_key not in cited_all]
            chain = _failure_chain(root, effects)
            steps = list(top.verification_requirements)
            verdict = f"FailTrace-SLM's most supported hypothesis: {CATEGORY_LABELS[top.category]}."
            if len([h for h in hypotheses if h.supporting_evidence_ids]) > 1:
                verdict += " It also reports an independent second cause."
        else:
            verdict = "FailTrace-SLM found no root cause supported by the evidence and abstained."

        support = list(dict.fromkeys(k for h in hypotheses[:1] for k in h.supporting_evidence_ids)) if top else []
        return DiagnosisOutput(
            incident_summary=_summary(events, verdict),
            observed_facts=[f"{e.event_key} [{e.service or 'unknown service'}] {e.severity}: {e.message[:160]}"
                            for e in events if e.event_key in set(support)][:8],
            root_cause_hypotheses=hypotheses,
            supporting_evidence_ids=support,
            failure_chain=chain,
            affected_services=_services([by_key[k] for k in support if k in by_key]),
            missing_evidence=missing,
            recommended_evidence_requests=requests,
            recommended_fixes=fixes,
            verification_steps=steps,
            uncertainty_level="high" if abstain else ("medium" if len(support) < 2 else "low"),
            abstain=abstain,
            limitations=limitations,
        )
