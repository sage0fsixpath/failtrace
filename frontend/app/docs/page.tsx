import type { Metadata } from "next";

export const metadata: Metadata = { title: "Docs" };

const ENDPOINTS: [string, string, string][] = [
  ["POST", "/api/v1/auth/register", "Create an account and a personal workspace"],
  ["POST", "/api/v1/auth/login", "Exchange credentials for a bearer token"],
  ["GET", "/api/v1/workspaces", "Workspaces you belong to"],
  ["POST", "/api/v1/incidents", "Create an incident in a workspace"],
  ["GET", "/api/v1/incidents?workspace_id=…", "List incidents (paginated)"],
  ["POST", "/api/v1/incidents/{id}/files", "Upload evidence (validated, redacted, parsed)"],
  ["GET", "/api/v1/incidents/{id}/events", "Normalised events, filter by severity, service or text"],
  ["GET", "/api/v1/incidents/{id}/files/{file}/lines", "Redacted source lines for citations"],
  ["POST", "/api/v1/incidents/{id}/investigate", "Run selection, diagnosis and verification (Idempotency-Key supported)"],
  ["GET", "/api/v1/incidents/{id}/investigation", "Latest investigation with full result"],
  ["GET", "/api/v1/incidents/{id}/status", "State of the latest investigation"],
  ["GET", "/api/v1/incidents/{id}/hypotheses", "Ranked hypotheses of the latest investigation"],
  ["GET", "/api/v1/incidents/{id}/graph", "Causal failure graph (nodes, observed/inferred edges)"],
  ["GET", "/api/v1/incidents/{id}/graph.graphml", "Causal graph as a GraphML download"],
  ["DELETE", "/api/v1/incidents/{id}", "Delete an incident and all derived data"],
];

export default function DocsPage() {
  return (
    <div className="mx-auto w-full max-w-3xl px-6 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Documentation</h1>
      <p className="mt-2 text-sm text-muted">
        FailTrace is in early development. This page covers what is implemented now. The full architecture, research
        methodology and status are in the repository&apos;s <code className="font-mono">docs/</code> folder and{" "}
        <code className="font-mono">PROJECT_STATUS.md</code>.
      </p>

      <h2 className="mt-10 text-lg font-medium">Evidence processing</h2>
      <ol className="mt-3 list-decimal space-y-2 pl-5 text-sm text-muted">
        <li>Validation: allowed extensions only, size limit, binary rejection, encoding detection. Filenames are display-only.</li>
        <li>Redaction: passwords, tokens, keys, JWTs, auth headers and connection-string passwords become <code className="font-mono">[REDACTED:category]</code> on the same line.</li>
        <li>Parsing: JSON logs, docker-compose prefixes, ISO/syslog/CLF timestamps, levels, request and trace IDs, error classes and codes, multiline Python tracebacks.</li>
        <li>Normalisation: Drain3 templates, stable event IDs (E0001…), and consecutive-duplicate collapsing that keeps occurrence counts.</li>
      </ol>

      <h2 className="mt-10 text-lg font-medium">Diagnosis (current baseline)</h2>
      <ol className="mt-3 list-decimal space-y-2 pl-5 text-sm text-muted">
        <li>Evidence selection scores every event on severity, error signals, template rarity, closeness to the first error, shared request or trace IDs, repetition and configuration wording. It then keeps a bounded set: all errors first, then the highest scores.</li>
        <li>A rule-based baseline ranks hypotheses from 15 failure categories. It is pattern matching, not the fine-tuned model. Its scores rank hypotheses and are not probabilities.</li>
        <li>An independent verifier removes citations to events that do not exist, drops causal edges whose effect comes before the cause, and forces abstention when the top hypothesis lacks valid, uncontradicted evidence.</li>
        <li>Cause-to-effect edges are marked <em>inferred</em>. Only time order and shared request IDs are marked <em>observed</em>.</li>
      </ol>

      <h2 className="mt-10 text-lg font-medium">API</h2>
      <table className="mt-3 w-full text-sm">
        <tbody className="divide-y divide-border">
          {ENDPOINTS.map(([m, p, d]) => (
            <tr key={m + p}>
              <td className="py-2 pr-3 font-mono text-xs text-accent">{m}</td>
              <td className="py-2 pr-3 font-mono text-xs">{p}</td>
              <td className="py-2 text-muted">{d}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-3 text-xs text-muted">Interactive OpenAPI docs are served at /docs on the API in non-production environments.</p>
    </div>
  );
}
