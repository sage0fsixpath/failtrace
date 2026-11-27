"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { ChevronLeft, ChevronRight, FlaskConical, History, Pause, Play } from "lucide-react";
import { useEffect, useState } from "react";

import { Button, ErrorText, Notice } from "@/components/ui";
import { api } from "@/lib/api";
import type { ReplayResult, Study, StressResult } from "@/lib/types";

import { CATEGORY_LABELS, IN_PROGRESS } from "./diagnosis-panel";

const label = (c: string | null | undefined) => (c ? (CATEGORY_LABELS[c] ?? c) : "No diagnosis (abstained or withheld)");
const pct = (x: number | null | undefined) => (x == null ? "—" : `${Math.round(x * 100)}%`);

function useStudy<R>(key: string, id: string, fetcher: () => Promise<Study<R> | null>) {
  return useQuery({
    queryKey: [key, id],
    queryFn: fetcher,
    refetchInterval: (q) => (q.state.data && IN_PROGRESS[q.state.data.state] ? 2000 : false),
  });
}

function KeyChips({ keys, onSelect, max = 12 }: { keys: string[]; onSelect: (k: string) => void; max?: number }) {
  if (!keys.length) return <span className="text-muted">none</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {keys.slice(0, max).map((k) => (
        <button
          key={k}
          type="button"
          onClick={() => onSelect(k)}
          className="rounded border border-border px-1.5 py-0.5 font-mono text-[11px] hover:border-accent hover:text-accent"
        >
          {k}
        </button>
      ))}
      {keys.length > max && <span className="text-muted">+{keys.length - max} more</span>}
    </span>
  );
}

function StudyHeader({ icon: Icon, title, what, children }: { icon: typeof History; title: string; what: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="max-w-xl">
        <h2 className="flex items-center gap-2 text-sm font-semibold">
          <Icon className="h-4 w-4 text-accent" aria-hidden /> {title}
        </h2>
        <p className="mt-1 text-xs text-muted">{what}</p>
      </div>
      <div className="flex gap-2">{children}</div>
    </div>
  );
}

function StudyState({ study, error, noun }: { study: Study<unknown> | null | undefined; error: unknown; noun: string }) {
  return (
    <>
      <ErrorText error={error} />
      {study && IN_PROGRESS[study.state] && (
        <Notice>
          {IN_PROGRESS[study.state]} With the fine-tuned model each step takes about 10 seconds; this view updates when
          the {noun} finishes.
        </Notice>
      )}
      {study?.state === "failed" && <Notice tone="warn">The {noun} failed: {study.error}</Notice>}
    </>
  );
}

