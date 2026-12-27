export type LaptopPreference = 'lower_price' | 'more_ram' | 'more_storage';
export type AgentEngine = 'dag' | 'action_loop';

export type DagAcceptanceCheck = 'live_run' | 'model_plan' | 'reference_plan' | 'shop_evidence' | 'model_review' | 'published_report' | 'answer_audit' | 'authorized_budget';

export interface DagAcceptance {
  schema_version: 1;
  status: 'passed';
  agent_engine: 'dag';
  data_mode: 'live';
  model_mode: 'live';
  source: 'shop_catalog';
  started_at: string;
  finished_at: string;
  run_id: string;
  session_id: string;
  run_status: 'succeeded' | 'partial';
  model_calls: number;
  tool_calls: number;
  token_usage: { input_tokens: number; output_tokens: number; total_tokens: number };
  audit: { method: 'llm_and_rules'; verdict: 'valid' };
  checks: Record<DagAcceptanceCheck, true>;
}

export type DagAcceptanceAttempt = Omit<DagAcceptance, 'status' | 'audit' | 'checks'> & {
  status: 'failed';
  audit: { method: 'llm_and_rules' | 'rules_fallback'; verdict: 'valid' | 'invalid' };
  checks: Record<DagAcceptanceCheck, boolean>;
};

export interface ShoppingRequest {
  category: 'laptop';
  market: 'EBAY_US' | 'SHOP_US' | 'JD_CN' | 'BESTBUY_US' | 'PDD_CN' | 'TAOBAO_CN' | null;
  currency: 'USD' | 'CNY' | null;
  budget: string | null;
  budget_basis: 'item' | 'total' | null;
  purpose: string;
  minimum_ram_gb: number;
  minimum_storage_gb: number;
  condition: 'new' | 'any';
  brands?: string[];
  excluded_brands?: string[];
  include_experiences?: boolean;
  experience_terms?: string[];
  preferences: LaptopPreference[];
}

export interface Capabilities {
  data_mode: 'demo' | 'live';
  model_mode: 'scripted' | 'live';
  demo_scenario: string | null;
  ebay_environment: string | null;
  blockers: string[];
  pipeline: string;
  agent_engine?: AgentEngine;
  dag_live_verification?: 'passed' | 'incomplete' | 'not_verified';
  dag_acceptance?: DagAcceptance | null;
  dag_acceptance_attempt?: DagAcceptanceAttempt | null;
  source?: string;
  markets?: { market: 'EBAY_US' | 'SHOP_US' | 'JD_CN' | 'BESTBUY_US' | 'PDD_CN' | 'TAOBAO_CN'; currency: 'USD' | 'CNY' }[];
  model_blockers?: string[];
  integrations?: Integration[];
  last_acceptance?: { status: string; finished_at: string; model_calls: number; tool_calls: number; run_status: string } | null;
  max_model_calls?: number;
  max_tool_calls?: number;
  max_reviews?: number;
  max_replans?: number;
  max_concurrency?: number;
  live_cache_enabled?: boolean;
}

export interface Integration {
  source: string;
  name: string;
  market: string | null;
  currency: string | null;
  role: 'product' | 'experience';
  status: 'blocked' | 'configured';
  blockers: string[];
  verification: 'passed' | 'not_verified';
}

export interface Offer {
  source: string;
  source_item_id: string;
  variant_id: string | null;
  market: string;
  currency: string;
  price: string;
  shipping: string | null;
  tax: string | null;
  other_fees: string | null;
  url: string | null;
  seller?: string | null;
  available?: boolean | null;
}

export interface Candidate {
  candidate_id: string;
  title?: string | null;
  brand: string | null;
  model: string | null;
  cpu: string | null;
  ram_gb: number | null;
  storage_gb: number | null;
  condition: 'new' | 'used' | 'refurbished' | 'unknown';
  offer: Offer;
  field_sources: Record<string, string>;
  source_excerpts?: Record<string, string>;
}

export interface Comparison {
  candidate: Candidate;
  status: 'passed' | 'failed' | 'unknown';
  checks: { field: string; status: 'passed' | 'failed' | 'unknown'; reason: string; evidence_ids: string[] }[];
  evidence_ids: string[];
  known_subtotal: string;
  total_complete: boolean;
  collected_at: string;
  affiliate_disclosure?: string | null;
}

export interface Report {
  revision: number;
  data_mode: 'demo' | 'live';
  model_mode: 'scripted' | 'live';
  request: ShoppingRequest;
  comparisons: Comparison[];
  recommended_ids: string[];
  summary: string;
  ranking_explanation: string;
  limitations: string[];
  created_at: string;
  experience_status?: 'not_requested' | 'blocked' | 'collected' | 'empty' | 'failed';
  experience_notes?: ExperienceNote[];
}

export interface ExperienceNote {
  evidence_id: string;
  note_id: string;
  source_kind: 'xiaohongshu_public_note';
  trust: 'unverified_author_claim';
  usable_for_constraints: false;
  product_identity_verified: false;
  title: string;
  excerpt: string;
  source_url: string;
  matched_terms: string[];
  mentioned_topics: string[];
  observed_at: string;
}

