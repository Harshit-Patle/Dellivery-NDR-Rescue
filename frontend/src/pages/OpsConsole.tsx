import { useEffect, useState } from 'react';
import {
  Activity,
  AlertCircle,
  Bell,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Eye,
  EyeOff,
  FileJson,
  IndianRupee,
  MessageSquare,
  RefreshCw,
  Search,
  Send,
  ShieldAlert,
  ShieldCheck,
  TrendingUp,
  Undo2,
  UserCheck,
  Users,
  X,
} from 'lucide-react';
import { api } from '../api';
import type { ConversationDetail, ConversationSummary, OpsMetrics } from '../types';

type InspectorTab = 'chat' | 'timeline' | 'details';

function formatLabel(s: string) {
  return s.replace(/_/g, ' ');
}

function formatTime(iso: string) {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

function initials(name: string) {
  const parts = (name || 'C').replace(/\*/g, '').trim().split(/\s+/);
  return parts
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() || '')
    .join('') || 'C';
}

function timelineDotClass(eventType: string) {
  if (eventType.includes('failed') || eventType.includes('opt_out') || eventType.includes('guardrail') || eventType.includes('rejected')) {
    return 'tl-dot tl-dot-danger';
  }
  if (eventType.includes('reminder') || eventType.includes('escalated') || eventType.includes('takeover')) {
    return 'tl-dot tl-dot-warn';
  }
  if (eventType.includes('scheduled') || eventType.includes('updated') || eventType.includes('succeeded') || eventType.includes('confirmed')) {
    return 'tl-dot tl-dot-ok';
  }
  return 'tl-dot';
}

