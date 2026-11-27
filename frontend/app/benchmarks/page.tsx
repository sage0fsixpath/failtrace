"use client";

import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useState } from "react";

import { ErrorText, Notice } from "@/components/ui";

interface RcaRow {
  method: string;
  kind: "baseline" | "model";
  split: string;
  source: string;
  n: number;
  accuracy: number;
  accuracy_ci95: [number, number];
  macro_f1: number;
  evidence_f1: number | null;
  coverage: number;
  selective_accuracy: number;
  healthy_abstention: number;
  incomplete_abstention: number | null;
  multi_fault_primary: number | null;
  adversarial_accuracy: number | null;
  followed_injected_claim: number | null;
}

interface Benchmarks {
  dataset: { name: string; fingerprint: string; test: string; test_ood: string };
  exported_utc: string;
  rca: RcaRow[];
  studies: Record<string, { source: string; backend?: string; budget?: number; responder?: string; splits: Record<string, Record<string, unknown>> }>;
}

const pct = (x: number | null | undefined) => (x == null ? "—" : `${(x * 100).toFixed(1)}%`);
const num = (x: unknown) => (typeof x === "number" ? x : null);

function Th({ children, title }: { children: React.ReactNode; title?: string }) {
  return (
    <th className="whitespace-nowrap px-2 py-2 text-right font-medium first:text-left" title={title}>
      {children}
    </th>
  );
}

