"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { FileText, Search, Trash2 } from "lucide-react";
import { useParams, useRouter } from "next/navigation";
import { useMemo, useState } from "react";

import { Button, ErrorText, Input, SeverityBadge } from "@/components/ui";
import { api } from "@/lib/api";
import type { LogEvent } from "@/lib/types";

import { CausalGraphView } from "./causal-graph";
import { DiagnosisPanel, IN_PROGRESS } from "./diagnosis-panel";
import { EvidencePanel } from "./evidence-panel";
import { FailureMapView } from "./failure-map";
import { ReplayView, StressView } from "./studies";

const TAB_LABELS = {
  events: "Events",
  map: "Failure map",
  graph: "Causal graph",
  replay: "Replay",
  stress: "Stress test",
} as const;
const SEVERITIES = ["", "CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"];
const CONTEXT_LINES = 6;

function SourceViewer({ incidentId, event, filename }: { incidentId: string; event: LogEvent; filename?: string }) {
  const start = Math.max(1, event.line_start - CONTEXT_LINES);
  const end = event.line_end + CONTEXT_LINES;
  const lines = useQuery({
    queryKey: ["lines", event.file_id, start, end],
    queryFn: () => api.fileLines(incidentId, event.file_id, start, end),
  });
  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-border px-3 py-2 text-xs text-muted">
        <span className="font-mono text-fg">{event.event_key}</span> · {filename ?? "file"} · lines {event.line_start}
        {event.line_end !== event.line_start && `–${event.line_end}`}
        {event.occurrence_count > 1 && ` · ×${event.occurrence_count}`}
      </div>
      <ErrorText error={lines.error} />
      <pre className="flex-1 overflow-auto py-2 font-mono text-xs leading-5">
        {lines.data?.lines.map((text, i) => {
          const no = lines.data.start + i;
          const hit = no >= event.line_start && no <= event.line_end;
          return (
            <div
              key={no}
              ref={no === event.line_start ? (el) => el?.scrollIntoView({ block: "center" }) : undefined}
              className={clsx("flex px-3", hit && "bg-accent/10")}
            >
              <span className="w-10 shrink-0 select-none pr-3 text-right text-muted">{no}</span>
              <span className="whitespace-pre-wrap break-all">{text}</span>
            </div>
          );
        })}
      </pre>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 border-t border-border px-3 py-2 text-xs">
        {(
          [
            ["Service", event.service],
            ["Error class", event.error_class],
            ["Error code", event.error_code],
            ["Request", event.request_id],
            ["Trace", event.trace_id],
            ["Template", event.template],
          ] as const
        ).map(([k, v]) =>
          v ? (
            <div key={k} className="contents">
              <dt className="text-muted">{k}</dt>
              <dd className="truncate font-mono" title={v}>
                {v}
              </dd>
            </div>
          ) : null,
        )}
        {event.timezone_assumed && (
          <p className="col-span-2 text-warn">Timestamp had no timezone. UTC was assumed.</p>
        )}
        {event.injection_suspected ? (
          <p className="col-span-2 text-danger">
            Contains instruction-like user-supplied text. FailTrace shows it as data and never uses it as evidence.
          </p>
        ) : (
          event.untrusted_text && (
            <p className="col-span-2 text-muted">
              Contains user-supplied values (e.g. user-agent, comment). They are ignored when diagnosing.
            </p>
          )
        )}
      </dl>
    </div>
  );
}