function BreakdownCard({
  title,
  data,
  color,
}: {
  title: string;
  data: Record<string, number>;
  color: string;
}) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((sum, [, v]) => sum + v, 0) || 1;
  return (
    <div className="breakdown-card">
      <div className="breakdown-title">
        <span>{title}</span>
        <span className="card-meta tnum">{entries.reduce((sum, [, v]) => sum + v, 0)} total</span>
      </div>
      {entries.length === 0 ? (
        <div className="card-meta">No data yet</div>
      ) : (
        <div className="bar-list">
          {entries.slice(0, 5).map(([k, v]) => (
            <div key={k} className="bar-row">
              <span className="bar-label" title={formatLabel(k)}>
                {formatLabel(k)}
              </span>
              <div className="bar-track">
                <div
                  className="bar-fill"
                  style={{ width: `${Math.max(4, (v / total) * 100)}%`, background: color }}
                />
              </div>
              <span className="bar-count">{v}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function OpsConsole() {
  const [metrics, setMetrics] = useState<OpsMetrics | null>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('chat');
  const [showMasked, setShowMasked] = useState(false);
  const [replyText, setReplyText] = useState('');
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [copiedAwb, setCopiedAwb] = useState(false);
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

  async function handleSyncTms() {
    if (syncing) return;
    setSyncing(true);
    setBanner({ kind: 'ok', text: 'Syncing open NDRs from TMS sandbox… this can take a few seconds.' });
    try {
      const res = await api.syncTms();
      const pageLabel =
        res.start_page && res.end_page
          ? ` (pages ${res.start_page}${res.end_page > res.start_page ? `–${res.end_page}` : ''})`
          : '';
      const moreHint = res.has_more ? ' Click Sync TMS again to fetch more.' : '';
      setBanner({
        kind: 'ok',
        text: `TMS sync complete${pageLabel}: fetched ${res.fetched}, added ${res.created} new NDRs.${moreHint}`,
      });
      await refreshAll();
    } catch (e) {
      setBanner({ kind: 'err', text: `TMS sync failed: ${(e as Error).message}` });
    } finally {
      setSyncing(false);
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
      setBanner({ kind: 'ok', text: `Reminder step: ${formatLabel(res.action)}.` });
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

  function handleCopyAwb(awb: string) {
    void navigator.clipboard?.writeText(awb);
    setCopiedAwb(true);
    setTimeout(() => setCopiedAwb(false), 1500);
  }

  const costPct = metrics?.cost_per_rescued_inr != null
    ? Math.min(100, (metrics.cost_per_rescued_inr / 10) * 100)
    : 0;

  return (
    <>
      <header className="page-header">
        <div>
          <h1 className="page-title">Operations Console</h1>
          <div className="page-subtitle">
            Monitor live COD rescue chats, audit TMS write-backs, and step in with human takeover.
          </div>
        </div>
        <div className="toolbar-group">
          <button className="btn" onClick={() => void handleSyncTms()} disabled={syncing}>
            <RefreshCw size={14} className={syncing ? 'spin' : ''} /> {syncing ? 'Syncing…' : 'Sync TMS'}
          </button>
          <button className="btn btn-primary" onClick={() => void refreshAll(false)} disabled={loading}>
            <RefreshCw size={14} className={loading ? 'spin' : ''} /> Refresh
          </button>
        </div>
      </header>

      <div className="page-content">
        {banner && (
          <div className={`toast ${banner.kind === 'ok' ? 'toast-ok' : 'toast-err'}`}>
            <div className="toast-left">
              {banner.kind === 'ok' ? <CheckCircle2 size={15} /> : <AlertCircle size={15} />}
              <span>{banner.text}</span>
            </div>
            <button className="toast-close" onClick={() => setBanner(null)} aria-label="Dismiss">
              <X size={14} />
            </button>
          </div>
        )}

        {/* KPI Grid */}
        <div className="kpi-grid">
          <div
            className="kpi-card"
            title="Number of failed COD NDRs where the agent sent an opener ÷ total ingested NDRs. Manual baseline was ~35%."
          >
            <div className="kpi-top">
              <span className="kpi-label">Contacted / NDRs</span>
              <span className="kpi-icon"><Users size={13} /></span>
            </div>
            <div className="kpi-value">
              {metrics ? `${metrics.contacted}` : '—'}
              <span style={{ fontSize: 13, fontWeight: 500, color: 'var(--muted)' }}>
                {metrics ? ` / ${metrics.total_ndrs}` : ''}
              </span>
            </div>
            <div className="kpi-sub">
              {metrics ? `${metrics.contact_rate_pct}% reached · baseline 35%` : 'Loading'}
            </div>
          </div>

          <div
            className="kpi-card"
            title="Total conversations completed with a confirmed TMS write-back (rescued orders + confirmed RTOs)."
          >
            <div className="kpi-top">
              <span className="kpi-label">Resolved</span>
              <span className="kpi-icon"><CheckCircle2 size={13} /></span>
            </div>
            <div className="kpi-value">{metrics?.resolved ?? '—'}</div>
            <div className="kpi-sub">
              {metrics ? `${metrics.rescued} rescued · ${metrics.rto_confirmed} RTO` : ''}
            </div>
          </div>

          <div
            className="kpi-card"
            title="Rescued shipments (re-attempt, address update, or prepaid) ÷ total contacted conversations. Pilot target: >70%."
          >
            <div className="kpi-top">
              <span className="kpi-label">Rescued Rate</span>
              <span className="kpi-icon kpi-icon-accent"><TrendingUp size={13} /></span>
            </div>
            <div className="kpi-value">{metrics ? `${metrics.rescued_pct}%` : '—'}</div>
            <div className="mini-progress">
              <div className="mini-progress-fill" style={{ width: `${Math.min(100, metrics?.rescued_pct ?? 0)}%` }} />
            </div>
            <div className="kpi-sub">
              {metrics ? `${metrics.rescued} saved of ${metrics.contacted} · target >70%` : ''}
            </div>
          </div>

          <div
            className="kpi-card"
            title="Median minutes from first NDR outreach until confirmed resolution in the TMS. Pilot target: under 2 hours (120m)."
          >
            <div className="kpi-top">
              <span className="kpi-label">Median Resolve Time</span>
              <span className="kpi-icon"><Clock size={13} /></span>
            </div>
            <div className="kpi-value">
              {metrics?.median_time_to_resolve_minutes != null
                ? `${metrics.median_time_to_resolve_minutes}m`
                : '—'}
            </div>
            <div className="kpi-sub">Outreach → TMS · target &lt;120m</div>
          </div>

          <div
            className="kpi-card"
            title="Total LLM spend across ALL conversations (including non-rescued) ÷ rescued shipments. Finance cap: ₹10.00/rescue."
          >
            <div className="kpi-top">
              <span className="kpi-label">Cost / Rescued</span>
              <span className="kpi-icon"><IndianRupee size={13} /></span>
            </div>
            <div className="kpi-value">
              {metrics?.cost_per_rescued_inr != null
                ? `₹${metrics.cost_per_rescued_inr.toFixed(2)}`
                : '₹0.00'}
            </div>
            <div className="mini-progress">
              <div
                className="mini-progress-fill"
                style={{ width: `${Math.max(metrics?.cost_per_rescued_inr ? 4 : 0, costPct)}%` }}
              />
            </div>
            <div className="kpi-sub">
              {metrics
                ? `Total: ₹${metrics.total_llm_cost_inr.toFixed(2)} ÷ ${metrics.rescued} · Cap ₹10`
                : 'Total ÷ rescued · Cap ₹10'}
            </div>
          </div>

          <div
            className="kpi-card"
            title="Customers opted out via STOP (blocked from future messages) and duplicate TMS writes prevented by Idempotency-Key."
          >
            <div className="kpi-top">
              <span className="kpi-label">Safety &amp; Dedupe</span>
              <span className="kpi-icon"><ShieldCheck size={13} /></span>
            </div>
            <div className="kpi-value">{metrics?.opted_out ?? 0}</div>
            <div className="kpi-sub">
              STOP opt-outs · {metrics?.duplicate_writes_prevented ?? 0} dupes blocked
            </div>
          </div>
        </div>

        {/* Analytics Breakdown */}
        {metrics && metrics.contacted > 0 && (
          <div className="breakdown-grid">
            <BreakdownCard title="By Failure Reason" data={metrics.by_reason} color="#0d9488" />
            <BreakdownCard title="By Language" data={metrics.by_language} color="#2563eb" />
            <BreakdownCard title="By Outcome" data={metrics.by_outcome} color="#16a34a" />
          </div>
        )}

        {/* Filters */}
        <div className="toolbar">
          <div className="toolbar-group">
            <div className="search-wrap">
              <Search size={14} className="search-icon" />
              <input
                className="input"
                aria-label="Search AWB, NDR ID, or brand"
                placeholder="Search AWB, NDR ID, brand..."
                value={filters.q}
                onChange={(e) => setFilters((f) => ({ ...f, q: e.target.value }))}
                onKeyDown={(e) => e.key === 'Enter' && void refreshAll()}
              />
            </div>
            <select
              className="select"
              aria-label="Filter by status"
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
              aria-label="Filter by failure reason"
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
              aria-label="Filter by language"
              value={filters.language}
              onChange={(e) => setFilters((f) => ({ ...f, language: e.target.value }))}
            >
              <option value="all">All Languages</option>
              <option value="en">English</option>
              <option value="hinglish">Hinglish</option>
              <option value="hi">Hindi</option>
              <option value="ta">Tamil</option>
            </select>
          </div>
          <span className="card-meta tnum">
            {conversations.length} chats · {metrics?.needs_ops ?? 0} escalated · {metrics?.human_takeover ?? 0} manual
          </span>
        </div>

        {/* Split Workbench */}
        <div className="ops-grid">
          <div className="card">
            <div className="card-header">
              <span className="card-title">Live Conversations</span>
              <span className="tag tnum">{conversations.length}</span>
            </div>
            <div className="conv-list">
              {conversations.length === 0 ? (
                <div className="empty">
                  <div className="empty-icon"><MessageSquare size={18} /></div>
                  <div>No conversations match this view.</div>
                  <div className="card-meta">
                    Click <strong>Sync TMS</strong> or launch a session in <strong>WhatsApp Demo</strong>.
                  </div>
                </div>
              ) : (
                conversations.map((c) => (
                  <div
                    key={c.id}
                    className={`conv-row ${selectedId === c.id ? 'selected' : ''}`}
                    onClick={() => setSelectedId(c.id)}
                  >
                    <div className="avatar">{initials(c.customer_name_masked)}</div>
                    <div className="conv-body">
                      <div className="conv-row-top">
                        <span className="awb">{c.awb}</span>
                        <span className={`pill pill-${c.status}`}>
                          <span className="pill-dot" />
                          {formatLabel(c.status)}
                        </span>
                      </div>
                      <div className="conv-chips">
                        <span className="tag tag-brand">{c.brand}</span>
                        <span className="tag">{c.language}</span>
                        <span className="tnum">₹{c.cod_amount}</span>
                        <span>· {c.city}</span>
                      </div>
                      <div className="conv-preview">
                        {c.last_message_preview || 'No messages yet'}
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="card">
            {!detail ? (
              <div className="empty" style={{ margin: 'auto 0' }}>
                <div className="empty-icon"><Activity size={18} /></div>
                <div>Select a shipment on the left to inspect its chat, PII masking, and audit timeline.</div>
              </div>
            ) : (
              <>
                <div className="card-header">
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span className="awb" style={{ fontSize: 14.5 }}>{detail.conversation.awb}</span>
                      <button
                        className="btn btn-sm"
                        style={{ height: 24, padding: '0 7px' }}
                        onClick={() => handleCopyAwb(detail.conversation.awb)}
                        title="Copy AWB"
                        aria-label={`Copy AWB ${detail.conversation.awb}`}
                      >
                        {copiedAwb ? <Check size={12} color="#16a34a" /> : <Copy size={12} />}
                      </button>
                      <span className={`pill pill-${detail.conversation.status}`}>
                        <span className="pill-dot" />
                        {formatLabel(detail.conversation.status)}
                      </span>
                    </div>
                    <div className="card-meta" style={{ marginTop: 4 }}>
                      {detail.conversation.brand} · {detail.customer_name} · {detail.customer_phone} · {detail.address_city} {detail.address_pincode}
                    </div>
                  </div>
                  <div className="toolbar-group">
                    <button
                      className={`btn btn-sm ${showMasked ? 'btn-active' : ''}`}
                      onClick={() => setShowMasked((s) => !s)}
                      title="Toggle PII-masked transcript proof"
                    >
                      {showMasked ? <EyeOff size={13} /> : <Eye size={13} />}
                      {showMasked ? 'Masked View' : 'Show Masked PII'}
                    </button>
                    <button
                      className="btn btn-sm btn-warn"
                      onClick={() => void handleRemind()}
                      disabled={detail.conversation.opted_out}
                    >
                      <Bell size={13} /> {detail.conversation.reminder_sent ? 'Escalate' : 'Remind'}
                    </button>
                    <button
                      className={`btn btn-sm ${detail.conversation.human_takeover ? 'btn-primary' : 'btn-danger'}`}
                      onClick={() => void handleTakeoverToggle()}
                    >
                      {detail.conversation.human_takeover ? <Undo2 size={13} /> : <UserCheck size={13} />}
                      {detail.conversation.human_takeover ? 'Release AI' : 'Take Over'}
                    </button>
                  </div>
                </div>

                <div className="inspector-meta-strip">
                  <span>Reason: <strong>{formatLabel(detail.conversation.reason_code)}</strong></span>
                  <span>COD: <strong className="tnum">₹{detail.conversation.cod_amount}</strong></span>
                  <span>Outcome: <strong>{detail.conversation.outcome ? formatLabel(detail.conversation.outcome) : 'Pending'}</strong></span>
                  <span>LLM Cost: <strong className="tnum">₹{detail.total_cost_inr.toFixed(4)}</strong></span>
                </div>

                <div className="subtabs">
                  <button
                    className={`subtab ${inspectorTab === 'chat' ? 'active' : ''}`}
                    onClick={() => setInspectorTab('chat')}
                  >
                    <MessageSquare size={13} /> Conversation ({detail.messages.length})
                  </button>
                  <button
                    className={`subtab ${inspectorTab === 'timeline' ? 'active' : ''}`}
                    onClick={() => setInspectorTab('timeline')}
                  >
                    <Activity size={13} /> Audit Timeline ({detail.timeline.length})
                  </button>
                  <button
                    className={`subtab ${inspectorTab === 'details' ? 'active' : ''}`}
                    onClick={() => setInspectorTab('details')}
                  >
                    <FileJson size={13} /> Shipment Details
                  </button>
                </div>

                {inspectorTab === 'chat' && (
                  <>
                    <div className="wa-canvas" style={{ height: 422 }}>
                      {detail.messages.map((m) => (
                        <div key={m.id} className={`bubble bubble-${m.role}`}>
                          {m.role !== 'customer' && (
                            <div className="bubble-sender">
                              {m.role === 'human_ops' ? 'Ops Desk (Manual)' : 'Dellivery AI'}
                            </div>
                          )}
                          <div>{showMasked ? m.masked_text || m.text : m.text}</div>
                          {Boolean(m.meta?.guardrail) && (
                            <div className="guardrail-badge">
                              <ShieldAlert size={10} /> {formatLabel(String(m.meta.guardrail))}
                            </div>
                          )}
                          <div className="bubble-meta">
                            <span>{m.language.toUpperCase()}</span>
                            <span>{formatTime(m.created_at)}</span>
                          </div>
                        </div>
                      ))}
                    </div>

                    <div className="reply-bar">
                      <input
                        className="input"
                        style={{ flex: 1, background: '#fff' }}
                        placeholder={
                          detail.conversation.opted_out
                            ? 'Customer opted out (STOP) — messaging disabled'
                            : 'Write a manual ops reply (auto-enables human takeover)...'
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
                  </>
                )}

                {inspectorTab === 'timeline' && (
                  <div className="timeline-scroll">
                    {detail.timeline.map((t) => (
                      <div key={t.id} className="tl-item">
                        <div className={timelineDotClass(t.event_type)} />
                        <div className="tl-head">
                          <span className="tl-title">{formatLabel(t.event_type)}</span>
                          <span className="tl-time">{new Date(t.created_at).toLocaleString()}</span>
                        </div>
                        <div className="tl-summary">{t.summary}</div>
                      </div>
                    ))}
                  </div>
                )}

                {inspectorTab === 'details' && (
                  <div className="detail-grid">
                    <div className="kv-grid">
                      <div className="kv-box">
                        <div className="kv-label">NDR ID</div>
                        <div className="kv-val mono">{detail.conversation.ndr_id}</div>
                      </div>
                      <div className="kv-box">
                        <div className="kv-label">Attempt</div>
                        <div className="kv-val tnum">#{detail.conversation.attempt_no}</div>
                      </div>
                      <div className="kv-box">
                        <div className="kv-label">Courier Remark</div>
                        <div className="kv-val">{detail.courier_remark || '—'}</div>
                      </div>
                      <div className="kv-box">
                        <div className="kv-label">Pincode / City</div>
                        <div className="kv-val">{detail.address_pincode} · {detail.address_city}</div>
                      </div>
                    </div>
                    <div className="kv-box">
                      <div className="kv-label">Address (Protected)</div>
                      <div className="kv-val" style={{ fontWeight: 500, color: 'var(--muted)' }}>
                        {detail.address_line1}
                      </div>
                    </div>
                    <div>
                      <div className="kv-label" style={{ marginBottom: 6 }}>
                        Structured Outcome / Pending Action
                      </div>
                      <pre className="json-pre">
                        {JSON.stringify(detail.resolved_payload || detail.pending_action || { status: 'pending' }, null, 2)}
                      </pre>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </>
  );
}
