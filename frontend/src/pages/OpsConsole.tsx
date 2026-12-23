import { useEffect, useState } from 'react';
import {
  Bell,
  Database,
  Eye,
  EyeOff,
  RefreshCw,
  Send,
  ShieldAlert,
  UserCheck,
  Undo2,
} from 'lucide-react';
import { api } from '../api';
import type { ConversationDetail, ConversationSummary, OpsMetrics } from '../types';

function formatStatus(status: string) {
  return status.replace(/_/g, ' ');
}

function formatTime(iso: string) {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

export function OpsConsole() {
  const [metrics, setMetrics] = useState<OpsMetrics | null>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [showMasked, setShowMasked] = useState(false);
  const [replyText, setReplyText] = useState('');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const [filters, setFilters] = useState({
    q: '',
    status: 'all',
    reason_code: 'all',
    language: 'all',
  });

  async function refreshAll(selectFirstIfEmpty = true) {
    setLoading(true);
    try {
      const [m, list] = await Promise.all([api.getMetrics(), api.listConversations(filters)]);
      setMetrics(m);
      setConversations(list);
      if (selectedId && list.some((c) => c.id === selectedId)) {
        const d = await api.getConversation(selectedId);
        setDetail(d);
      } else if (selectFirstIfEmpty && list.length > 0) {
        setSelectedId(list[0].id);
      } else if (list.length === 0) {
        setDetail(null);
      }
    } catch (e) {
      setBanner({ kind: 'err', text: `Failed to load ops data: ${(e as Error).message}` });
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void refreshAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters.status, filters.reason_code, filters.language]);

  useEffect(() => {
    if (!selectedId) return;
    api
      .getConversation(selectedId)
      .then(setDetail)
      .catch((e) => setBanner({ kind: 'err', text: (e as Error).message }));
  }, [selectedId]);

  async function handleSeed() {
    setBanner(null);
    try {
      const res = await api.seedPilot(25);
      setBanner({ kind: 'ok', text: `Seeded ${res.seeded} pilot NDR events & opened rescue conversations.` });
      await refreshAll();
    } catch (e) {
      setBanner({ kind: 'err', text: (e as Error).message });
    }
  }

  async function handleSyncTms() {
    setBanner(null);
    try {
      const res = await api.syncTms();
      setBanner({
        kind: 'ok',
        text: `TMS sync complete: fetched ${res.fetched}, created ${res.created}, started ${res.started}.`,
      });
      await refreshAll();
    } catch (e) {
      setBanner({ kind: 'err', text: (e as Error).message });
    }
  }

  async function handleTakeoverToggle() {
    if (!detail) return;
    try {
      if (detail.conversation.human_takeover) {
        await api.release(detail.conversation.id);
        setBanner({ kind: 'ok', text: `Released ${detail.conversation.awb} back to AI agent.` });
      } else {
        await api.takeover(detail.conversation.id);
        setBanner({ kind: 'ok', text: `You now own ${detail.conversation.awb}. AI auto-replies paused.` });
      }
      await refreshAll(false);
    } catch (e) {
      setBanner({ kind: 'err', text: (e as Error).message });
    }
  }

  async function handleRemind() {
    if (!detail) return;
    try {
      const res = await api.remind(detail.conversation.id);
      setBanner({ kind: 'ok', text: `Reminder step: ${res.action.replace(/_/g, ' ')}.` });
      await refreshAll(false);
    } catch (e) {
      setBanner({ kind: 'err', text: (e as Error).message });
    }
  }

  async function handleSendReply() {
    if (!detail || !replyText.trim()) return;
    try {
      await api.humanReply(detail.conversation.id, replyText.trim());
      setReplyText('');
      await refreshAll(false);
    } catch (e) {
      setBanner({ kind: 'err', text: (e as Error).message });
    }
  }

  return (
    <div className="page">
      {banner && (
        <div className={banner.kind === 'ok' ? 'banner-ok' : 'banner-error'}>{banner.text}</div>
      )}

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Contacted / NDRs</div>
          <div className="kpi-value">{metrics ? `${metrics.contacted} / ${metrics.total_ndrs}` : '—'}</div>
          <div className="kpi-sub">{metrics ? `${metrics.contact_rate_pct}% reach rate` : ''}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Resolved</div>
          <div className="kpi-value">{metrics?.resolved ?? '—'}</div>
          <div className="kpi-sub">{metrics ? `${metrics.rto_confirmed} confirmed RTO` : ''}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Rescued %</div>
          <div className="kpi-value">{metrics ? `${metrics.rescued_pct}%` : '—'}</div>
          <div className="kpi-sub">{metrics ? `${metrics.rescued} orders saved` : ''}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Median Time to Resolve</div>
          <div className="kpi-value">
            {metrics?.median_time_to_resolve_minutes != null
              ? `${metrics.median_time_to_resolve_minutes}m`
              : '—'}
          </div>
          <div className="kpi-sub">Target: &lt; 120m</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Cost / Rescued (₹)</div>
          <div className="kpi-value">
            {metrics?.cost_per_rescued_inr != null ? `₹${metrics.cost_per_rescued_inr.toFixed(2)}` : '₹0.00'}
          </div>
          <div className="kpi-sub">Budget cap: ₹10.00</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Safety &amp; Idempotency</div>
          <div className="kpi-value">{metrics?.opted_out ?? 0}</div>
          <div className="kpi-sub">
            Opt-outs · {metrics?.duplicate_writes_prevented ?? 0} dup writes blocked
          </div>
        </div>
      </div>

      <div className="toolbar">
        <div className="filters">
          <input
            className="input"
            placeholder="Search AWB, NDR ID, brand..."
            value={filters.q}
            onChange={(e) => setFilters((f) => ({ ...f, q: e.target.value }))}
            onKeyDown={(e) => e.key === 'Enter' && void refreshAll()}
          />
          <select
            className="select"
            value={filters.status}
            onChange={(e) => setFilters((f) => ({ ...f, status: e.target.value }))}
          >
            <option value="all">All Statuses</option>
            <option value="awaiting_reply">Awaiting Reply</option>
            <option value="awaiting_confirmation">Awaiting Confirm</option>
            <option value="resolved">Resolved</option>
            <option value="needs_ops">Needs Ops</option>
            <option value="human_takeover">Human Takeover</option>
            <option value="opted_out">Opted Out</option>
            <option value="closed_politely">Closed Politely</option>
          </select>
          <select
            className="select"
            value={filters.reason_code}
            onChange={(e) => setFilters((f) => ({ ...f, reason_code: e.target.value }))}
          >
            <option value="all">All Reasons</option>
            <option value="CUSTOMER_NOT_REACHABLE">Not Reachable</option>
            <option value="ADDRESS_ISSUE">Address Issue</option>
            <option value="FUTURE_DELIVERY_REQUESTED">Future Delivery</option>
            <option value="COD_NOT_READY">COD Not Ready</option>
            <option value="CUSTOMER_REFUSED">Refused</option>
          </select>
          <select
            className="select"
            value={filters.language}
            onChange={(e) => setFilters((f) => ({ ...f, language: e.target.value }))}
          >
            <option value="all">All Languages</option>
            <option value="en">EN</option>
            <option value="hinglish">Hinglish</option>
            <option value="hi">Hindi</option>
            <option value="ta">Tamil</option>
          </select>
        </div>
        <div className="filters">
          <button className="btn" onClick={() => void handleSeed()} disabled={loading}>
            <Database size={14} /> Seed 25 Pilot NDRs
          </button>
          <button className="btn" onClick={() => void handleSyncTms()} disabled={loading}>
            <RefreshCw size={14} /> Sync TMS
          </button>
          <button className="btn btn-primary" onClick={() => void refreshAll(false)} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      <div className="ops-grid">
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Live NDR Conversations ({conversations.length})</span>
            <span style={{ fontSize: 12, color: 'var(--muted)' }}>
              {metrics?.needs_ops ?? 0} escalated · {metrics?.human_takeover ?? 0} human
            </span>
          </div>
          <div className="conv-list">
            {conversations.length === 0 ? (
              <div className="empty">
                No conversations yet. Click <strong>Seed 25 Pilot NDRs</strong> or start a chat in the{' '}
                <strong>WhatsApp Chat Demo</strong> tab.
              </div>
            ) : (
              conversations.map((c) => (
                <div
                  key={c.id}
                  className={`conv-row ${selectedId === c.id ? 'selected' : ''}`}
                  onClick={() => setSelectedId(c.id)}
                >
                  <div className="conv-row-top">
                    <span className="awb">{c.awb}</span>
                    <span className={`pill pill-${c.status}`}>{formatStatus(c.status)}</span>
                  </div>
                  <div className="meta-line">
                    <strong>{c.brand}</strong>
                    <span>· ₹{c.cod_amount}</span>
                    <span>· {c.city}</span>
                    <span>· {c.reason_code.replace(/_/g, ' ')}</span>
                    <span className="pill pill-lang">{c.language}</span>
                  </div>
                  <div className="preview">{c.last_message_preview || 'No messages yet'}</div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="panel">
          {!detail ? (
            <div className="empty">Select a shipment to inspect messages, masked PII logs, and timeline.</div>
          ) : (
            <>
              <div className="panel-header">
                <div>
                  <div className="panel-title">
                    {detail.conversation.awb} · {detail.conversation.brand} (₹{detail.conversation.cod_amount})
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 2 }}>
                    {detail.customer_name} · {detail.customer_phone} · {detail.address_city} {detail.address_pincode}
                    {detail.conversation.outcome ? ` · Outcome: ${detail.conversation.outcome}` : ''}
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <button className="btn" onClick={() => setShowMasked((s) => !s)} title="Toggle PII-masked view">
                    {showMasked ? <Eye size={14} /> : <EyeOff size={14} />}
                    {showMasked ? 'Raw View' : 'Masked PII'}
                  </button>
                  <button className="btn btn-warn" onClick={() => void handleRemind()} disabled={detail.conversation.opted_out}>
                    <Bell size={14} /> {detail.conversation.reminder_sent ? 'Escalate' : 'Remind'}
                  </button>
                  <button
                    className={`btn ${detail.conversation.human_takeover ? 'btn-primary' : 'btn-danger'}`}
                    onClick={() => void handleTakeoverToggle()}
                  >
                    {detail.conversation.human_takeover ? <Undo2 size={14} /> : <UserCheck size={14} />}
                    {detail.conversation.human_takeover ? 'Release AI' : 'Take Over'}
                  </button>
                </div>
              </div>

              <div className="chat-box">
                {detail.messages.map((m) => (
                  <div key={m.id} className={`bubble bubble-${m.role}`}>
                    <div>{showMasked ? m.masked_text || m.text : m.text}</div>
                    <div className="bubble-meta">
                      <span>{m.role === 'human_ops' ? 'Ops Agent' : m.role}</span>
                      <span>{formatTime(m.created_at)}</span>
                      {Boolean(m.meta?.guardrail) && (
                        <span style={{ color: 'var(--danger)', display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                          <ShieldAlert size={11} /> {String(m.meta.guardrail)}
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <div className="reply-bar">
                <input
                  className="input"
                  style={{ flex: 1 }}
                  placeholder={
                    detail.conversation.opted_out
                      ? 'Customer opted out (STOP) — messaging disabled'
                      : 'Send manual ops reply (auto-enables human takeover)...'
                  }
                  disabled={detail.conversation.opted_out}
                  value={replyText}
                  onChange={(e) => setReplyText(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && void handleSendReply()}
                />
                <button
                  className="btn btn-primary"
                  onClick={() => void handleSendReply()}
                  disabled={detail.conversation.opted_out || !replyText.trim()}
                >
                  <Send size={14} /> Send
                </button>
              </div>

              <div className="panel-header" style={{ background: '#f8fafc' }}>
                <span className="panel-title">Shipment Timeline ({detail.timeline.length})</span>
                <span style={{ fontSize: 12, color: 'var(--muted)' }}>
                  LLM Cost: ₹{detail.total_cost_inr.toFixed(4)}
                </span>
              </div>
              <div className="timeline">
                {detail.timeline.map((t) => (
                  <div key={t.id} className="tl-item">
                    <div className="tl-dot" />
                    <div>
                      <div className="tl-title">
                        {t.event_type.replace(/_/g, ' ')} — {t.summary}
                      </div>
                      <div className="tl-sub">{new Date(t.created_at).toLocaleString()}</div>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
