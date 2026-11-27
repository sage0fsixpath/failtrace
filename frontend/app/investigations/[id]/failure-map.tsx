"use client";

import "@xyflow/react/style.css";

import {
  BaseEdge,
  Controls,
  type Edge,
  type EdgeProps,
  Handle,
  MarkerType,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
} from "@xyflow/react";
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { RotateCcw, X } from "lucide-react";
import { useMemo, useState } from "react";

import { Button, ErrorText, Notice } from "@/components/ui";
import { api } from "@/lib/api";
import { type Body, relax, seed } from "@/lib/force-layout";
import type { FailureMap, MapEdge, MapNode, ServiceStatus } from "@/lib/types";

const STATUS: Record<ServiceStatus, { label: string; ring: string; text: string }> = {
  root_cause: { label: "Root cause", ring: "var(--danger)", text: "text-danger" },
  failed: { label: "Failed (affected)", ring: "color-mix(in oklab, var(--danger) 55%, transparent)", text: "text-danger" },
  failing: { label: "Failing (cause not determined)", ring: "color-mix(in oklab, var(--danger) 55%, transparent)", text: "text-danger" },
  degraded: { label: "Warnings only", ring: "var(--warn)", text: "text-warn" },
  healthy: { label: "Healthy", ring: "var(--border)", text: "text-ok" },
};

const radius = (n: MapNode) =>
  n.status === "healthy" ? 20 : Math.min(68, 24 + 9 * Math.sqrt(n.errors + 0.3 * n.warnings));

/** Seconds after the first problem anywhere in the incident (first warning or error). */
const since = (map: FailureMap, s: number | null) =>
  s == null || !map.problem_window_s ? null : s - map.problem_window_s[0];

/** Fill by when the service first went wrong: first = light, last = dark (like a year gradient). */
function fill(n: MapNode, map: FailureMap) {
  if (n.status === "healthy" || !map.problem_window_s) return "var(--surface-2)";
  const [lo, hi] = map.problem_window_s;
  const frac = hi > lo ? Math.min(1, Math.max(0, ((n.first_problem_s ?? lo) - lo) / (hi - lo))) : 0;
  return `color-mix(in oklab, var(--accent) ${Math.round(25 + 70 * frac)}%, var(--surface-2))`;
}

const fmtS = (s: number | null) => (s == null ? "—" : `+${s.toFixed(1)} s`);

type BubbleData = { node: MapNode; r: number; color: string; dim: boolean; selected: boolean; at: number | null };

function Bubble({ data }: NodeProps<Node<BubbleData>>) {
  const { node, r, color, dim, selected, at } = data;
  const s = STATUS[node.status];
  const center = { left: "50%", top: "50%", opacity: 0, width: 1, height: 1, border: 0, minWidth: 0, minHeight: 0 };
  return (
    <div className={clsx("relative transition-opacity", dim && "opacity-30")} style={{ width: 2 * r, height: 2 * r }}>
      <Handle type="target" position={Position.Top} isConnectable={false} style={center} />
      <Handle type="source" position={Position.Top} isConnectable={false} style={center} />
      <div
        className="h-full w-full cursor-grab rounded-full active:cursor-grabbing"
        title={`${node.name}: ${s.label}`}
        style={{
          background: color,
          boxShadow: `0 0 0 ${node.status === "root_cause" ? 4 : 2}px ${s.ring}${selected ? ", 0 0 0 8px color-mix(in oklab, var(--accent) 35%, transparent)" : ""}`,
        }}
      />
      <div className="pointer-events-none absolute left-1/2 top-full mt-1 -translate-x-1/2 whitespace-nowrap text-center text-[11px] leading-tight">
        <span className="font-medium">{node.name}</span>
        {node.status !== "healthy" && <span className="text-muted">, {fmtS(at)}</span>}
        {node.status === "root_cause" && (
          <span className="block text-[9px] font-semibold uppercase tracking-wide text-danger">root cause</span>
        )}
      </div>
    </div>
  );
}

