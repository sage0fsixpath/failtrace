"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileText, Upload, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { RequireAuth } from "@/components/require-auth";
import { Button, Card, ErrorText, Input, Notice } from "@/components/ui";
import { api } from "@/lib/api";
import type { UploadResult } from "@/lib/types";
import { useWorkspace } from "@/lib/use-workspace";

const ACCEPT = ".log,.txt,.out,.json,.jsonl,.ndjson,.csv,.yaml,.yml,.toml,.ini,.cfg,.conf,.env";

function NewInvestigation() {
  const { workspace } = useWorkspace();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [pasted, setPasted] = useState("");
  const [results, setResults] = useState<{ name: string; result?: UploadResult; error?: string }[]>([]);
  const router = useRouter();
  const qc = useQueryClient();

  const run = useMutation({
    mutationFn: async () => {
      if (!workspace) throw new Error("No workspace available");
      const incident = await api.createIncident(workspace.id, title.trim(), description.trim());
      const all = [...files];
      if (pasted.trim()) all.push(new File([pasted], "pasted-output.log", { type: "text/plain" }));
      const out: typeof results = [];
      for (const f of all) {
        try {
          out.push({ name: f.name, result: await api.uploadFile(incident.id, f) });
        } catch (e) {
          out.push({ name: f.name, error: e instanceof Error ? e.message : String(e) });
        }
      }
      setResults(out);
      return { incident, out };
    },
    onSuccess: ({ incident, out }) => {
      qc.invalidateQueries({ queryKey: ["incidents"] });
      if (out.every((r) => r.result)) router.push(`/investigations/${incident.id}`);
    },
  });

  const canSubmit = title.trim().length > 0 && (files.length > 0 || pasted.trim().length > 0) && !run.isPending;

  return (
    <div className="mx-auto w-full max-w-3xl px-6 py-10">
      <h1 className="text-2xl font-semibold tracking-tight">New investigation</h1>
      <p className="mt-1 text-sm text-muted">
        Upload logs, stack traces or configuration. Secrets are redacted before anything is stored.
      </p>

      <Card className="mt-6 space-y-5 p-5">
        <label className="block space-y-1 text-sm">
          <span>Title</span>
          <Input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} placeholder="Checkout API returning 503" />
        </label>
        <label className="block space-y-1 text-sm">
          <span>Description (optional)</span>
          <textarea
            value={description}
            maxLength={5000}
            onChange={(e) => setDescription(e.target.value)}
            rows={2}
            className="w-full rounded-md border border-border bg-bg px-3 py-1.5 text-sm focus:border-accent focus:outline-none"
          />
        </label>

        <div className="space-y-2 text-sm">
          <span>Evidence files</span>
          <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-md border border-dashed border-border bg-bg px-4 py-8 text-muted hover:border-accent">
            <Upload className="h-5 w-5" aria-hidden />
            <span>Choose files (max 10 MB each)</span>
            <input
              type="file"
              multiple
              accept={ACCEPT}
              className="sr-only"
              onChange={(e) => setFiles([...files, ...Array.from(e.target.files ?? [])])}
            />
          </label>
          {files.length > 0 && (
            <ul className="divide-y divide-border rounded-md border border-border">
              {files.map((f, i) => (
                <li key={`${f.name}-${i}`} className="flex items-center gap-2 px-3 py-1.5">
                  <FileText className="h-4 w-4 text-muted" aria-hidden />
                  <span className="flex-1 truncate font-mono text-xs">{f.name}</span>
                  <span className="text-xs text-muted">{(f.size / 1024).toFixed(1)} KB</span>
                  <button
                    type="button"
                    aria-label={`Remove ${f.name}`}
                    onClick={() => setFiles(files.filter((_, j) => j !== i))}
                    className="text-muted hover:text-fg"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <label className="block space-y-1 text-sm">
          <span>Or paste terminal output</span>
          <textarea
            value={pasted}
            onChange={(e) => setPasted(e.target.value)}
            rows={6}
            spellCheck={false}
            className="w-full rounded-md border border-border bg-bg px-3 py-2 font-mono text-xs focus:border-accent focus:outline-none"
          />
        </label>

        <ErrorText error={run.error} />
        <Button disabled={!canSubmit} onClick={() => run.mutate()}>
          {run.isPending ? "Uploading and parsing…" : "Create investigation"}
        </Button>
      </Card>

      {results.some((r) => r.error) && (
        <div className="mt-4 space-y-2">
          <Notice tone="warn">Some files were rejected. The incident was created with the files that were accepted.</Notice>
          {results.map((r) => (
            <p key={r.name} className="font-mono text-xs">
              {r.name}: {r.error ?? `${r.result?.events_created} events, ${r.result?.redaction.total} redactions`}
            </p>
          ))}
          {run.data && (
            <Button variant="secondary" onClick={() => router.push(`/investigations/${run.data.incident.id}`)}>
              Open incident
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

export default function NewInvestigationPage() {
  return (
    <RequireAuth>
      <NewInvestigation />
    </RequireAuth>
  );
}