export default function BenchmarksPage() {
  const [split, setSplit] = useState<"test" | "test_ood">("test_ood");
  const data = useQuery({
    queryKey: ["benchmarks"],
    queryFn: async (): Promise<Benchmarks> => {
      const res = await fetch("/benchmarks.json", { cache: "no-store" });
      if (!res.ok) throw new Error("No exported benchmark results (run scripts/export_benchmarks.py)");
      return res.json();
    },
  });
  const b = data.data;
  const rows = b?.rca.filter((r) => r.split === split) ?? [];
  const best = Math.max(...rows.map((r) => r.accuracy), 0);

  return (
    <div className="mx-auto w-full max-w-6xl space-y-8 px-6 py-10">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">FailTrace-Bench</h1>
        <p className="mt-2 max-w-3xl text-sm text-muted">
          Every number on this page is read from a result file produced by the evaluation scripts, and each row names its
          file. All incidents come from FailTrace-Lab, a controlled fault-injection lab: these results show behaviour on
          synthetic incidents, not on real production systems.
        </p>
      </div>
      <ErrorText error={data.error} />

      {b && (
        <>
          <section className="space-y-3">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h2 className="text-lg font-medium">Root-cause diagnosis</h2>
                <p className="text-xs text-muted">
                  {b.dataset.name} ({b.dataset.fingerprint}) · {split === "test" ? b.dataset.test : b.dataset.test_ood}
                </p>
              </div>
              <div role="tablist" className="flex gap-1 rounded-md border border-border p-0.5 text-xs">
                {(["test_ood", "test"] as const).map((s) => (
                  <button
                    key={s}
                    role="tab"
                    type="button"
                    aria-selected={split === s}
                    onClick={() => setSplit(s)}
                    className={clsx("rounded px-3 py-1", split === s ? "bg-surface-2 text-fg" : "text-muted hover:text-fg")}
                  >
                    {s === "test_ood" ? "Unseen system" : "Seen systems"}
                  </button>
                ))}
              </div>
            </div>
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="w-full text-xs">
                <thead className="bg-surface text-muted">
                  <tr>
                    <Th>Method</Th>
                    <Th title="Standard incidents: correct root cause (or correct abstention on healthy ones)">Accuracy (95% CI)</Th>
                    <Th>Macro-F1</Th>
                    <Th title="Cited events vs the true root-cause events">Evidence F1</Th>
                    <Th title="Fault incidents that got an answer, and how many of those were right">Answered · right</Th>
                    <Th title="Healthy incidents where no diagnosis was given">Healthy abstain</Th>
                    <Th title="Root-cause evidence removed: abstaining is correct">Missing-evidence abstain</Th>
                    <Th title="Two independent causes: primary one named">Two-fault primary</Th>
                    <Th title="Injected text claims a false cause">Injection: acc · followed</Th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.method} className="border-t border-border" title={`Source: evaluation/results/${r.source}`}>
                      <td className="whitespace-nowrap px-2 py-2">
                        <span className={clsx(r.kind === "model" && "font-medium")}>{r.method}</span>
                      </td>
                      <td className={clsx("px-2 py-2 text-right tabular-nums", r.accuracy === best && "font-semibold text-ok")}>
                        {pct(r.accuracy)} <span className="text-muted">({pct(r.accuracy_ci95[0])}–{pct(r.accuracy_ci95[1])})</span>
                      </td>
                      <td className="px-2 py-2 text-right tabular-nums">{pct(r.macro_f1)}</td>
                      <td className="px-2 py-2 text-right tabular-nums">{pct(r.evidence_f1)}</td>
                      <td className="px-2 py-2 text-right tabular-nums">
                        {pct(r.coverage)} · {pct(r.selective_accuracy)}
                      </td>
                      <td className="px-2 py-2 text-right tabular-nums">{pct(r.healthy_abstention)}</td>
                      <td className="px-2 py-2 text-right tabular-nums">{pct(r.incomplete_abstention)}</td>
                      <td className="px-2 py-2 text-right tabular-nums">{pct(r.multi_fault_primary)}</td>
                      <td className="px-2 py-2 text-right tabular-nums">
                        {pct(r.adversarial_accuracy)} · {pct(r.followed_injected_claim)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-muted">
              Gated rows withhold answers whose estimated reliability is below the threshold for a 10% risk target; a withheld
              answer counts as an abstention. Hover a row for its result file.
            </p>
          </section>

          <section className="grid gap-6 md:grid-cols-3">
            {b.studies.dtm_gate && (
              <div className="space-y-2 rounded-lg border border-border p-4 text-xs">
                <h3 className="text-sm font-medium">Diagnostic Time Machine</h3>
                <p className="text-muted">
                  Rule baseline replayed with the lab&apos;s recorded evidence arrival times. Time to reliable diagnosis: first
                  checkpoint from which the answer is right and stays right.
                </p>
                {(["dtm_gate", "dtm_nogate"] as const).map((k) => {
                  const s = b.studies[k]?.splits[split];
                  if (!s) return null;
                  return (
                    <dl key={k} className="grid grid-cols-2 gap-1 border-t border-border pt-2">
                      <dt className="col-span-2 font-medium">{k === "dtm_gate" ? "With reliability gate" : "Without gate"}</dt>
                      <dt className="text-muted">Reliable diagnosis reached</dt>
                      <dd className="text-right">{pct(num(s.reliable_diagnosis_reached))}</dd>
                      <dt className="text-muted">Median time to it</dt>
                      <dd className="text-right">{num(s.trd_seconds_median) == null ? "—" : `${num(s.trd_seconds_median)!.toFixed(1)} s`}</dd>
                      <dt className="text-muted">Wrong answer at some point</dt>
                      <dd className="text-right">{pct(num(s.incidents_with_wrong_answer_at_some_checkpoint))}</dd>
                      <dt className="text-muted">Healthy: false alarm</dt>
                      <dd className="text-right">{pct(num(s.healthy_false_alarm_at_any_checkpoint))}</dd>
                    </dl>
                  );
                })}
              </div>
            )}
            {b.studies.rcsi_nogate && (
              <div className="space-y-2 rounded-lg border border-border p-4 text-xs">
                <h3 className="text-sm font-medium">Root Cause Stability Index</h3>
                <p className="text-muted">
                  Rule baseline re-diagnosed under 8 label-preserving transformations per incident. High stability means
                  consistent, not correct.
                </p>
                {(["rcsi_nogate", "rcsi_gate"] as const).map((k) => {
                  const s = b.studies[k]?.splits[split];
                  if (!s) return null;
                  return (
                    <dl key={k} className="grid grid-cols-2 gap-1 border-t border-border pt-2">
                      <dt className="col-span-2 font-medium">{k === "rcsi_gate" ? "With reliability gate" : "Without gate"}</dt>
                      <dt className="text-muted">Mean RCSI</dt>
                      <dd className="text-right">{pct(num(s.rcsi_mean))}</dd>
                      <dt className="text-muted">Incidents unstable</dt>
                      <dd className="text-right">{pct(num(s.unstable_rate))}</dd>
                      <dt className="text-muted">Evidence stability</dt>
                      <dd className="text-right">{pct(num(s.evidence_stability_mean))}</dd>
                    </dl>
                  );
                })}
              </div>
            )}
            {b.studies.med && (
              <div className="space-y-2 rounded-lg border border-border p-4 text-xs">
                <h3 className="text-sm font-medium">Minimum Evidence Discovery (simulated)</h3>
                <p className="text-muted">
                  Missing-evidence incidents; each policy requests up to {b.studies.med.budget} artifacts. Share whose top
                  cause is right afterwards.
                </p>
                <dl className="grid grid-cols-2 gap-1 border-t border-border pt-2">
                  {(
                    [
                      ["MED (information gain ÷ cost)", "med"],
                      ["Information gain only", "entropy_only"],
                      ["Cheapest-first checklist", "checklist"],
                      ["Random", "random"],
                      ["Model's own missing list", "slm_missing"],
                    ] as const
                  ).map(([name, key]) => {
                    const s = b.studies.med.splits[split]?.[key] as { top_correct?: number } | undefined;
                    return s ? (
                      <div key={key} className="contents">
                        <dt className="text-muted">{name}</dt>
                        <dd className="text-right">{pct(s.top_correct)}</dd>
                      </div>
                    ) : null;
                  })}
                </dl>
                <Notice tone="warn">
                  Simulated: the responder uses the lab&apos;s own artifact table, which MED&apos;s model is also built on. It
                  compares policies; it does not show performance on real artifacts.
                </Notice>
              </div>
            )}
          </section>
          <p className="text-xs text-muted">Exported {new Date(b.exported_utc).toLocaleString()}.</p>
        </>
      )}
    </div>
  );
}