type LinkData = { edge: MapEdge; rs: number; rt: number; dim: boolean };

/** Straight line between bubble edges (not centres), so the arrowhead stays visible. */
function Link({ id, sourceX, sourceY, targetX, targetY, data, markerEnd }: EdgeProps<Edge<LinkData>>) {
  const dx = targetX - sourceX, dy = targetY - sourceY;
  const d = Math.hypot(dx, dy) || 1;
  const rs = data?.rs ?? 0, rt = (data?.rt ?? 0) + 3;
  const path = `M ${sourceX + (dx / d) * rs} ${sourceY + (dy / d) * rs} L ${targetX - (dx / d) * rt} ${targetY - (dy / d) * rt}`;
  const observed = data?.edge.origin === "observed";
  return (
    <BaseEdge
      id={id}
      path={path}
      markerEnd={markerEnd}
      interactionWidth={14}
      style={{
        stroke: observed ? "var(--fg)" : "var(--warn)",
        strokeWidth: 1.2 + Math.min(3, (data?.edge.weight ?? 1) * 0.5),
        strokeDasharray: observed ? undefined : "6 5",
        opacity: data?.dim ? 0.12 : 0.75,
      }}
    />
  );
}

const nodeTypes = { bubble: Bubble };
const edgeTypes = { link: Link };

function layout(map: FailureMap): Body[] {
  const links = map.edges.map((e) => ({ source: e.source, target: e.target, strength: e.origin === "observed" ? 1.2 : 0.8 }));
  // Root causes first, so the spiral puts them in the middle.
  const order = [...map.nodes].sort((a, b) => Number(b.status === "root_cause") - Number(a.status === "root_cause"));
  return relax(seed(order.map((n) => ({ id: n.id, r: radius(n) }))), links, 320);
}

