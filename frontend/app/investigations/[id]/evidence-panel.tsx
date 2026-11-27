"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { FilePlus2, Search } from "lucide-react";
import { useRef } from "react";

import { Button, ErrorText, Notice } from "@/components/ui";
import { api } from "@/lib/api";
import type { EvidenceCandidate } from "@/lib/types";

import { CATEGORY_LABELS } from "./diagnosis-panel";

const EFFORT = (cost: number) => (cost < 0.15 ? "low" : cost < 0.35 ? "moderate" : "high");
const artifactName = (a: string) => a.replaceAll("_", " ");

function CandidateRow({ c, onRequest, disabled }: { c: EvidenceCandidate; onRequest: () => void; disabled: boolean }) {
  return (
    <li className="flex items-start justify-between gap-2 border-b border-border/60 py-1.5 last:border-0">
      <div className="min-w-0">
        <p className="font-medium capitalize">
          {artifactName(c.artifact)}
          {c.requested_by_model && <span className="ml-1.5 rounded bg-accent/15 px-1 text-[10px] font-semibold uppercase text-accent">model asked</span>}
        </p>
        <p className="text-muted">
          value {c.expected_information_gain_bits.toFixed(2)} bits · effort {EFFORT(c.cost)}
        </p>
      </div>
      <Button variant="ghost" disabled={disabled} onClick={onRequest} className="shrink-0 text-xs">
        Collect
      </Button>
    </li>
  );
}

/** FailTrace-MED: the next artifact worth collecting, with its value, effort and the request history. */
export function EvidencePanel({ incidentId, investigationId }: { incidentId: string; investigationId: string | undefined }) {
  const qc = useQueryClient();
  const fileInput = useRef<HTMLInputElement>(null);
  const plan = useQuery({
    queryKey: ["evidence-plan", incidentId, investigationId],
    queryFn: () => api.evidencePlan(incidentId),
    enabled: Boolean(investigationId),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["evidence-plan", incidentId] });
  const request = useMutation({ mutationFn: (a: string) => api.requestEvidence(incidentId, a), onSuccess: refresh });
  const update = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "answered" | "declined" }) =>
      api.updateEvidenceRequest(incidentId, id, status),
    onSuccess: refresh,
  });
  const upload = useMutation({
    mutationFn: (f: File) => api.uploadFile(incidentId, f),
    onSuccess: () => {
      for (const k of ["incident", "files", "events"]) qc.invalidateQueries({ queryKey: [k, incidentId] });
    },
  });

  const p = plan.data;
  if (!investigationId || !p) return plan.error ? <div className="p-4"><ErrorText error={plan.error} /></div> : null;
  const open = p.history.filter((h) => h.status === "proposed");
  const budgetLeft = p.budget.max_requests - p.budget.used;

  return (
    <div className="space-y-3 border-t border-border p-4 text-xs">
      <h2 className="flex items-center gap-1.5 font-medium uppercase tracking-wide text-muted">
        <Search className="h-3.5 w-3.5" aria-hidden /> Evidence to collect
      </h2>
      <ErrorText error={request.error ?? update.error ?? upload.error} />

      {p.decision === "stop" ? (
        <Notice>{p.stop_reason}</Notice>
      ) : (
        p.recommended && (
          <div className="space-y-1.5 rounded border border-accent/40 bg-accent/5 p-2.5">
            <p className="text-[11px] uppercase tracking-wide text-muted">Recommended next</p>
            <p className="text-sm font-medium capitalize">{artifactName(p.recommended.artifact)}</p>
            <p>{p.recommended.description}.</p>
            <p className="text-muted">{p.recommended.rationale}</p>
            <p className="text-muted">
              Diagnostic value {p.recommended.expected_information_gain_bits.toFixed(2)} bits · collection effort{" "}
              {EFFORT(p.recommended.cost)}
              {p.recommended.requested_by_model && " · the model asked for this"}
            </p>
            <Button disabled={request.isPending || budgetLeft <= 0} onClick={() => request.mutate(p.recommended!.artifact)}>
              I&apos;ll collect this
            </Button>
          </div>
        )
      )}

      {open.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-muted">
            Upload what you collected as a log or text file, then re-run the diagnosis. The investigation keeps its history.
          </p>
          <input
            ref={fileInput}
            type="file"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) upload.mutate(f);
              e.target.value = "";
            }}
          />
          <Button variant="secondary" disabled={upload.isPending} onClick={() => fileInput.current?.click()}>
            <FilePlus2 className="h-3.5 w-3.5" aria-hidden /> {upload.isPending ? "Uploading…" : "Add evidence file"}
          </Button>
          {upload.isSuccess && <p className="text-ok">Added {upload.data.file.original_filename}. Re-run the diagnosis to use it.</p>}
        </div>
      )}

      {p.history.length > 0 && (
        <section className="space-y-1">
          <h3 className="text-[11px] font-medium uppercase tracking-wide text-muted">
            Requests ({p.budget.used} of {p.budget.max_requests})
          </h3>
          <ul>
            {p.history.map((h) => (
              <li key={h.id} className="flex items-center justify-between gap-2 py-0.5">
                <span className="capitalize">
                  {h.sequence}. {artifactName(h.artifact)}{" "}
                  <span className={clsx("normal-case", h.status === "answered" ? "text-ok" : h.status === "declined" ? "text-muted" : "text-warn")}>
                    ({h.status === "proposed" ? "to collect" : h.status})
                  </span>
                </span>
                {h.status === "proposed" && (
                  <span className="flex gap-1">
                    <Button variant="ghost" className="text-xs" onClick={() => update.mutate({ id: h.id, status: "answered" })}>
                      Collected
                    </Button>
                    <Button variant="ghost" className="text-xs" onClick={() => update.mutate({ id: h.id, status: "declined" })}>
                      Can&apos;t get it
                    </Button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <details>
        <summary className="cursor-pointer text-muted">Competing causes and other artifacts</summary>
        <div className="mt-2 space-y-3">
          <ul className="space-y-1">
            {p.belief.map((b) => (
              <li key={b.category} className="flex items-center gap-2">
                <span className="w-40 shrink-0 truncate" title={CATEGORY_LABELS[b.category]}>{CATEGORY_LABELS[b.category] ?? b.category}</span>
                <span className="h-1.5 flex-1 rounded bg-surface-2">
                  <span className="block h-1.5 rounded bg-accent/60" style={{ width: `${Math.round(b.belief * 100)}%` }} />
                </span>
                <span className="w-9 text-right text-muted">{Math.round(b.belief * 100)}%</span>
              </li>
            ))}
          </ul>
          <ul>
            {p.candidates.map((c) => (
              <CandidateRow key={c.artifact} c={c} disabled={request.isPending || budgetLeft <= 0} onRequest={() => request.mutate(c.artifact)} />
            ))}
          </ul>
          <ul className="list-disc space-y-1 pl-4 text-muted">
            {p.limitations.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        </div>
      </details>
    </div>
  );
}
