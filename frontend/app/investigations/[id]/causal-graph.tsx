"use client";

import "@xyflow/react/style.css";

import { Background, Controls, type Edge, MarkerType, type Node, Position, ReactFlow } from "@xyflow/react";
import clsx from "clsx";
import { Download, X } from "lucide-react";
import { useMemo, useState } from "react";

import { Button, ErrorText } from "@/components/ui";
import { api, saveBlob } from "@/lib/api";
import type { CausalGraph, GraphEdge, GraphNode } from "@/lib/types";

const COL_WIDTH = 270;
const ROW_HEIGHT = 90;
const NODE_WIDTH = 210;
// Fit-to-view never zooms out past this, so labels stay readable; wide graphs are panned instead.
const MIN_FIT_ZOOM = 0.6;

type EdgeStyleKey = "observed" | "inferred" | "citation" | "contradicts" | "service";

const EDGE_STYLE: Record<EdgeStyleKey, { stroke: string; dash?: string; width: number; label: string }> = {
  observed: { stroke: "var(--muted)", width: 1.5, label: "Observed (time order, same request)" },
  inferred: { stroke: "var(--warn)", dash: "6 4", width: 1.75, label: "Inferred cause → effect" },
  citation: { stroke: "var(--accent)", dash: "2 4", width: 1.25, label: "Hypothesis cites evidence" },
  contradicts: { stroke: "var(--danger)", dash: "6 4", width: 1.5, label: "Contradicts hypothesis" },
  service: { stroke: "var(--border)", width: 1, label: "Emitted by service" },
};

function edgeStyleKey(e: GraphEdge): EdgeStyleKey {
  if (e.relationship === "contradicts") return "contradicts";
  if (e.relationship === "supported_by") return "citation";
  if (e.relationship === "occurred_in") return "service";
  return e.origin === "inferred" ? "inferred" : "observed";
}

const NODE_STYLE: Record<GraphNode["kind"], string> = {
  hypothesis: "border-accent/60",
  event: "border-border",
  failure: "border-danger/60",
  service: "border-border bg-surface-2",
};

const KIND_LABEL: Record<GraphNode["kind"], string> = {
  hypothesis: "Hypothesis",
  event: "Event",
  failure: "Cascading failure",
  service: "Service",
};

function toFlow(graph: CausalGraph): { nodes: Node[]; edges: Edge[] } {
  const nodes: Node[] = graph.nodes.map((n) => ({
    id: n.id,
    position: { x: n.layer * COL_WIDTH, y: n.row * ROW_HEIGHT },
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    draggable: false,
    connectable: false,
    data: {
      label: (
        <div className="text-left">
          <div className="mb-0.5 text-[9px] font-semibold uppercase tracking-wide text-muted">
            {KIND_LABEL[n.kind]}
            {n.primary && <span className="ml-1 text-accent">· top</span>}
          </div>
          <div className={clsx("line-clamp-2 text-[11px] leading-snug", n.kind !== "hypothesis" && "font-mono")}>
            {n.label}
          </div>
        </div>
      ),
    },
    className: clsx(
      "!rounded-md !border !bg-surface !px-2.5 !py-1.5 !text-fg !shadow-none",
      NODE_STYLE[n.kind],
      n.primary && "!border-2 !border-accent",
    ),
    style: { width: n.kind === "service" ? 140 : NODE_WIDTH },
  }));
  const edges: Edge[] = graph.edges.map((e) => {
    const s = EDGE_STYLE[edgeStyleKey(e)];
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      label: e.relationship === "occurred_in" ? undefined : e.relationship.replace("_", " "),
      labelStyle: { fontSize: 10, fill: s.stroke },
      labelBgStyle: { fill: "var(--bg)" },
      style: { stroke: s.stroke, strokeWidth: s.width, strokeDasharray: s.dash },
      markerEnd: { type: MarkerType.ArrowClosed, color: s.stroke, width: 16, height: 16 },
    };
  });
  return { nodes, edges };
}

type Inspected = { type: "node"; node: GraphNode } | { type: "edge"; edge: GraphEdge };

