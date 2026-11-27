import { FlaskConical, History, Search, ShieldCheck } from "lucide-react";
import Link from "next/link";

const MODULES = [
  {
    icon: Search,
    name: "Minimum Evidence Discovery",
    body: "Ranks the next artefact to collect by expected information gain per unit of collection cost, and stops when more evidence would not change the diagnosis.",
  },
  {
    icon: History,
    name: "Diagnostic Time Machine",
    body: "Replays an incident using only the evidence available at each moment, to find when it first became reliably diagnosable without hindsight leakage.",
  },
  {
    icon: FlaskConical,
    name: "Root Cause Stability Index",
    body: "Re-runs the diagnosis under validated, label-preserving perturbations and flags conclusions that change when irrelevant evidence changes.",
  },
];

// Each module's state, in words that match what the benchmarks page shows.
const MODULE_STATE: Record<string, string> = {
  "Minimum Evidence Discovery": "Experimental: lab-derived evidence model",
  "Diagnostic Time Machine": "Available",
  "Root Cause Stability Index": "Available: 8 of 10 transformations",
};

const STATUS: [string, string][] = [
  ["Secure upload, secret redaction, log parsing", "Available"],
  ["Workspace accounts and isolation", "Available"],
  ["Evidence selection, rule-based baseline, evidence verifier", "Available"],
  ["Causal failure graph (observed vs. inferred, JSON/GraphML export)", "Available"],
  ["Labelled lab incident dataset and benchmark", "Available"],
  ["Fine-tuned FailTrace-SLM diagnosis (lab-validated)", "Available"],
  ["Diagnostic replay and stress test", "Available"],
  ["Evidence discovery (MED)", "Experimental"],
  ["Validation on real production incidents", "Not started"],
];

export default function Home() {
  return (
    <div className="mx-auto w-full max-w-5xl px-6 py-16">
      <p className="mb-4 font-mono text-xs uppercase tracking-widest text-accent">FailTrace-ARX · early development</p>
      <h1 className="max-w-3xl text-4xl font-semibold leading-tight tracking-tight sm:text-5xl">
        Find the root cause. Prove the evidence. Challenge the diagnosis.
      </h1>
      <p className="mt-5 max-w-2xl text-lg text-muted">
        FailTrace turns logs, stack traces and configuration into evidence-grounded root cause investigations. Every
        claim cites a source line, and the system says when the evidence is not enough.
      </p>
      <div className="mt-8 flex gap-3">
        <Link
          href="/investigations/new"
          className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-accent-fg hover:opacity-90"
        >
          Start investigation
        </Link>
        <Link href="/benchmarks" className="rounded-md border border-border px-4 py-2 text-sm font-medium hover:bg-surface">
          See the benchmarks
        </Link>
        <Link href="/docs" className="rounded-md border border-border px-4 py-2 text-sm font-medium hover:bg-surface">
          Read the docs
        </Link>
      </div>

      <section className="mt-20 grid gap-4 sm:grid-cols-3">
        {MODULES.map(({ icon: Icon, name, body }) => (
          <div key={name} className="rounded-lg border border-border bg-surface p-5">
            <Icon className="mb-3 h-5 w-5 text-accent" aria-hidden />
            <h2 className="font-medium">{name}</h2>
            <p className="mt-2 text-sm text-muted">{body}</p>
            <p
              className={`mt-3 font-mono text-[11px] uppercase tracking-wide ${
                MODULE_STATE[name].startsWith("Available") ? "text-ok" : "text-warn"
              }`}
            >
              {MODULE_STATE[name]}
            </p>
          </div>
        ))}
      </section>

      <section className="mt-16 grid gap-10 sm:grid-cols-2">
        <div>
          <h2 className="text-lg font-medium">What works today</h2>
          <ul className="mt-4 divide-y divide-border rounded-lg border border-border">
            {STATUS.map(([item, state]) => (
              <li key={item} className="flex items-center justify-between px-4 py-2.5 text-sm">
                <span>{item}</span>
                <span
                  className={
                    state === "Available" ? "text-ok" : state === "Experimental" ? "text-warn" : "text-muted"
                  }
                >
                  {state}
                </span>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h2 className="flex items-center gap-2 text-lg font-medium">
            <ShieldCheck className="h-4 w-4 text-ok" aria-hidden /> Privacy
          </h2>
          <ul className="mt-4 space-y-2 text-sm text-muted">
            <li>Secrets such as passwords, tokens, keys and connection-string passwords are redacted before anything is stored.</li>
            <li>Redaction keeps line numbers, so citations stay exact.</li>
            <li>Raw uploads are discarded by default. Redaction is best-effort, so review sensitive files before uploading.</li>
            <li>Uploaded logs are treated as data. They are never executed or followed as instructions.</li>
            <li>Inference runs on an open-weight model hosted by FailTrace. Logs are not sent to third-party LLM APIs.</li>
          </ul>
          <p className="mt-6 text-sm text-muted">
            Supported first: Python, FastAPI, PostgreSQL, Docker, Linux application logs, HTTP/REST services.
          </p>
        </div>
      </section>
    </div>
  );
}
