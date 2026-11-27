// Mirrors backend/app/schemas/api.py. Keep in sync (later: generate from OpenAPI).

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface User {
  id: string;
  email: string;
  display_name: string | null;
}

export interface Workspace {
  id: string;
  name: string;
  retention_days: number;
  created_at: string;
  role: string;
}

export interface OperatingPoint {
  risk_target: number;
  threshold: number;
  coverage: number;
  selective_risk: number;
  feasible: boolean;
}

export interface WorkspaceReliability {
  workspace_id: string;
  risk_target: number;
  is_default: boolean;
  allowed_risk_targets: number[];
  can_edit: boolean;
  gates: { model: string; calibrated_on: string; default_risk_target: number; operating_points: OperatingPoint[] }[];
  note: string;
}

export interface Incident {
  id: string;
  workspace_id: string;
  title: string;
  description: string | null;
  environment: Record<string, string>;
  is_demo: boolean;
  created_at: string;
  expires_at: string | null;
}

export interface IncidentDetail extends Incident {
  file_count: number;
  event_count: number;
}

export interface UploadedFile {
  id: string;
  original_filename: string;
  kind: string;
  size_bytes: number;
  sha256: string;
  encoding: string;
  line_count: number;
  created_at: string;
}

export interface UploadResult {
  file: UploadedFile;
  events_created: number;
  redaction: { total: number; by_category: Record<string, number> };
}

export interface LogEvent {
  id: string;
  event_key: string;
  file_id: string;
  line_start: number;
  line_end: number;
  occurred_at: string | null;
  timezone_assumed: boolean;
  severity: string | null;
  service: string | null;
  request_id: string | null;
  trace_id: string | null;
  error_class: string | null;
  error_code: string | null;
  template_id: string | null;
  template: string | null;
  message: string;
  stack_trace: string | null;
  occurrence_count: number;
  untrusted_text: boolean;
  injection_suspected: boolean;
}

// ---- diagnosis (mirrors backend/app/schemas/diagnosis.py)
export interface CausalEdgeClaim {
  source: string;
  target: string;
  relationship: "causes" | "precedes" | "same_request" | "propagates_to";
  evidence_ids: string[];
  origin: "observed" | "inferred";
}

export interface Hypothesis {
  category: string;
  explanation: string;
  score: number;
  calibrated: boolean;
  supporting_evidence_ids: string[];
  contradictory_evidence_ids: string[];
  alternative_explanations: string[];
  missing_information: string[];
  verification_requirements: string[];
  affected_services: string[];
}

export interface DiagnosisOutput {
  incident_summary: string;
  observed_facts: string[];
  root_cause_hypotheses: Hypothesis[];
  supporting_evidence_ids: string[];
  contradictory_evidence_ids: string[];
  failure_chain: CausalEdgeClaim[];
  affected_services: string[];
  missing_evidence: string[];
  recommended_evidence_requests: { artifact_type: string; description: string }[];
  recommended_fixes: { template_key: string; title: string; steps: string[] }[];
  verification_steps: string[];
  uncertainty_level: "low" | "medium" | "high";
  abstain: boolean;
  limitations: string[];
}

export type VerificationStatus =
  | "reference_valid"
  | "semantically_supported"
  | "partially_supported"
  | "contradicted"
  | "insufficient_evidence"
  | "unverified";

export interface InvestigationResult {
  backend: string;
  model_version: string;
  is_baseline: boolean;
  duration_ms: number;
  selection: {
    total_events: number;
    budget_events: number;
    truncated: boolean;
    selected: { event_key: string; score: number; reasons: string[] }[];
  };
  diagnosis: DiagnosisOutput;
  reliability?: {
    probability: number;
    threshold: number;
    accepted: boolean;
    risk_target?: number;
    model: string;
    calibrated_on: string;
    features: Record<string, number>;
  } | null;
  verification: {
    hypotheses: { category: string; status: VerificationStatus; valid_supporting: number; contradicting: number }[];
    issues: { severity: "error" | "warning"; code: string; message: string; evidence_ids: string[] }[];
    removed_references: string[];
    forced_abstain: boolean;
    semantic_check: string;
  };
}

export interface GraphNode {
  id: string;
  kind: "hypothesis" | "event" | "failure" | "service";
  label: string;
  event_key: string | null;
  service: string | null;
  severity: string | null;
  category: string | null;
  primary: boolean;
  layer: number;
  row: number;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  relationship: "supported_by" | "contradicts" | "causes" | "precedes" | "same_request" | "propagates_to" | "occurred_in";
  origin: "observed" | "inferred";
  evidence_ids: string[];
  contradicted: boolean;
}

export interface CausalGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  root_cause_count: number;
  is_acyclic: boolean;
}

