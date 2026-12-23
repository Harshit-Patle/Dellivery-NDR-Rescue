import type {
  BrandConfig,
  ChatSessionResponse,
  ConversationDetail,
  ConversationSummary,
  OpsMetrics,
} from './types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) || '';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!res.ok) {
    const errText = await res.text().catch(() => res.statusText);
    throw new Error(errText || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getMetrics: () => request<OpsMetrics>('/api/ops/metrics'),
  listConversations: (params: Record<string, string>) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v && v !== 'all') qs.set(k, v);
    });
    return request<ConversationSummary[]>(`/api/ops/conversations?${qs.toString()}`);
  },
  getConversation: (id: string) => request<ConversationDetail>(`/api/ops/conversations/${id}`),
  takeover: (id: string) => request(`/api/ops/conversations/${id}/takeover`, { method: 'POST' }),
  release: (id: string) => request(`/api/ops/conversations/${id}/release`, { method: 'POST' }),
  humanReply: (id: string, text: string) =>
    request(`/api/ops/conversations/${id}/reply`, {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),
  remind: (id: string) => request<{ action: string }>(`/api/ops/conversations/${id}/remind`, { method: 'POST' }),
  seedPilot: (limit = 25) => request<{ seeded: number }>(`/api/ops/seed-pilot?limit=${limit}`, { method: 'POST' }),
  syncTms: () => request<{ fetched: number; created: number; started: number }>('/api/ops/sync-tms', { method: 'POST' }),
  createChatSession: (payload: Record<string, unknown>) =>
    request<ChatSessionResponse>('/api/chat/sessions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getChatSession: (id: string) => request<ChatSessionResponse>(`/api/chat/sessions/${id}`),
  sendChatMessage: (id: string, text: string) =>
    request<ChatSessionResponse>(`/api/chat/sessions/${id}/messages`, {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),
  listBrands: () => request<BrandConfig[]>('/api/brands'),
  saveBrand: (brand: BrandConfig) =>
    request<BrandConfig>(`/api/brands/${encodeURIComponent(brand.brand_name)}`, {
      method: 'PUT',
      body: JSON.stringify(brand),
    }),
};
