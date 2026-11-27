"use client";

import clsx from "clsx";
import { AlertTriangle, CheckCircle2, CircleHelp, Play, XCircle } from "lucide-react";

import { Button, ErrorText, Notice } from "@/components/ui";
import type { Investigation, VerificationStatus } from "@/lib/types";

export const CATEGORY_LABELS: Record<string, string> = {
  db_connection_refused: "Database unreachable (connection refused)",
  db_auth_failure: "Database authentication failure",
  db_pool_exhaustion: "Database connection exhaustion",
  db_migration_failure: "Database migration / schema mismatch",
  incorrect_service_port: "Incorrect service port",
  dns_resolution_failure: "Hostname resolution failure",
  missing_env_var: "Missing environment variable",
  invalid_configuration: "Invalid configuration",
  dependency_incompatibility: "Dependency incompatibility",
  memory_exhaustion: "Memory exhaustion",
  network_failure: "Network failure",
  request_timeout: "Request timeout",
  upstream_unavailable: "Upstream service unavailable",
  failed_health_check: "Failed health check",
  application_startup_failure: "Application startup failure",
  unknown: "Unknown",
};

const STATUS_META: Record<VerificationStatus, { label: string; className: string; icon: typeof CheckCircle2 }> = {
  reference_valid: { label: "Evidence references valid", className: "text-ok", icon: CheckCircle2 },
  semantically_supported: { label: "Semantically supported", className: "text-ok", icon: CheckCircle2 },
  partially_supported: { label: "Partially supported", className: "text-warn", icon: AlertTriangle },
  contradicted: { label: "Contradicted", className: "text-danger", icon: XCircle },
  insufficient_evidence: { label: "Insufficient evidence", className: "text-danger", icon: XCircle },
  unverified: { label: "Unverified", className: "text-muted", icon: CircleHelp },
};

const UNCERTAINTY_STYLE = { low: "text-ok", medium: "text-warn", high: "text-danger" } as const;

function EvidenceChip({ id, onSelect, tone = "default" }: { id: string; onSelect: (id: string) => void; tone?: "default" | "contra" }) {
  return (
    <button
      type="button"
      onClick={() => onSelect(id)}
      title={`Show ${id} in source`}
      className={clsx(
        "rounded border px-1.5 py-0.5 font-mono text-[11px] hover:border-accent hover:text-accent",
        tone === "contra" ? "border-danger/40 text-danger" : "border-border",
      )}
    >
      {id}
    </button>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-1.5">
      <h3 className="text-[11px] font-medium uppercase tracking-wide text-muted">{title}</h3>
      {children}
    </section>
  );
}

// Non-terminal investigation states, as the backend reports them, and what to tell the user.
export const IN_PROGRESS: Record<string, string> = {
  queued: "Queued.",
  selecting_evidence: "Selecting evidence…",
  generating_hypotheses: "The model is diagnosing…",
  verifying_evidence: "Verifying the cited evidence…",
};

