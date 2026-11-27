"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useState } from "react";

import { RequireAuth } from "@/components/require-auth";
import { Button, Card, ErrorText } from "@/components/ui";
import { api } from "@/lib/api";
import type { OperatingPoint } from "@/lib/types";
import { useWorkspace } from "@/lib/use-workspace";

const pct = (x: number) => `${Math.round(x * 1000) / 10}%`;

const DESCRIPTIONS: Record<string, string> = {
  "0.05": "Strictest. Answers least often; best when a wrong root cause is costly.",
  "0.1": "Default. The target FailTrace is calibrated and evaluated at.",
  "0.2": "Answers more incidents and accepts more wrong answers.",
  "0.3": "Most permissive. Many more answers, roughly one in three may be wrong.",
};

function Settings() {
  const { workspace, error: wsError } = useWorkspace();
  const qc = useQueryClient();
  const reliability = useQuery({
    queryKey: ["reliability", workspace?.id],
    queryFn: () => api.workspaceReliability(workspace!.id),
    enabled: Boolean(workspace),
  });
  const [choice, setChoice] = useState<number | null>(null);
  const save = useMutation({
    mutationFn: (target: number) => api.setRiskTarget(workspace!.id, target),
    onSuccess: (data) => {
      qc.setQueryData(["reliability", workspace?.id], data);
      setChoice(null);
    },
  });

  const data = reliability.data;
  const gate = data?.gates[0];
  const points = new Map<number, OperatingPoint>((gate?.operating_points ?? []).map((p) => [p.risk_target, p]));
  const selected = choice ?? data?.risk_target;
  const dirty = choice !== null && choice !== data?.risk_target;

  return (
    <div className="mx-auto w-full max-w-3xl px-6 py-10">
      <h1 className="text-2xl font-semibold tracking-tight">Workspace settings</h1>
      <p className="mt-1 text-sm text-muted">{workspace?.name ?? "…"}</p>
      <ErrorText error={wsError ?? reliability.error} />

      <Card className="mt-6 p-5">
        <h2 className="font-medium">Reliability risk target</h2>
        <p className="mt-1 text-sm text-muted">
          FailTrace withholds a diagnosis when its estimated reliability is too low. The risk target sets how
          many wrong answers you accept among the incidents it does answer. A lower target means fewer wrong
          answers and more withheld diagnoses. It applies to new investigations; existing ones keep the
          target they ran with.
        </p>

        {data && (
          <fieldset className="mt-4" disabled={!data.can_edit || save.isPending}>
            <legend className="sr-only">Risk target</legend>
            <div className="overflow-hidden rounded-md border border-border">
              <table className="w-full text-sm">
                <thead className="border-b border-border bg-surface-2 text-left text-xs uppercase tracking-wide text-muted">
                  <tr>
                    <th className="px-3 py-2 font-medium">Target</th>
                    <th className="px-3 py-2 font-medium">Answered (lab)</th>
                    <th className="px-3 py-2 font-medium">Wrong among answered (lab)</th>
                    <th className="px-3 py-2 font-medium">Threshold</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {data.allowed_risk_targets.map((t) => {
                    const p = points.get(t);
                    const active = selected === t;
                    return (
                      <tr
                        key={t}
                        className={clsx(active && "bg-accent/10", data.can_edit && "cursor-pointer hover:bg-surface-2")}
                        onClick={() => data.can_edit && setChoice(t)}
                      >
                        <td className="px-3 py-2.5">
                          <label className="flex items-start gap-2">
                            <input
                              type="radio"
                              name="risk-target"
                              className="mt-1"
                              checked={active}
                              onChange={() => setChoice(t)}
                            />
                            <span>
                              <span className="font-medium">{pct(t)}</span>
                              {t === data.risk_target && (
                                <span className="ml-2 rounded bg-surface-2 px-1.5 py-0.5 text-xs text-muted">current</span>
                              )}
                              <span className="block text-xs text-muted">{DESCRIPTIONS[String(t)]}</span>
                            </span>
                          </label>
                        </td>
                        <td className="px-3 py-2.5 tabular-nums">{p ? pct(p.coverage) : "—"}</td>
                        <td className="px-3 py-2.5 tabular-nums">
                          {p ? pct(p.selective_risk) : "—"}
                          {p && !p.feasible && <span className="ml-1 text-xs text-warn">(few answers)</span>}
                        </td>
                        <td className="px-3 py-2.5 tabular-nums text-muted">{p ? p.threshold.toFixed(2) : "—"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </fieldset>
        )}

        {data && (
          <p className="mt-3 text-xs text-muted">
            {data.note}
            {gate && (
              <>
                {" "}
                Gate: {gate.model}. {gate.calibrated_on}.
              </>
            )}
          </p>
        )}
        {data && !gate && (
          <p className="mt-3 text-sm text-warn">The configured backend has no calibrated gate, so it is not gated.</p>
        )}

        <div className="mt-4 flex items-center gap-3">
          {data?.can_edit ? (
            <>
              <Button disabled={!dirty || save.isPending} onClick={() => selected != null && save.mutate(selected)}>
                {save.isPending ? "Saving…" : "Save"}
              </Button>
              {dirty && (
                <Button variant="ghost" onClick={() => setChoice(null)}>
                  Cancel
                </Button>
              )}
              {save.isSuccess && !dirty && <span className="text-sm text-ok">Saved. The change is recorded in the audit log.</span>}
            </>
          ) : (
            data && <p className="text-sm text-muted">Only workspace owners and admins can change this.</p>
          )}
        </div>
        <ErrorText error={save.error} />
      </Card>
    </div>
  );
}

export default function SettingsPage() {
  return (
    <RequireAuth>
      <Settings />
    </RequireAuth>
  );
}
