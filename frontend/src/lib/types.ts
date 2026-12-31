export type PolicyVerdict = "ALLOW" | "REQUIRE_APPROVAL" | "BLOCK";

export interface CatalogItem {
  item_id: string;
  name: string;
  unit: string;
  seller_id: string;
  seller_name: string;
  price_paise: number;
  baseline_price_paise: number;
  description: string;
}

export interface EvaluatedLineItem {
  item_id: string;
  name: string;
  unit: string;
  seller_id: string;
  quantity: number;
  unit_price_paise: number;
  baseline_unit_price_paise: number;
  line_total_paise: number;
  baseline_line_total_paise: number;
  drift_paise: number;
  drift_exceeds_threshold: boolean;
  drift_pct_display: string;
  untrusted_description: string;
}

export interface RuleResult {
  code: string;
  name: string;
  passed: boolean;
  severity: PolicyVerdict;
  message: string;
  details: Record<string, unknown>;
}

export interface OrderRecord {
  id: string;
  workflow_id: string;
  idempotency_key: string;
  status: string;
  verdict: PolicyVerdict | null;
  seller_id: string;
  items: EvaluatedLineItem[];
  total_paise: number;
  claimed_total_paise: number | null;
  baseline_total_paise: number;
  triggered_rules: string[];
  rule_results: RuleResult[];
  eval_latency_ms: number;
  natural_language_prompt: string | null;
  scenario: string | null;
  approval_reason: string | null;
  approval_decided_at: string | null;
  approval_deadline_at: string | null;
  payment_provider: string | null;
  payment_reference_id: string | null;
  payment_attempt_count: number;
  created_at: string;
  updated_at: string;
}

export interface KillSwitchHistoryEntry {
  enabled: boolean;
  reason: string;
  actor: string;
  timestamp: string;
}

export interface PolicyConfig {
  per_order_cap_paise: number;
  daily_cap_paise: number;
  price_drift_pct_threshold: number;
  allowed_sellers: string[];
  approval_timeout_seconds: number;
  kill_switch_enabled: boolean;
  kill_switch_reason: string | null;
  kill_switch_updated_at: string | null;
  kill_switch_history: KillSwitchHistoryEntry[];
  updated_at: string;
}

export interface SummaryStats {
  spent_24h_paise: number;
  reserved_24h_paise: number;
  used_plus_reserved_paise: number;
  daily_cap_paise: number;
  remaining_paise: number;
  total_orders: number;
  paid_orders: number;
  pending_approvals: number;
  blocked_orders: number;
  rejected_or_timed_out: number;
  total_audit_events: number;
}

export interface AuditEvent {
  id: number;
  order_id: string | null;
  workflow_id: string | null;
  event_type: string;
  actor: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface HealthInfo {
  status: string;
  mode: string;
  payment_provider: string;
  db_dialect: string;
  temporal_mode: string;
  temporal_address: string;
  webhook_hmac_enabled: boolean;
}

export interface OrderSubmitPayload {
  items: Array<{
    item_id: string;
    quantity: number;
    untrusted_description?: string;
  }>;
  seller_id?: string;
  claimed_total_paise?: number;
  natural_language_prompt?: string;
  scenario?: string;
  price_overrides_paise?: Record<string, number>;
}

export type ScenarioId =
  | "routine_reorder"
  | "price_spike"
  | "unlisted_seller"
  | "prompt_injection"
  | "daily_cap_race"
  | "tampered_total";