export interface Run {
  id: string;
  session_id: string;
  revision: number;
  status: string;
  agent_engine?: AgentEngine;
  request: ShoppingRequest;
  data_mode: 'demo' | 'live';
  model_mode: 'scripted' | 'live';
  scenario: string;
  error: { code: string; message: string } | null;
  report: Report | null;
  clarifications: string[];
  tool_calls: number;
  model_calls: number;
  created_at: string;
}

export interface Evidence {
  evidence_id: string;
  run_id: string;
  source_kind: string;
  source_entity_id: string;
  source_url: string | null;
  collected_at: string;
  expires_at: string;
  market: string;
  data_mode: string;
  tool_execution_id: string;
  facts: Candidate;
  summary: string;
}

export interface RunEvent {
  id: number;
  step_id: string | null;
  kind: string;
  summary: string;
  created_at: string;
  duration_ms: number | null;
}

export interface Conversation {
  id: string;
  revision: number;
  created_at: string;
  runs?: Run[];
}

export interface PlanStep {
  step_id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  depends_on: string[];
  goal: string;
}

export interface ExecutionPlan {
  round: number;
  origin: 'model' | 'template';
  steps: PlanStep[];
}

export interface ExecutionStep {
  round: number;
  step_id: string;
  tool_name: string;
  status: string;
  output?: unknown;
  error?: unknown;
  reused?: boolean;
  reason?: string | null;
}

type ExecutionPayload =
  | { kind: 'plan'; payload: ExecutionPlan }
  | { kind: 'step'; payload: ExecutionStep }
  | { kind: 'review'; payload: { round: number; decision: string; reason: string } }
  | { kind: 'audit'; payload: { method: 'llm_and_rules' | 'rules_fallback'; verdict: 'valid' | 'invalid'; reason: string } }
  | { kind: 'stop'; payload: { reason: string } };

export type ExecutionRecord = ExecutionPayload & { id: number; created_at: string };

export interface LaptopPreferences {
  category: 'laptop';
  revision: number;
  preferences: LaptopPreference[];
  updated_at: string | null;
}

export interface Account {
  id: string;
  email: string;
  display_name: string;
  personalization_enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface Device {
  id: string;
  device_name: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  revoked_at: string | null;
}

export interface AuthIssued {
  account: Account;
  token: string;
  token_type: 'bearer';
  session: Device;
}

export type MemoryKind = 'owned_device' | 'brand_taboo' | 'long_term_use' | 'preference';
export type MemorySource = 'user_stated' | 'inferred' | 'confirmed';
export type MemoryStatus = 'active' | 'pending_confirmation';

export interface Memory {
  id: string;
  kind: MemoryKind;
  label: string;
  key: string;
  value: string;
  source: MemorySource;
  confidence: number;
  status: MemoryStatus;
  category: string | null;
  created_at: string;
  updated_at: string;
  confirmed_at: string | null;
}

export type ConsentType = 'xhs_research' | 'continue_product_search' | 'price_watch' | 'jd_browser_access';
export type ConsentStatus = 'pending' | 'granted' | 'denied' | 'revoked';

export interface Consent {
  id: string;
  session_id: string;
  type: ConsentType;
  scope: Record<string, unknown>;
  explanation_version: string;
  explanation: string;
  status: ConsentStatus;
  choice: string | null;
  decision_source: string | null;
  decided_at: string | null;
  executed_at: string | null;
  created_at: string;
  revoked_at: string | null;
}

export type WatchMarket = 'EBAY_US' | 'SHOP_US' | 'JD_CN' | 'BESTBUY_US' | 'PDD_CN' | 'TAOBAO_CN';
export type WatchCurrency = 'USD' | 'CNY';
export type WatchStatus = 'active' | 'paused' | 'expired' | 'cancelled';

export interface Watch {
  id: string;
  session_id: string | null;
  title: string;
  source: string;
  source_item_id: string;
  market: WatchMarket;
  currency: WatchCurrency;
  url: string;
  target_price: string;
  status: WatchStatus;
  created_at: string;
  updated_at: string;
  expires_at: string | null;
  paused_at: string | null;
  cancelled_at: string | null;
  last_checked_at: string | null;
  last_price: string | null;
  last_observed_at: string | null;
  last_notified_at: string | null;
}

export interface WatchNotification {
  id: number;
  watch_id: string;
  channel: string;
  status: 'pending' | 'sent' | 'failed';
  attempts: number;
  title: string;
  source: string;
  source_item_id: string;
  market: string;
  currency: string;
  target_price: string;
  current_price: string;
  observed_at: string;
  url: string;
  message: string;
  created_at: string;
  updated_at: string;
  last_attempt_at: string | null;
  sent_at: string | null;
  last_error: string | null;
}

export type ChatResultKind = 'reply' | 'question' | 'run_created' | 'consent_requested' | 'consent' | 'reference' | 'run_action';

export interface ChatResult {
  session_id: string;
  kind: ChatResultKind;
  reply: string;
  awaiting?: string | null;
  draft?: Partial<ShoppingRequest> | null;
  run?: Run;
  duplicate?: boolean;
  consent?: Consent;
  decision?: string;
  candidate_id?: string;
  memories_created?: Memory[];
  memory_suggestions?: Memory[];
}

export interface AccountExport {
  exported_at: string;
  account: Account;
  devices: Device[];
  data: Record<string, unknown>;
  preferences: LaptopPreferences;
  memories: Memory[];
}