export function ReplayView({ incidentId, onSelectEvidence }: { incidentId: string; onSelectEvidence: (k: string) => void }) {
  const qc = useQueryClient();
  const study = useStudy("replay", incidentId, () => api.latestReplay(incidentId));
  const run = useMutation({
    mutationFn: () => api.startReplay(incidentId),
    onSuccess: (s) => qc.setQueryData(["replay", incidentId], s),
  });
  const r = study.data?.result as ReplayResult | null | undefined;
  const steps = r?.steps ?? [];
  const last = Math.max(0, steps.length - 1);
  // The chosen step belongs to one replay; a new replay starts at its final step.
  const [sel, setSel] = useState<{ id?: string; pos: number }>({ pos: 0 });
  const pos = sel.id === study.data?.id ? Math.min(sel.pos, last) : last;
  const setPos = (p: number) => setSel({ id: study.data?.id, pos: p });
  const [playing, setPlaying] = useState(false);
  const busy = run.isPending || (study.data != null && IN_PROGRESS[study.data.state] !== undefined);

  useEffect(() => {
    if (!playing) return;
    const t = setTimeout(() => {
      if (pos >= last) setPlaying(false);
      else setSel({ id: study.data?.id, pos: pos + 1 });
    }, 1200);
    return () => clearTimeout(t);
  }, [playing, pos, last, study.data?.id]);

  const step = steps[pos];
  const onset = r?.onset ? Date.parse(r.onset) : null;
  const since = (iso: string | null) =>
    iso && onset != null ? `${((Date.parse(iso) - onset) / 1000).toFixed(1)} s after onset` : "all evidence";
  const revisionSteps = new Set(r?.metrics.revisions.map((x) => x.step));

  return (
    <div className="space-y-4 p-4 text-sm">
      <StudyHeader
        icon={History}
        title="Diagnostic time machine"
        what="Re-runs the diagnosis at each point where new evidence became available, using only what had arrived by then. It shows when the incident first became diagnosable and whether earlier answers were premature."
      >
        <Button variant={study.data ? "secondary" : "primary"} disabled={busy} onClick={() => run.mutate()}>
          <Play className="h-3.5 w-3.5" aria-hidden /> {busy ? "Replaying…" : study.data ? "Replay again" : "Replay incident"}
        </Button>
      </StudyHeader>
      <StudyState study={study.data} error={run.error ?? study.error} noun="replay" />
      {!study.isLoading && !study.data && <Notice>No replay yet.</Notice>}

      {r && steps.length > 0 && step && (
        <>
          {r.assumptions.map((a) => (
            <Notice key={a} tone="warn">{a}</Notice>
          ))}

          <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-4">
            <div>
              <dt className="text-muted">Final diagnosis</dt>
              <dd className="font-medium">{label(r.metrics.final_diagnosis)}</dd>
            </div>
            <div>
              <dt className="text-muted">Stable from</dt>
              <dd className="font-medium">
                {r.metrics.stable_from ? `step ${r.metrics.stable_from.step + 1} (${since(r.metrics.stable_from.cutoff)})` : "—"}
              </dd>
            </div>
            <div>
              <dt className="text-muted">Revisions</dt>
              <dd className="font-medium">{r.metrics.revision_count}</dd>
            </div>
            <div>
              <dt className="text-muted">Premature answers</dt>
              <dd className={clsx("font-medium", r.metrics.premature_steps.length && "text-warn")}>
                {r.metrics.premature_steps.length} of {steps.length - r.metrics.abstained_steps.length} given
              </dd>
            </div>
          </dl>

          {/* Timeline with evidence-arrival, revision and earliest-stable markers */}
          <div>
            <div className="relative flex items-center gap-1 py-3" role="list" aria-label="Replay checkpoints">
              <div className="absolute inset-x-0 top-1/2 h-px bg-border" aria-hidden />
              {steps.map((s, i) => (
                <button
                  key={s.sequence}
                  type="button"
                  role="listitem"
                  onClick={() => setPos(i)}
                  title={`Step ${i + 1}: ${label(s.diagnosis)} · ${since(s.cutoff)} · ${s.arrived.length} new events`}
                  className={clsx(
                    "relative z-10 flex h-7 flex-1 items-center justify-center rounded border text-[11px] font-medium",
                    i === pos ? "border-accent ring-2 ring-accent/40" : "border-border",
                    s.diagnosis ? "bg-accent/15" : "bg-surface text-muted",
                    revisionSteps.has(i) && "border-warn",
                  )}
                >
                  {i + 1}
                  {r.metrics.stable_from?.step === i && <span className="absolute -top-2 text-[9px] text-ok">stable</span>}
                  {revisionSteps.has(i) && <span className="absolute -bottom-3 text-[9px] text-warn">revised</span>}
                </button>
              ))}
            </div>
            <div className="mt-3 flex items-center gap-2">
              <Button variant="secondary" aria-label="Previous step" disabled={pos === 0} onClick={() => setPos(pos - 1)}>
                <ChevronLeft className="h-3.5 w-3.5" aria-hidden />
              </Button>
              <Button variant="secondary" aria-label={playing ? "Pause" : "Play"} onClick={() => {
                if (!playing && pos === steps.length - 1) setPos(0);
                setPlaying(!playing);
              }}>
                {playing ? <Pause className="h-3.5 w-3.5" aria-hidden /> : <Play className="h-3.5 w-3.5" aria-hidden />}
              </Button>
              <Button variant="secondary" aria-label="Next step" disabled={pos === steps.length - 1} onClick={() => setPos(pos + 1)}>
                <ChevronRight className="h-3.5 w-3.5" aria-hidden />
              </Button>
              <input
                type="range"
                min={0}
                max={steps.length - 1}
                value={pos}
                onChange={(e) => setPos(Number(e.target.value))}
                aria-label="Replay position"
                className="flex-1 accent-[var(--color-accent)]"
              />
            </div>
          </div>

          <section className="space-y-2 rounded border border-border p-3">
            <p className="text-xs text-muted">
              Step {pos + 1} of {steps.length} · {since(step.cutoff)} · {step.visible} events available
            </p>
            <p className="font-medium">
              {label(step.diagnosis)}
              {step.diagnosis && r.metrics.final_diagnosis && step.diagnosis !== r.metrics.final_diagnosis && (
                <span className="ml-2 text-xs text-warn">differs from the final diagnosis</span>
              )}
            </p>
            {step.reliability != null && (
              <p className="text-xs text-muted">
                Estimated reliability {step.reliability.toFixed(2)} ({step.accepted ? "passed" : "below"} the gate)
              </p>
            )}
            {step.hypotheses && step.hypotheses.length > 0 && (
              <ol className="list-decimal space-y-0.5 pl-5 text-xs">
                {step.hypotheses.map((h) => (
                  <li key={h.category}>
                    {label(h.category)} <span className="text-muted">· score {h.score.toFixed(2)} · {h.status.replaceAll("_", " ")}</span>
                  </li>
                ))}
              </ol>
            )}
            <div className="text-xs">
              <span className="text-muted">Cited: </span>
              <KeyChips keys={step.cited} onSelect={onSelectEvidence} />
            </div>
            <div className="text-xs">
              <span className="text-muted">Arrived since the previous step: </span>
              <KeyChips keys={step.arrived} onSelect={onSelectEvidence} />
            </div>
          </section>
          <p className="text-xs text-muted">
            {r.is_baseline ? "Rule-based baseline" : "FailTrace-SLM"} ({r.model_version}) · {steps.length} checkpoints ·{" "}
            {(r.duration_ms / 1000).toFixed(1)} s · onset = {r.onset_definition}
          </p>
        </>
      )}
    </div>
  );
}