export function DiagnosisPanel({
  investigation,
  loading,
  running,
  runError,
  canRun,
  onRun,
  onSelectEvidence,
}: {
  investigation: Investigation | null | undefined;
  loading: boolean;
  running: boolean;
  runError: unknown;
  canRun: boolean;
  onRun: () => void;
  onSelectEvidence: (eventKey: string) => void;
}) {
  const result = investigation?.result;
  const d = result?.diagnosis;
  const statusByCategory = Object.fromEntries((result?.verification.hypotheses ?? []).map((h) => [h.category, h.status]));
  const inProgress = investigation != null && IN_PROGRESS[investigation.state] !== undefined;
  const busy = running || inProgress;

  return (
    <div className="space-y-4 p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-xs font-medium uppercase tracking-wide text-muted">Diagnosis</h2>
        <Button variant={investigation ? "secondary" : "primary"} disabled={!canRun || busy} onClick={onRun}>
          <Play className="h-3.5 w-3.5" aria-hidden />
          {busy ? "Running…" : investigation ? "Re-run" : "Run diagnosis"}
        </Button>
      </div>
      {inProgress && (
        <Notice>
          {IN_PROGRESS[investigation.state]} The fine-tuned model takes about 10–20 seconds on this machine; this
          panel updates when it finishes.
        </Notice>
      )}
      <ErrorText error={runError} />
      {loading && <p className="text-muted">Loading…</p>}
      {!loading && !investigation && (
        <Notice>No diagnosis yet. Run one to rank root-cause hypotheses from the uploaded evidence.</Notice>
      )}
      {investigation?.state === "failed" && (
        <Notice tone="warn">The investigation failed: {investigation.error}</Notice>
      )}

      {result && d && (
        <>
          {result.is_baseline && (
            <Notice tone="warn">
              Rule-based baseline ({result.backend} {result.model_version}). This is pattern matching, not the
              fine-tuned FailTrace model. Scores rank hypotheses and are not probabilities.
            </Notice>
          )}
          {!result.is_baseline && (
            <Notice>
              FailTrace-SLM ({result.model_version}), fine-tuned on synthetic lab incidents and not yet validated on
              real production logs. It picks categories and cites events; explanations and fixes are fixed templates,
              and every citation was checked by the verifier.
            </Notice>
          )}

          <p>{d.incident_summary}</p>
          <p className="text-xs text-muted">
            Uncertainty <span className={clsx("font-medium", UNCERTAINTY_STYLE[d.uncertainty_level])}>{d.uncertainty_level}</span>
            {" · "}
            {result.selection.selected.length} of {result.selection.total_events} events used
            {" · "}
            {result.duration_ms.toFixed(0)} ms
          </p>

          {result.reliability && (
            <p className="text-xs text-muted" title={`Model ${result.reliability.model}; ${result.reliability.calibrated_on}`}>
              Estimated reliability{" "}
              <span className={clsx("font-medium", result.reliability.accepted ? "text-ok" : "text-danger")}>
                {result.reliability.probability.toFixed(2)}
              </span>{" "}
              (threshold {result.reliability.threshold.toFixed(2)}
              {result.reliability.risk_target != null && (
                <>
                  {" "}
                  for the workspace&apos;s{" "}
                  <a href="/settings" className="underline hover:text-fg">
                    {Math.round(result.reliability.risk_target * 100)}% risk target
                  </a>
                </>
              )}
              ). Calibrated on FailTrace-Lab data; not a guarantee for your environment.
            </p>
          )}

          {d.abstain && (
            <Notice tone="warn">
              {result.reliability && !result.reliability.accepted
                ? "FailTrace withheld its diagnosis: estimated reliability is below the threshold. The candidates below are for human investigation, not conclusions."
                : `FailTrace abstained: the evidence does not support a diagnosis${
                    result.verification.forced_abstain ? " after verification" : ""
                  }. See the missing evidence below.`}
            </Notice>
          )}

          <Section title="Hypotheses">
            <ol className="space-y-3">
              {d.root_cause_hypotheses.map((h, i) => {
                const meta = STATUS_META[(statusByCategory[h.category] as VerificationStatus) ?? "unverified"];
                const Icon = meta.icon;
                return (
                  <li key={h.category} className={clsx("rounded-md border p-3", i === 0 && !d.abstain ? "border-accent/50" : "border-border")}>
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="font-medium">
                        {i + 1}. {CATEGORY_LABELS[h.category] ?? h.category}
                      </span>
                      <span className="font-mono text-xs text-muted" title="Ranking score (uncalibrated)">
                        {h.score.toFixed(2)}
                      </span>
                    </div>
                    <p className={clsx("mt-1 flex items-center gap-1 text-xs", meta.className)}>
                      <Icon className="h-3.5 w-3.5" aria-hidden /> {meta.label}
                    </p>
                    <p className="mt-2 text-xs text-muted">{h.explanation}</p>
                    {h.supporting_evidence_ids.length > 0 && (
                      <div className="mt-2 flex flex-wrap items-center gap-1">
                        <span className="text-[11px] text-muted">Supports:</span>
                        {h.supporting_evidence_ids.map((id) => (
                          <EvidenceChip key={id} id={id} onSelect={onSelectEvidence} />
                        ))}
                      </div>
                    )}
                    {h.contradictory_evidence_ids.length > 0 && (
                      <div className="mt-1 flex flex-wrap items-center gap-1">
                        <span className="text-[11px] text-danger">Contradicts:</span>
                        {h.contradictory_evidence_ids.map((id) => (
                          <EvidenceChip key={id} id={id} onSelect={onSelectEvidence} tone="contra" />
                        ))}
                      </div>
                    )}
                  </li>
                );
              })}
            </ol>
            {d.root_cause_hypotheses.length === 0 && <p className="text-xs text-muted">No hypotheses matched.</p>}
          </Section>

          {d.failure_chain.length > 0 && (
            <Section title="Failure chain">
              <ul className="space-y-1 font-mono text-xs">
                {d.failure_chain.map((e) => (
                  <li key={`${e.source}-${e.target}-${e.relationship}`} className="flex items-center gap-1.5">
                    <EvidenceChip id={e.source} onSelect={onSelectEvidence} />
                    <span className={e.origin === "inferred" ? "text-warn" : "text-muted"}>
                      {e.origin === "inferred" ? "⇢" : "→"} {e.relationship.replace("_", " ")}
                    </span>
                    <EvidenceChip id={e.target} onSelect={onSelectEvidence} />
                    <span className={clsx("ml-auto text-[10px] uppercase", e.origin === "inferred" ? "text-warn" : "text-muted")}>
                      {e.origin}
                    </span>
                  </li>
                ))}
              </ul>
            </Section>
          )}

          {d.recommended_fixes.length > 0 && (
            <Section title="Suggested remediation">
              {d.recommended_fixes.map((f) => (
                <div key={f.template_key}>
                  <p className="font-medium">{f.title}</p>
                  <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs text-muted">
                    {f.steps.map((s) => (
                      <li key={s}>{s}</li>
                    ))}
                  </ul>
                </div>
              ))}
            </Section>
          )}

          {d.verification_steps.length > 0 && (
            <Section title="Verify before acting">
              <ul className="list-disc space-y-0.5 pl-4 text-xs text-muted">
                {d.verification_steps.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ul>
            </Section>
          )}

          {(d.missing_evidence.length > 0 || d.recommended_evidence_requests.length > 0) && (
            <Section title="Missing evidence">
              <ul className="list-disc space-y-0.5 pl-4 text-xs text-muted">
                {d.missing_evidence.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ul>
            </Section>
          )}

          {result.verification.issues.length > 0 && (
            <Section title="Verifier findings">
              <ul className="space-y-0.5 text-xs">
                {result.verification.issues.map((iss, i) => (
                  <li key={i} className={iss.severity === "error" ? "text-danger" : "text-warn"}>
                    {iss.message}
                    {iss.evidence_ids.length > 0 && ` (${iss.evidence_ids.join(", ")})`}
                  </li>
                ))}
              </ul>
            </Section>
          )}

          <Section title="Limitations">
            <ul className="list-disc space-y-0.5 pl-4 text-xs text-muted">
              {d.limitations.map((s) => (
                <li key={s}>{s}</li>
              ))}
              <li>Semantic evidence support was not checked; valid citations alone do not prove a hypothesis.</li>
            </ul>
          </Section>
        </>
      )}
    </div>
  );
}