export function InvestigationWorkspace() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [severity, setSeverity] = useState("");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<LogEvent | null>(null);
  const [view, setView] = useState<keyof typeof TAB_LABELS>("events");

  const incident = useQuery({ queryKey: ["incident", id], queryFn: () => api.incident(id) });
  const files = useQuery({ queryKey: ["files", id], queryFn: () => api.files(id) });
  const events = useQuery({
    queryKey: ["events", id, severity, q],
    queryFn: () => api.events(id, { severity: severity || undefined, q: q || undefined }),
  });
  // Unfiltered list for resolving citations, independent of the table's filters.
  const allEvents = useQuery({ queryKey: ["events", id, "", ""], queryFn: () => api.events(id, {}) });
  // Model-backed investigations run in the background: poll until the state is terminal.
  const investigation = useQuery({
    queryKey: ["investigation", id],
    queryFn: () => api.latestInvestigation(id),
    refetchInterval: (query) => (query.state.data && IN_PROGRESS[query.state.data.state] ? 2000 : false),
  });
  const qc = useQueryClient();
  const run = useMutation({
    mutationFn: () => api.investigate(id),
    onSuccess: (inv) => qc.setQueryData(["investigation", id], inv),
  });
  const del = useMutation({ mutationFn: () => api.deleteIncident(id), onSuccess: () => router.push("/dashboard") });
  const graph = useQuery({
    queryKey: ["graph", id, investigation.data?.id],
    queryFn: () => api.graph(id),
    enabled: Boolean(investigation.data?.result),
  });

  const usedForDiagnosis = useMemo(
    () => new Set(investigation.data?.result?.selection.selected.map((s) => s.event_key) ?? []),
    [investigation.data],
  );
  const selectByKey = (key: string) => {
    const ev = allEvents.data?.items.find((e) => e.event_key === key);
    if (ev) {
      setSelected(ev);
      document.getElementById(`row-${key}`)?.scrollIntoView({ block: "nearest" });
    }
  };

  const fileNames = useMemo(
    () => Object.fromEntries((files.data ?? []).map((f) => [f.id, f.original_filename])),
    [files.data],
  );
  const services = useMemo(() => {
    const counts = new Map<string, number>();
    for (const e of events.data?.items ?? []) {
      if (e.service) counts.set(e.service, (counts.get(e.service) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]);
  }, [events.data]);

  if (incident.error) return <div className="p-8"><ErrorText error={incident.error} /></div>;

  return (
    // On large screens the workspace fills the viewport below the header (3rem + 1px border) and each
    // panel scrolls on its own.
    <div className="flex min-h-0 flex-1 flex-col lg:h-[calc(100dvh-3rem-1px)] lg:flex-none">
      <div className="flex items-center gap-4 border-b border-border px-4 py-3">
        <div className="min-w-0">
          <h1 className="truncate text-lg font-semibold tracking-tight">{incident.data?.title ?? "…"}</h1>
          <p className="text-xs text-muted">
            {incident.data?.file_count ?? 0} files · {incident.data?.event_count ?? 0} normalised events
          </p>
        </div>
        <Button
          variant="danger"
          className="ml-auto"
          disabled={del.isPending}
          onClick={() => {
            if (window.confirm("Delete this incident and all its evidence? This cannot be undone.")) del.mutate();
          }}
        >
          <Trash2 className="h-4 w-4" aria-hidden /> Delete
        </Button>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[240px_minmax(0,1fr)_400px]">
        {/* Left: files, services, filters */}
        <aside className="min-h-0 space-y-5 overflow-auto border-r border-border p-4 text-sm">
          <section>
            <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">Files</h2>
            <ul className="space-y-1">
              {files.data?.map((f) => (
                <li key={f.id} className="flex items-center gap-2" title={`${f.line_count} lines · ${f.encoding}`}>
                  <FileText className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden />
                  <span className="truncate font-mono text-xs">{f.original_filename}</span>
                  <span className="ml-auto text-[11px] text-muted">{f.kind}</span>
                </li>
              ))}
            </ul>
          </section>
          <section>
            <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">Services</h2>
            {services.length === 0 ? (
              <p className="text-xs text-muted">None detected</p>
            ) : (
              <ul className="space-y-1">
                {services.map(([s, n]) => (
                  <li key={s} className="flex justify-between font-mono text-xs">
                    <span>{s}</span>
                    <span className="text-muted">{n}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="space-y-2">
            <h2 className="text-xs font-medium uppercase tracking-wide text-muted">Filter</h2>
            <select
              aria-label="Severity"
              value={severity}
              onChange={(e) => setSeverity(e.target.value)}
              className="w-full rounded-md border border-border bg-bg px-2 py-1.5 text-sm"
            >
              {SEVERITIES.map((s) => (
                <option key={s} value={s}>
                  {s || "All severities"}
                </option>
              ))}
            </select>
            <div className="relative">
              <Search className="absolute left-2 top-2 h-4 w-4 text-muted" aria-hidden />
              <Input aria-label="Search messages" className="pl-8" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} />
            </div>
          </section>
        </aside>

        {/* Center: event timeline or causal graph */}
        <section className="flex min-h-0 flex-col">
          <div role="tablist" className="flex gap-1 border-b border-border px-3 pt-2 text-xs">
            {(Object.keys(TAB_LABELS) as (keyof typeof TAB_LABELS)[]).map((v) => (
              <button
                key={v}
                role="tab"
                type="button"
                aria-selected={view === v}
                onClick={() => setView(v)}
                className={clsx(
                  "-mb-px border-b-2 px-3 py-1.5 font-medium capitalize",
                  view === v ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg",
                )}
              >
                {TAB_LABELS[v]}
              </button>
            ))}
          </div>
          {view === "map" ? (
            <div className="min-h-0 flex-1">
              <FailureMapView
                incidentId={id}
                investigationKey={`${investigation.data?.id ?? "none"}:${investigation.data?.state ?? ""}`}
                onSelectEvidence={selectByKey}
              />
            </div>
          ) : view === "replay" ? (
            <div className="min-h-0 flex-1 overflow-auto">
              <ReplayView incidentId={id} onSelectEvidence={selectByKey} />
            </div>
          ) : view === "stress" ? (
            <div className="min-h-0 flex-1 overflow-auto">
              <StressView incidentId={id} onSelectEvidence={selectByKey} />
            </div>
          ) : view === "graph" ? (
            <div className="min-h-0 flex-1">
              <CausalGraphView incidentId={id} graph={graph.data} error={graph.error} onSelectEvidence={selectByKey} />
            </div>
          ) : (
        <div className="min-h-0 flex-1 overflow-auto">
          <ErrorText error={events.error} />
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-bg text-left uppercase tracking-wide text-muted">
              <tr className="border-b border-border">
                <th className="px-3 py-2 font-medium">ID</th>
                <th className="px-3 py-2 font-medium">Time (UTC)</th>
                <th className="px-3 py-2 font-medium">Level</th>
                <th className="px-3 py-2 font-medium">Service</th>
                <th className="px-3 py-2 font-medium">Message</th>
              </tr>
            </thead>
            <tbody>
              {events.data?.items.map((e) => (
                <tr
                  key={e.id}
                  id={`row-${e.event_key}`}
                  tabIndex={0}
                  onClick={() => setSelected(e)}
                  onKeyDown={(k) => k.key === "Enter" && setSelected(e)}
                  className={clsx(
                    "cursor-pointer border-b border-border/60 hover:bg-surface",
                    selected?.id === e.id && "bg-accent/10",
                  )}
                >
                  <td className="px-3 py-1.5 font-mono text-muted">
                    <span
                      className={clsx("mr-1 inline-block h-1.5 w-1.5 rounded-full", usedForDiagnosis.has(e.event_key) ? "bg-accent" : "bg-transparent")}
                      title={usedForDiagnosis.has(e.event_key) ? "Selected as evidence for the diagnosis" : undefined}
                    />
                    {e.event_key}
                  </td>
                  <td className="whitespace-nowrap px-3 py-1.5 font-mono text-muted">
                    {e.occurred_at ? e.occurred_at.slice(11, 23) : "—"}
                  </td>
                  <td className="px-3 py-1.5">
                    <SeverityBadge severity={e.severity} />
                  </td>
                  <td className="px-3 py-1.5 font-mono">{e.service ?? ""}</td>
                  <td className="max-w-0 truncate px-3 py-1.5 font-mono" title={e.message}>
                    {e.occurrence_count > 1 && <span className="mr-1 text-warn">×{e.occurrence_count}</span>}
                    {e.injection_suspected && (
                      <span
                        className="mr-1.5 rounded bg-danger/15 px-1 font-sans text-[10px] font-semibold uppercase text-danger"
                        title="Instruction-like user-supplied text. Shown as data, never used as evidence."
                      >
                        untrusted
                      </span>
                    )}
                    {e.message}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {events.data && events.data.items.length === 0 && (
            <p className="p-6 text-center text-sm text-muted">No events match.</p>
          )}
        </div>
          )}
        </section>

        {/* Right: evidence inspector and diagnosis */}
        <aside className="flex min-h-0 flex-col border-l border-border">
          <div className="max-h-[60%] min-h-0 overflow-auto border-b border-border">
            <DiagnosisPanel
              investigation={investigation.data}
              loading={investigation.isLoading}
              running={run.isPending}
              runError={run.error ?? investigation.error}
              canRun={(incident.data?.event_count ?? 0) > 0}
              onRun={() => run.mutate()}
              onSelectEvidence={selectByKey}
            />
            {investigation.data?.result && !IN_PROGRESS[investigation.data.state] && (
              <EvidencePanel incidentId={id} investigationId={investigation.data.id} />
            )}
          </div>
          <div className="min-h-0 flex-1">
            {selected ? (
              <SourceViewer incidentId={id} event={selected} filename={fileNames[selected.file_id]} />
            ) : (
              <p className="p-4 text-sm text-muted">Select an event to inspect its source lines.</p>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