export interface Investigation {
  id: string;
  incident_id: string;
  state: string;
  abstained: boolean;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  result: InvestigationResult | null;
}

/** A DTM replay, RCSI stress test or other study: an investigation with a different result shape. */
export interface Study<R> {
  id: string;
  incident_id: string;
  state: string;
  abstained: boolean;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  result: R | null;
}

export interface ReplayStep {
  sequence: number;
  cutoff: string | null;
  visible: number;
  arrived: string[];
  diagnosis: string | null;
  top_ranked: string | null;
  reliability: number | null;
  accepted: boolean | null;
  cited: string[];
  abstain?: boolean;
  uncertainty?: string;
  hypotheses?: { category: string; score: number; status: string; evidence: string[] }[];
  note?: string;
}

interface StepRef {
  step: number;
  cutoff: string | null;
  seconds_after_onset: number | null;
}

export interface ReplayResult {
  kind: "replay";
  backend: string;
  model_version: string;
  is_baseline: boolean;
  duration_ms: number;
  onset: string | null;
  onset_definition: string;
  assumptions: string[];
  steps: ReplayStep[];
  metrics: {
    checkpoints: number;
    final_diagnosis: string | null;
    first_diagnosis: StepRef | null;
    stable_from: StepRef | null;
    revision_count: number;
    revisions: { step: number; from: string; to: string; trigger_event_keys: string[] }[];
    premature_steps: number[];
    premature_diagnosis_rate: number;
    abstained_steps: number[];
  };
}

export interface StressTrial {
  transformation: string;
  label: string;
  agrees: boolean;
  evidence_jaccard: number;
  graph_edge_f1: number;
  same_remediation: boolean;
  top3_overlap: number;
  same_abstention: boolean;
  cited_injected_events: string[];
  note: string;
}

export interface StressResult {
  kind: "stress";
  backend: string;
  model_version: string;
  is_baseline: boolean;
  duration_ms: number;
  seed: number;
  original: { label: string; ranked: string[]; cited: string[]; remediation: string | null };
  transformations: { name: string; description: string; preconditions: string; invariants: string; failure_cases: string }[];
  rcsi: number | null;
  valid_trials: number;
  not_applicable?: { transformation: string; note: string }[];
  evidence_stability?: number;
  graph_stability?: number;
  remediation_stability?: number;
  ranking_stability?: number;
  abstention_stability?: number;
  is_unstable: boolean | null;
  most_influential_irrelevant_events?: string[];
  warnings?: string[];
  trials?: StressTrial[];
  note?: string;
}

export interface EvidenceCandidate {
  artifact: string;
  description: string;
  expected_information_gain_bits: number;
  cost: number;
  utility: number;
  cost_breakdown: Record<string, number>;
  rationale: string;
  requested_by_model: boolean;
}

export interface EvidenceRequestRecord {
  id: string;
  sequence: number;
  artifact: string;
  status: "proposed" | "answered" | "declined" | "expired";
  rationale: string;
  expected_information_gain_bits: number;
  cost: number;
  created_at: string;
  answered_at: string | null;
}

export interface EvidencePlan {
  decision: "collect" | "stop";
  stop_reason: string | null;
  diagnosis_given: boolean;
  backend: string;
  belief: { category: string; belief: number }[];
  entropy_bits: number;
  recommended: EvidenceCandidate | null;
  candidates: EvidenceCandidate[];
  budget: { max_requests: number; used: number };
  history: EvidenceRequestRecord[];
  limitations: string[];
}

export type ServiceStatus = "root_cause" | "failed" | "failing" | "degraded" | "healthy";

export interface MapNode {
  id: string;
  name: string;
  status: ServiceStatus;
  events: number;
  errors: number;
  warnings: number;
  first_seen_s: number | null;
  first_error_s: number | null;
  first_problem_s: number | null;
  first_error_key: string | null;
  root_cause_categories: string[];
  cited_evidence: string[];
  shows_root_cause_evidence: boolean;
  top_messages: { text: string; count: number; event_keys: string[] }[];
  explanation: string[];
}

export interface MapEdge {
  source: string;
  target: string;
  kind: "same_request" | "propagates_to";
  origin: "observed" | "inferred";
  evidence: string[];
  weight: number;
  note: string;
}

export interface FailureMap {
  nodes: MapNode[];
  edges: MapEdge[];
  span_s: number | null;
  problem_window_s: [number, number] | null;
  root_start_s: number | null;
  diagnosis_given: boolean;
  root_cause: { category: string; label: string; services: string[] } | null;
  candidate: string | null;
  investigation_id: string | null;
  backend: string | null;
}

export interface FileLines {
  file_id: string;
  filename: string;
  start: number;
  end: number;
  total_lines: number;
  lines: string[];
}