export function CausalGraphView({
  incidentId,
  graph,
  error,
  onSelectEvidence,
}: {
  incidentId: string;
  graph: CausalGraph | undefined;
  error: unknown;
  onSelectEvidence: (eventKey: string) => void;
}) {
  const flow = useMemo(() => (graph ? toFlow(graph) : null), [graph]);
  const [inspected, setInspected] = useState<Inspected | null>(null);
  const [exportError, setExportError] = useState<unknown>(null);

  if (error) return <div className="p-6"><ErrorText error={error} /></div>;
  if (!graph || !flow) return <p className="p-6 text-sm text-muted">Run a diagnosis to build the causal graph.</p>;

  const nodeById = Object.fromEntries(graph.nodes.map((n) => [n.id, n]));

  return (
    <div className="flex h-full min-h-[420px] flex-col">
      {/* Legend and export sit above the canvas so they never cover nodes */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border px-3 py-2 text-[11px]">
        {(Object.keys(EDGE_STYLE) as EdgeStyleKey[]).map((k) => (
          <span key={k} className="flex items-center gap-1.5">
            <svg width="22" height="6" aria-hidden>
              <line x1="0" y1="3" x2="22" y2="3" stroke={EDGE_STYLE[k].stroke} strokeWidth={2}
                strokeDasharray={EDGE_STYLE[k].dash} />
            </svg>
            <span className="text-muted">{EDGE_STYLE[k].label}</span>
          </span>
        ))}
        <span className="text-muted">
          · {graph.root_cause_count} independent root-cause hypothesis{graph.root_cause_count === 1 ? "" : "es"}
          {!graph.is_acyclic && " · contains a cycle"}
        </span>
        <span className="ml-auto flex gap-1.5">
          <Button
            variant="secondary"
            className="!px-2 !py-1 text-[11px]"
            onClick={() =>
              saveBlob(new Blob([JSON.stringify(graph, null, 2)], { type: "application/json" }), `failtrace-${incidentId}-graph.json`)
            }
          >
            <Download className="h-3 w-3" aria-hidden /> JSON
          </Button>
          <Button
            variant="secondary"
            className="!px-2 !py-1 text-[11px]"
            onClick={async () => {
              setExportError(null);
              try {
                saveBlob(await api.graphml(incidentId), `failtrace-${incidentId}.graphml`);
              } catch (e) {
                setExportError(e);
              }
            }}
          >
            <Download className="h-3 w-3" aria-hidden /> GraphML
          </Button>
        </span>
        <ErrorText error={exportError} />
      </div>
      <div className="relative min-h-0 flex-1">
      <ReactFlow
        nodes={flow.nodes}
        edges={flow.edges}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable
        // Start at the left edge (hypotheses first, reading order) at a readable zoom; the Controls
        // "fit view" button shows the whole graph, never smaller than MIN_FIT_ZOOM.
        defaultViewport={{ x: 24, y: 24, zoom: 0.9 }}
        fitViewOptions={{ padding: 0.12, minZoom: MIN_FIT_ZOOM, maxZoom: 1 }}
        minZoom={0.2}
        proOptions={{ hideAttribution: true }}
        onNodeClick={(_, n) => {
          const node = nodeById[n.id];
          setInspected({ type: "node", node });
          if (node.event_key) onSelectEvidence(node.event_key);
        }}
        onEdgeClick={(_, e) => {
          const edge = graph.edges.find((g) => g.id === e.id);
          if (edge) setInspected({ type: "edge", edge });
        }}
        onPaneClick={() => setInspected(null)}
        style={{ background: "var(--bg)" }}
      >
        <Background color="var(--border)" gap={24} />
        <Controls showInteractive={false} />
      </ReactFlow>

      {/* Inspector */}
      {inspected && (
        <div className="absolute right-3 top-3 w-72 rounded-md border border-border bg-bg/95 p-3 text-xs">
          <button type="button" aria-label="Close inspector" onClick={() => setInspected(null)}
            className="absolute right-2 top-2 text-muted hover:text-fg">
            <X className="h-3.5 w-3.5" />
          </button>
          {inspected.type === "node" ? (
            <div className="space-y-1.5">
              <p className="text-[10px] font-semibold uppercase tracking-wide text-muted">{KIND_LABEL[inspected.node.kind]}</p>
              <p className="pr-4 font-medium">{inspected.node.label}</p>
              {inspected.node.service && <p className="text-muted">Service: <span className="font-mono">{inspected.node.service}</span></p>}
              {inspected.node.severity && <p className="text-muted">Severity: {inspected.node.severity}</p>}
              {inspected.node.event_key && <p className="text-muted">Source lines are shown in the evidence panel.</p>}
            </div>
          ) : (
            <div className="space-y-1.5">
              <p className="text-[10px] font-semibold uppercase tracking-wide text-muted">
                Edge · <span className={inspected.edge.origin === "inferred" ? "text-warn" : ""}>{inspected.edge.origin}</span>
              </p>
              <p className="pr-4">
                <span className="font-mono">{nodeById[inspected.edge.source]?.event_key ?? nodeById[inspected.edge.source]?.label}</span>{" "}
                <span className="text-muted">{inspected.edge.relationship.replace("_", " ")}</span>{" "}
                <span className="font-mono">{nodeById[inspected.edge.target]?.event_key ?? nodeById[inspected.edge.target]?.label}</span>
              </p>
              {inspected.edge.origin === "inferred" && (
                <p className="text-warn">Inferred: a hypothesis, not an observation. Time order alone does not prove causation.</p>
              )}
              <div className="flex flex-wrap items-center gap-1">
                <span className="text-muted">Evidence:</span>
                {inspected.edge.evidence_ids.map((k) => (
                  <button key={k} type="button" onClick={() => onSelectEvidence(k)}
                    className="rounded border border-border px-1.5 py-0.5 font-mono text-[11px] hover:border-accent hover:text-accent">
                    {k}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
      </div>
    </div>
  );
}
