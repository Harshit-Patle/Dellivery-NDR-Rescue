export interface MessageItem {
  id: string;
  role: 'agent' | 'customer' | 'human_ops' | 'system';
  text: string;
  masked_text: string;
  language: string;
  meta: Record<string, unknown>;
  created_at: string;
}

export interface TimelineItem {
  id: string;
  awb: string;
  event_type: string;
  summary: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface ConversationSummary {
  id: string;
  awb: string;
  ndr_id: string;
  brand: string;
  reason_code: string;
  language: string;
  state: string;
  status: string;
  outcome: string | null;
  cod_amount: number;
  city: string;
  attempt_no: number;
  reminder_sent: boolean;
  opted_out: boolean;
  human_takeover: boolean;
  customer_name_masked: string;
  customer_phone_masked: string;
  last_message_preview: string;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
}

export interface ConversationDetail {
  conversation: ConversationSummary;
  customer_name: string;
  customer_phone: string;
  address_line1: string;
  address_city: string;
  address_pincode: string;
  courier_remark: string;
  items: Array<{ sku?: string; name?: string; qty?: number }>;
  pending_action: Record<string, unknown> | null;
  resolved_payload: Record<string, unknown> | null;
  messages: MessageItem[];
  timeline: TimelineItem[];
  total_cost_inr: number;
}

export interface OpsMetrics {
  total_ndrs: number;
  contacted: number;
  resolved: number;
  rescued: number;
  rto_confirmed: number;
  opted_out: number;
  needs_ops: number;
  human_takeover: number;
  rescued_pct: number;
  contact_rate_pct: number;
  median_time_to_resolve_minutes: number | null;
  total_llm_cost_inr: number;
  cost_per_rescued_inr: number | null;
  duplicate_writes_prevented: number;
  by_reason: Record<string, number>;
  by_language: Record<string, number>;
  by_outcome: Record<string, number>;
}

export interface BrandConfig {
  brand_name: string;
  tone: string;
  allowed_actions: string[];
  allowed_languages: string[];
  ops_contact_text: string;
  custom_note: string;
}

export interface ChatSessionResponse {
  conversation_id: string;
  awb: string;
  brand: string;
  reason_code: string;
  language: string;
  state: string;
  status?: string;
  outcome?: string | null;
  opted_out?: boolean;
  human_takeover?: boolean;
  messages: MessageItem[];
}