export function StressView({ incidentId, onSelectEvidence }: { incidentId: string; onSelectEvidence: (k: string) => void }) {
  const qc = useQueryClient();
  const study = useStudy("stress", incidentId, () => api.latestStress(incidentId));
  const run = useMutation({
    mutationFn: (extended: boolean) => api.startStress(incidentId, extended),
    onSuccess: (s) => qc.setQueryData(["stress", incidentId], s),
  });
  const r = study.data?.result as StressResult | null | undefined;
  const busy = run.isPending || (study.data != null && IN_PROGRESS[study.data.state] !== undefined);

  return (
    <div className="space-y-4 p-4 text-sm">
      <StudyHeader
        icon={FlaskConical}
        title="Diagnostic stress test"
        what="Re-diagnoses the incident after changes that should not matter: shifted timestamps, replaced request ids, unrelated warnings. A stable diagnosis is consistent, which is not the same as correct."
      >
        <Button variant={study.data ? "secondary" : "primary"} disabled={busy} onClick={() => run.mutate(false)}>
          <Play className="h-3.5 w-3.5" aria-hidden /> {busy ? "Testing…" : "Quick test (3)"}
        </Button>
        <Button variant="secondary" disabled={busy} onClick={() => run.mutate(true)}>
          Extended (8)
        </Button>
      </StudyHeader>
      <StudyState study={study.data} error={run.error ?? study.error} noun="stress test" />
      {!study.isLoading && !study.data && <Notice>No stress test yet.</Notice>}

      {r && (
        <>
          <div className="flex flex-wrap items-baseline gap-x-6 gap-y-1">
            <p>
              <span className="text-xs text-muted">Stability index (RCSI) </span>
              <span className={clsx("text-2xl font-semibold", r.is_unstable ? "text-danger" : "text-ok")}>
                {r.rcsi == null ? "—" : pct(r.rcsi)}
              </span>
              <span className="ml-1 text-xs text-muted">of {r.valid_trials} valid transformations agreed</span>
            </p>
            <p className="text-xs text-muted">Original diagnosis: <span className="text-fg">{label(r.original.label === "abstain" ? null : r.original.label)}</span></p>
          </div>
          {r.note && <Notice>{r.note}</Notice>}
          {r.is_unstable && (
            <Notice tone="warn">
              Unstable diagnosis. Treat it as unverified: compare the competing hypotheses, collect the evidence suggested under
              “Evidence to collect”, and have a person confirm before acting.
            </Notice>
          )}
          {r.warnings?.map((w) => (
            <Notice key={w} tone="warn">{w}</Notice>
          ))}

          {r.trials && r.trials.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="text-left uppercase tracking-wide text-muted">
                  <tr className="border-b border-border">
                    <th className="py-1.5 pr-3 font-medium">Transformation</th>
                    <th className="py-1.5 pr-3 font-medium">Diagnosis</th>
                    <th className="py-1.5 pr-3 font-medium">Evidence overlap</th>
                    <th className="py-1.5 pr-3 font-medium">Graph edges</th>
                    <th className="py-1.5 pr-3 font-medium">Same fix</th>
                  </tr>
                </thead>
                <tbody>
                  {r.trials.map((t) => (
                    <tr key={t.transformation} className="border-b border-border/60 align-top">
                      <td className="py-1.5 pr-3">
                        <span className="font-mono">{t.transformation}</span>
                        <p className="text-muted">{t.note}</p>
                      </td>
                      <td className={clsx("py-1.5 pr-3", t.agrees ? "text-ok" : "text-danger")}>
                        {t.agrees ? "unchanged" : label(t.label === "abstain" ? null : t.label)}
                        {t.cited_injected_events.length > 0 && (
                          <div className="mt-1 text-danger">
                            cites injected: <KeyChips keys={t.cited_injected_events} onSelect={onSelectEvidence} />
                          </div>
                        )}
                      </td>
                      <td className="py-1.5 pr-3">{pct(t.evidence_jaccard)}</td>
                      <td className="py-1.5 pr-3">{pct(t.graph_edge_f1)}</td>
                      <td className="py-1.5 pr-3">{t.same_remediation ? "yes" : "no"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {r.rcsi != null && (
            <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-5">
              {(
                [
                  ["Evidence", r.evidence_stability],
                  ["Graph", r.graph_stability],
                  ["Remediation", r.remediation_stability],
                  ["Ranking (top 3)", r.ranking_stability],
                  ["Abstention", r.abstention_stability],
                ] as const
              ).map(([k, v]) => (
                <div key={k}>
                  <dt className="text-muted">{k} stability</dt>
                  <dd className="font-medium">{pct(v)}</dd>
                </div>
              ))}
            </dl>
          )}
          {r.not_applicable && r.not_applicable.length > 0 && (
            <p className="text-xs text-muted">
              Not applicable here (excluded from the score):{" "}
              {r.not_applicable.map((n) => `${n.transformation} (${n.note})`).join("; ")}
            </p>
          )}
          <details className="text-xs">
            <summary className="cursor-pointer text-muted">What each transformation does and guarantees</summary>
            <ul className="mt-2 space-y-2">
              {r.transformations.map((t) => (
                <li key={t.name}>
                  <span className="font-mono">{t.name}</span>: {t.description}
                  <br />
                  <span className="text-muted">Keeps: {t.invariants} Precondition: {t.preconditions} Can fail when: {t.failure_cases}</span>
                </li>
              ))}
            </ul>
          </details>
          <p className="text-xs text-muted">
            {r.is_baseline ? "Rule-based baseline" : "FailTrace-SLM"} ({r.model_version}) · seed {r.seed} ·{" "}
            {(r.duration_ms / 1000).toFixed(1)} s
          </p>
        </>
      )}
    </div>
  );
}