export function FailureMapView({
  incidentId,
  investigationKey,
  onSelectEvidence,
}: {
  incidentId: string;
  investigationKey: string | undefined;
  onSelectEvidence: (eventKey: string) => void;
}) {
  const q = useQuery({
    queryKey: ["failure-map", incidentId, investigationKey],
    queryFn: () => api.failureMap(incidentId),
  });
  const map = q.data;
  const [selected, setSelected] = useState<string | null>(null);
  // Layout belongs to one map: a new map starts from a fresh layout; dragging edits this map's copy.
  const initial = useMemo(() => (map ? layout(map) : []), [map]);
  const [moved, setMoved] = useState<{ map?: FailureMap; bodies: Body[] }>({ bodies: [] });
  const [resets, setResets] = useState(0); // remounting the canvas re-fits the view
  const bodies = moved.map === map && map ? moved.bodies : initial;
  const setBodies = (fn: (prev: Body[]) => Body[]) => setMoved({ map, bodies: fn(bodies) });

  const byId = useMemo(() => Object.fromEntries((map?.nodes ?? []).map((n) => [n.id, n])), [map]);
  const neighbours = useMemo(() => {
    const s = new Set<string>();
    if (selected && map) {
      s.add(selected);
      for (const e of map.edges) {
        if (e.source === selected) s.add(e.target);
        if (e.target === selected) s.add(e.source);
      }
    }
    return s;
  }, [selected, map]);

  const nodes: Node<BubbleData>[] = useMemo(
    () =>
      map
        ? bodies.map((b) => {
            const n = byId[b.id];
            return {
              id: b.id,
              type: "bubble",
              position: { x: b.x - b.r, y: b.y - b.r },
              data: {
                node: n, r: b.r, color: fill(n, map), at: since(map, n.first_problem_s),
                dim: Boolean(selected) && !neighbours.has(b.id), selected: b.id === selected,
              },
              draggable: true,
            };
          })
        : [],
    [bodies, byId, map, neighbours, selected],
  );

  const edges: Edge<LinkData>[] = useMemo(
    () =>
      (map?.edges ?? []).map((e) => ({
        id: `${e.source}->${e.target}`,
        source: e.source,
        target: e.target,
        type: "link",
        markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16, color: e.origin === "observed" ? "var(--fg)" : "var(--warn)" },
        data: {
          edge: e,
          rs: radius(byId[e.source]),
          rt: radius(byId[e.target]),
          dim: Boolean(selected) && e.source !== selected && e.target !== selected,
        },
      })),
    [map, byId, selected],
  );

  if (q.error) return <div className="p-6"><ErrorText error={q.error} /></div>;
  if (!map) return <p className="p-6 text-sm text-muted">Loading the failure map…</p>;

  const sel = selected ? byId[selected] : null;
  const failing = map.nodes.filter((n) => ["root_cause", "failed", "failing"].includes(n.status)).length;

  // While dragging, the dragged bubble is pinned and the others give way.
  const onDrag = (id: string, x: number, y: number) => {
    setBodies((prev) => {
      const pinned = prev.map((b) => (b.id === id ? { ...b, x: x + b.r, y: y + b.r, fixed: true } : { ...b, fixed: false }));
      return relax(pinned, map.edges.map((e) => ({ source: e.source, target: e.target })), 6).map((b) =>
        b.id === id ? { ...b, fixed: false } : b,
      );
    });
  };

  return (
    <div className="flex h-full min-h-[460px] flex-col">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border px-3 py-2 text-[11px]">
        <span className="text-xs">
          {map.root_cause ? (
            <>
              Root cause <span className="font-medium text-danger">{map.root_cause.label}</span> in{" "}
              <span className="font-medium">{map.root_cause.services.map((s) => byId[s]?.name ?? s).join(", ")}</span>
            </>
          ) : map.candidate ? (
            <>Diagnosis withheld; leading candidate: <span className="font-medium">{map.candidate}</span></>
          ) : (
            <>No root cause diagnosed yet</>
          )}
          <span className="text-muted"> · {failing} of {map.nodes.length} services failing</span>
        </span>
        <span className="flex items-center gap-1.5 text-muted">
          went wrong +0 s
          <span className="h-2 w-24 rounded" style={{ background: "linear-gradient(to right, color-mix(in oklab, var(--accent) 25%, var(--surface-2)), color-mix(in oklab, var(--accent) 95%, var(--surface-2)))" }} />
          {fmtS(map.problem_window_s ? map.problem_window_s[1] - map.problem_window_s[0] : null)}
        </span>
        <span className="flex items-center gap-1.5 text-muted">
          <svg width="22" height="6" aria-hidden><line x1="0" y1="3" x2="22" y2="3" stroke="var(--fg)" strokeWidth={2} /></svg>
          shared request (observed)
        </span>
        <span className="flex items-center gap-1.5 text-muted">
          <svg width="22" height="6" aria-hidden><line x1="0" y1="3" x2="22" y2="3" stroke="var(--warn)" strokeWidth={2} strokeDasharray="6 5" /></svg>
          failed later (inferred from timing)
        </span>
        <Button variant="secondary" className="ml-auto !px-2 !py-1 text-[11px]" onClick={() => {
          setMoved({ bodies: [] });
          setResets((r) => r + 1);
        }}>
          <RotateCcw className="h-3 w-3" aria-hidden /> Reset layout
        </Button>
      </div>

      <div className="relative min-h-0 flex-1">
        <ReactFlow
          key={resets}
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodesChange={(changes) => {
            // Positions are ours: a drag moves the bubble and lets the others give way.
            // A plain click also reports a zero-length "drag"; ignoring it keeps the click a click.
            for (const c of changes) {
              if (c.type !== "position" || !c.position) continue;
              const b = bodies.find((x) => x.id === c.id);
              if (b && Math.hypot(c.position.x + b.r - b.x, c.position.y + b.r - b.y) > 0.5) {
                onDrag(c.id, c.position.x, c.position.y);
              }
            }
          }}
          onNodeClick={(_, n) => setSelected(n.id === selected ? null : n.id)}
          onPaneClick={() => setSelected(null)}
          nodesConnectable={false}
          fitView
          fitViewOptions={{ padding: 0.25, maxZoom: 1.2 }}
          minZoom={0.2}
          proOptions={{ hideAttribution: true }}
          style={{ background: "var(--bg)" }}
        >
          <Controls showInteractive={false} position="bottom-right" />
        </ReactFlow>

        {!sel && (
          <p className="pointer-events-none absolute bottom-3 left-3 text-[11px] text-muted">
            Click a bubble to see why it is failing · drag bubbles to rearrange · scroll to zoom
          </p>
        )}

        {sel && (
          <aside className="absolute right-3 top-3 max-h-[calc(100%-1.5rem)] w-80 space-y-3 overflow-auto rounded-md border border-border bg-bg/95 p-3 text-xs shadow-sm">
            <button type="button" aria-label="Close" onClick={() => setSelected(null)} className="absolute right-2 top-2 text-muted hover:text-fg">
              <X className="h-3.5 w-3.5" />
            </button>
            <div>
              <h3 className="pr-5 text-sm font-semibold">{sel.name}</h3>
              <p className={clsx("font-medium", STATUS[sel.status].text)}>{STATUS[sel.status].label}</p>
            </div>
            <dl className="grid grid-cols-3 gap-2">
              <div><dt className="text-muted">Errors</dt><dd className="font-medium">{sel.errors}</dd></div>
              <div><dt className="text-muted">Warnings</dt><dd className="font-medium">{sel.warnings}</dd></div>
              <div title="Seconds after the first problem anywhere in the incident">
                <dt className="text-muted">Went wrong</dt><dd className="font-medium">{fmtS(since(map, sel.first_problem_s))}</dd>
              </div>
            </dl>
            <section>
              <h4 className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Why</h4>
              <ol className="list-decimal space-y-1 pl-4">
                {sel.explanation.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ol>
            </section>
            {sel.top_messages.length > 0 && (
              <section>
                <h4 className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">What it logged</h4>
                <ul className="space-y-1.5">
                  {sel.top_messages.map((m) => (
                    <li key={m.text}>
                      <p className="break-words font-mono text-[11px]">
                        {m.count > 1 && <span className="mr-1 text-warn">×{m.count}</span>}
                        {m.text}
                      </p>
                      <span className="mt-0.5 flex flex-wrap gap-1">
                        {m.event_keys.map((k) => (
                          <button key={k} type="button" onClick={() => onSelectEvidence(k)}
                            className={clsx("rounded border px-1 font-mono text-[10px] hover:border-accent hover:text-accent",
                              sel.cited_evidence.includes(k) ? "border-danger/50 text-danger" : "border-border")}
                            title={sel.cited_evidence.includes(k) ? "Cited as evidence by the diagnosis" : "Show in source"}>
                            {k}
                          </button>
                        ))}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {map.edges.some((e) => e.source === sel.id || e.target === sel.id) && (
              <section>
                <h4 className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Links</h4>
                <ul className="space-y-1">
                  {map.edges
                    .filter((e) => e.source === sel.id || e.target === sel.id)
                    .map((e) => (
                      <li key={`${e.source}${e.target}`}>
                        <button type="button" className="text-left hover:text-accent"
                          onClick={() => setSelected(e.source === sel.id ? e.target : e.source)}>
                          {byId[e.source]?.name} → {byId[e.target]?.name}{" "}
                          <span className={e.origin === "observed" ? "text-fg" : "text-warn"}>({e.origin})</span>
                        </button>
                      </li>
                    ))}
                </ul>
              </section>
            )}
          </aside>
        )}
      </div>
      {!map.diagnosis_given && (
        <div className="border-t border-border p-2">
          <Notice>
            Without an accepted diagnosis, the map shows only what the logs prove (shared requests). Run or re-run the
            diagnosis to see the root cause and how it spread.
          </Notice>
        </div>
      )}
    </div>
  );
}
