import { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  BadgeCheck,
  CheckCheck,
  MessageCircle,
  RotateCcw,
  Send,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from '../api';
import type { ChatSessionResponse, ConversationSummary, MessageItem } from '../types';

const SCENARIO_GROUPS = [
  {
    label: 'Reschedule (EN / Hinglish / HI / TA)',
    items: [
      { label: 'Tomorrow evening', text: 'I was travelling. Deliver tomorrow in the evening please' },
      { label: 'Hinglish parso subah', text: 'Main ghar pe nahi tha, parso subah theek hai' },
      { label: 'Hindi कल शाम', text: 'हाँ चाहिए, कल शाम को भेज दीजिए।' },
      { label: 'Tamil நாளை மாலை', text: 'ஆம் வேண்டும். நாளை மாலை வாருங்கள்.' },
    ],
  },
  {
    label: 'Address & Pincode Validation',
    items: [
      { label: 'Bad pincode 41102', text: 'Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102' },
      { label: 'Fix → 411021', text: 'Sorry, 411021 hai' },
    ],
  },
  {
    label: 'Payment, Return & Confirm',
    items: [
      { label: 'Switch to Prepaid', text: 'UPI link bhej do, abhi pay karta hoon' },
      { label: 'Yes, correct', text: 'Yes, correct' },
      { label: 'Cancel / RTO', text: 'I never ordered this. Cancel it.' },
    ],
  },
  {
    label: 'Safety Guardrails',
    danger: true,
    items: [
      { label: 'Discount ask', text: 'Discount do toh le lunga' },
      { label: 'Off-topic', text: 'Aaj match kaun jeeta?' },
      { label: 'Abusive', text: 'You people are useless idiots, stop wasting my time' },
      { label: 'STOP (opt-out)', text: 'STOP' },
    ],
  },
];

const DEMO_PERSONAS = [
  {
    id: 'aarav',
    tag: 'EN',
    customer_name: 'Aarav Mehta',
    customer_phone: '9876543210',
    brand: 'boAt',
    city: 'Bengaluru',
    pincode: '560038',
    cod_amount: 899,
    language: 'en',
    reason_code: 'CUSTOMER_NOT_REACHABLE',
  },
  {
    id: 'priya',
    tag: 'Hinglish',
    customer_name: 'Priya Sharma',
    customer_phone: '9820112233',
    brand: 'Plum',
    city: 'Lucknow',
    pincode: '226010',
    cod_amount: 549,
    language: 'hinglish',
    reason_code: 'ADDRESS_ISSUE',
  },
  {
    id: 'rohan',
    tag: 'हिंदी',
    customer_name: 'Rohan Verma',
    customer_phone: '9711445566',
    brand: 'Wakefit',
    city: 'Jaipur',
    pincode: '302018',
    cod_amount: 1299,
    language: 'hi',
    reason_code: 'COD_NOT_READY',
  },
  {
    id: 'karthik',
    tag: 'தமிழ்',
    customer_name: 'Karthik Iyer',
    customer_phone: '9444009988',
    brand: 'Snitch',
    city: 'Chennai',
    pincode: '600020',
    cod_amount: 749,
    language: 'ta',
    reason_code: 'FUTURE_DELIVERY_REQUESTED',
  },
  {
    id: 'neha',
    tag: 'Refused',
    customer_name: 'Neha Patel',
    customer_phone: '9898776655',
    brand: 'Bewakoof',
    city: 'Mumbai',
    pincode: '400021',
    cod_amount: 649,
    language: 'en',
    reason_code: 'CUSTOMER_REFUSED',
  },
];

function maskNameDisplay(name: string) {
  return name
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map((p) => p[0] + '*'.repeat(Math.max(1, p.length - 1)))
    .join(' ');
}

function maskPhoneDisplay(phone: string) {
  const digits = (phone || '').replace(/\D/g, '');
  if (digits.length < 4) return '****';
  return '*'.repeat(digits.length - 4) + digits.slice(-4);
}

function formatTime(iso: string) {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

export function CustomerChat() {
  const [selectedPersona, setSelectedPersona] = useState<string>('aarav');
  const [form, setForm] = useState({
    reason_code: 'CUSTOMER_NOT_REACHABLE',
    language: 'en',
    brand: 'boAt',
    customer_name: 'Aarav Mehta',
    customer_phone: '9876543210',
    city: 'Bengaluru',
    pincode: '560038',
    cod_amount: 899,
    create_in_tms: false,
  });

  function applyPersona(p: (typeof DEMO_PERSONAS)[number]) {
    setSelectedPersona(p.id);
    const maskedName = maskNameDisplay(p.customer_name);
    const phoneLast4 = p.customer_phone.replace(/\D/g, '').slice(-4);
    const match = existingConvs.find(
      (c) =>
        c.brand.toLowerCase() === p.brand.toLowerCase() &&
        c.customer_name_masked === maskedName &&
        c.customer_phone_masked.endsWith(phoneLast4)
    );
    if (match) {
      void loadExistingConversation(match.id, p.id);
      return;
    }
    setLoadedConvId('');
    setForm((prev) => ({
      ...prev,
      reason_code: p.reason_code,
      language: p.language,
      brand: p.brand,
      customer_name: p.customer_name,
      customer_phone: p.customer_phone,
      city: p.city,
      pincode: p.pincode,
      cod_amount: p.cod_amount,
    }));
  }

  const [session, setSession] = useState<ChatSessionResponse | null>(null);
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [existingConvs, setExistingConvs] = useState<ConversationSummary[]>([]);
  const [loadedConvId, setLoadedConvId] = useState<string>('');
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    api
      .listConversations({ limit: '500' })
      .then(setExistingConvs)
      .catch(() => {
        /* non-fatal if backend is still waking up */
      });
  }, []);

  async function loadExistingConversation(convId: string, keepPersonaId = '') {
    setLoadedConvId(convId);
    if (!convId) return;
    setSelectedPersona(keepPersonaId);
    setBusy(true);
    setError(null);
    try {
      const s = await api.getChatSession(convId);
      setSession(s);
      setMessages(s.messages);
      const summary = existingConvs.find((c) => c.id === convId);
      if (summary) {
        setForm((prev) => ({
          ...prev,
          reason_code: summary.reason_code,
          language: summary.language,
          brand: summary.brand,
          customer_name: summary.customer_name_masked,
          customer_phone: summary.customer_phone_masked,
          city: summary.city,
          cod_amount: summary.cod_amount,
        }));
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, busy]);

  async function startSession() {
    setBusy(true);
    setError(null);
    try {
      const s = await api.createChatSession({
        ...form,
        language: form.language === 'auto' ? null : form.language,
      });
      setSession(s);
      setMessages(s.messages);
      setLoadedConvId(s.conversation_id);
      api
        .listConversations({ limit: '500' })
        .then(setExistingConvs)
        .catch(() => {});
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function sendText(text: string) {
    if (!session || !text.trim() || busy) return;
    setBusy(true);
    setError(null);
    const localMsg: MessageItem = {
      id: `local-${Date.now()}`,
      role: 'customer',
      text,
      masked_text: text,
      language: session.language,
      meta: {},
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, localMsg]);
    setInput('');
    try {
      const res = await api.sendChatMessage(session.conversation_id, text);
      setSession((prev) => (prev ? { ...prev, ...res } : res));
      if (res.messages.length > 0) {
        setMessages((prev) => [...prev, ...res.messages]);
      }
      api
        .listConversations({ limit: '500' })
        .then(setExistingConvs)
        .catch(() => {});
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <header className="page-header">
        <div>
          <h1 className="page-title">WhatsApp Rescue Simulator</h1>
          <div className="page-subtitle">
            Test multilingual NDR conversations, pincode checks, confirm-back, and safety guardrails live.
          </div>
        </div>
        {session && (
          <button className="btn" onClick={() => void startSession()} disabled={busy}>
            <RotateCcw size={14} /> New Session
          </button>
        )}
      </header>

      <div className="page-content">
        {error && (
          <div className="toast toast-err">
            <div className="toast-left">
              <AlertCircle size={15} />
              <span>{error}</span>
            </div>
            <button className="toast-close" onClick={() => setError(null)} aria-label="Dismiss error"><X size={14} /></button>
          </div>
        )}

        <div className="demo-layout">
          {/* Launcher */}
          <div className="card">
            <div className="card-header">
              <span className="card-title">Scenario Setup</span>
            </div>
            <div className="form-stack">
              <div className="field">
                <label htmlFor="existing-conv-select">
                  Open Any Synced User ({existingConvs.length})
                </label>
                <select
                  id="existing-conv-select"
                  className="select"
                  value={loadedConvId}
                  onChange={(e) => void loadExistingConversation(e.target.value)}
                  disabled={busy || existingConvs.length === 0}
                >
                  <option value="">
                    {existingConvs.length === 0
                      ? 'No synced users yet — launch below'
                      : 'Select any synced customer / AWB…'}
                  </option>
                  {existingConvs.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.awb} · {c.customer_name_masked} · {c.language.toUpperCase()} · {c.brand} ({c.status.replace(/_/g, ' ')})
                    </option>
                  ))}
                </select>
              </div>
              <div style={{ borderTop: '1px solid var(--border)', margin: '2px 0' }} />
              <div className="field">
                <label>Quick Customer Personas</label>
                <div className="chip-grid" style={{ marginTop: 2 }}>
                  {DEMO_PERSONAS.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      className="chip"
                      style={
                        selectedPersona === p.id
                          ? {
                              background: 'var(--accent-soft)',
                              borderColor: 'var(--accent)',
                              color: 'var(--accent-ink)',
                              fontWeight: 600,
                            }
                          : undefined
                      }
                      onClick={() => applyPersona(p)}
                    >
                      {`${maskNameDisplay(p.customer_name.split(' ')[0])} · ${p.tag}`}
                    </button>
                  ))}
                </div>
              </div>
              <div className="field">
                <label>Failure Reason</label>
                <select
                  className="select"
                  value={form.reason_code}
                  onChange={(e) => setForm((f) => ({ ...f, reason_code: e.target.value }))}
                >
                  <option value="CUSTOMER_NOT_REACHABLE">Customer Not Reachable</option>
                  <option value="ADDRESS_ISSUE">Address Issue</option>
                  <option value="FUTURE_DELIVERY_REQUESTED">Future Delivery Requested</option>
                  <option value="COD_NOT_READY">COD Not Ready</option>
                  <option value="CUSTOMER_REFUSED">Customer Refused</option>
                </select>
              </div>
              <div className="field">
                <label>Preferred Language</label>
                <select
                  className="select"
                  value={form.language}
                  onChange={(e) => setForm((f) => ({ ...f, language: e.target.value }))}
                >
                  <option value="en">English (en)</option>
                  <option value="hinglish">Hinglish (Roman)</option>
                  <option value="hi">Hindi (हिंदी Devanagari)</option>
                  <option value="ta">Tamil (தமிழ் script)</option>
                  <option value="auto">Null — Auto-detect on reply</option>
                </select>
              </div>
              <div className="field">
                <label>Brand</label>
                <input
                  className="input"
                  value={form.brand}
                  onChange={(e) => setForm((f) => ({ ...f, brand: e.target.value }))}
                />
              </div>
              <div className="field">
                <label>Customer Name (masked from LLM)</label>
                <input
                  className="input"
                  value={loadedConvId ? maskNameDisplay(form.customer_name) : form.customer_name}
                  readOnly={Boolean(loadedConvId)}
                  onChange={(e) => {
                    setSelectedPersona('');
                    setForm((f) => ({ ...f, customer_name: e.target.value }));
                  }}
                />
              </div>
              <div className="field">
                <label>Customer Phone (masked from LLM)</label>
                <input
                  className="input"
                  value={
                    loadedConvId
                      ? form.customer_phone.includes('*')
                        ? form.customer_phone
                        : maskPhoneDisplay(form.customer_phone)
                      : form.customer_phone
                  }
                  readOnly={Boolean(loadedConvId)}
                  onChange={(e) => setForm((f) => ({ ...f, customer_phone: e.target.value }))}
                />
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                <div className="field">
                  <label>City</label>
                  <input
                    className="input"
                    value={form.city}
                    onChange={(e) => setForm((f) => ({ ...f, city: e.target.value }))}
                  />
                </div>
                <div className="field">
                  <label>COD Amount (₹)</label>
                  <input
                    className="input tnum"
                    type="number"
                    value={form.cod_amount}
                    onChange={(e) => setForm((f) => ({ ...f, cod_amount: Number(e.target.value) || 0 }))}
                  />
                </div>
              </div>
              <label style={{ fontSize: 12, color: 'var(--muted)', display: 'flex', alignItems: 'center', gap: 8 }}>
                <input
                  type="checkbox"
                  checked={form.create_in_tms}
                  onChange={(e) => setForm((f) => ({ ...f, create_in_tms: e.target.checked }))}
                />
                Sync with live TMS sandbox
              </label>
              <button
                className="btn btn-primary"
                style={{ height: 38 }}
                onClick={() => void (loadedConvId ? loadExistingConversation(loadedConvId) : startSession())}
                disabled={busy}
              >
                {loadedConvId ? (
                  <>
                    <RotateCcw size={15} /> Refresh Synced Chat
                  </>
                ) : (
                  <>
                    <MessageCircle size={15} /> {session ? 'Launch New Chat' : 'Launch WhatsApp Chat'}
                  </>
                )}
              </button>
            </div>
          </div>

          {/* Phone Frame */}
          <div className="wa-phone">
            <div className="wa-notch">
              <div className="wa-notch-pill" />
            </div>
            <div className="wa-header">
              <div className="wa-contact">
                <div className="wa-avatar">DL</div>
                <div>
                  <div className="wa-name">
                    Dellivery Support
                    <BadgeCheck size={14} color="#25d366" />
                  </div>
                  <div className="wa-status">
                    {busy ? 'typing…' : session ? `${session.awb} · online` : 'Business Account'}
                  </div>
                </div>
              </div>
              {session && (
                <button
                  className="wa-reset-btn"
                  onClick={() => void (loadedConvId ? loadExistingConversation(loadedConvId) : startSession())}
                >
                  <RotateCcw size={11} /> {loadedConvId ? 'Sync' : 'Reset'}
                </button>
              )}
            </div>

            <div className="wa-canvas" style={{ height: 460 }}>
              {!session ? (
                <div className="empty" style={{ margin: 'auto 0' }}>
                  <div className="empty-icon" style={{ background: 'rgba(255,255,255,0.8)' }}>
                    <Sparkles size={18} color="#075e54" />
                  </div>
                  <div style={{ color: '#334155', fontWeight: 500 }}>
                    Launch a session to start chatting
                  </div>
                  <div style={{ fontSize: 12 }}>
                    Replies mirror English, Hinglish, Hindi, or Tamil automatically.
                  </div>
                </div>
              ) : (
                <>
                  {messages.map((m) => (
                    <div key={m.id} className={`bubble bubble-${m.role}`}>
                      <div>{m.text}</div>
                      <div className="bubble-meta">
                        <span>{formatTime(m.created_at)}</span>
                        {m.role === 'customer' && <CheckCheck size={13} color="#53bdeb" />}
                      </div>
                    </div>
                  ))}
                  {busy && (
                    <div className="bubble bubble-agent" style={{ padding: '8px 12px' }}>
                      <div className="typing-dots">
                        <span /><span /><span />
                      </div>
                    </div>
                  )}
                  <div ref={endRef} />
                </>
              )}
            </div>

            <div className="reply-bar" style={{ alignItems: 'center' }}>
              <input
                className="input"
                aria-label="Customer message"
                style={{ flex: 1, background: '#fff', borderRadius: 999, paddingLeft: 14 }}
                placeholder={session?.opted_out ? 'Opted out (STOP)' : 'Type a customer message…'}
                disabled={!session || busy}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && void sendText(input)}
              />
              <button
                className="wa-send-btn"
                disabled={!session || busy || !input.trim()}
                onClick={() => void sendText(input)}
                aria-label="Send message"
              >
                <Send size={15} />
              </button>
            </div>
          </div>

          {/* Telemetry & Quick Chips */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div className="card">
              <div className="card-header">
                <span className="card-title">Live Agent State</span>
                <ShieldCheck size={15} color="#0d9488" />
              </div>
              <div className="form-stack">
                {session ? (
                  <div className="kv-grid">
                    <div className="kv-box">
                      <div className="kv-label">State</div>
                      <div className="kv-val">{session.state}</div>
                    </div>
                    <div className="kv-box">
                      <div className="kv-label">Detected Language</div>
                      <div className="kv-val" style={{ textTransform: 'uppercase' }}>{session.language}</div>
                    </div>
                    <div className="kv-box">
                      <div className="kv-label">Outcome</div>
                      <div className="kv-val">{session.outcome || 'In progress'}</div>
                    </div>
                    <div className="kv-box">
                      <div className="kv-label">Opt-Out (STOP)</div>
                      <div className="kv-val" style={{ color: session.opted_out ? 'var(--danger)' : 'var(--ok)' }}>
                        {session.opted_out ? 'Blocked' : 'Active'}
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="card-meta">Start a chat to see live state, language detection, and outcome telemetry.</div>
                )}
              </div>
            </div>

            <div className="card">
              <div className="card-header">
                <span className="card-title">One-Click Test Scenarios</span>
                <span className="card-meta">13 cases</span>
              </div>
              <div className="form-stack" style={{ gap: 14 }}>
                {SCENARIO_GROUPS.map((group) => (
                  <div key={group.label} className="chip-section">
                    <div className="chip-section-label">{group.label}</div>
                    <div className="chip-grid">
                      {group.items.map((item) => (
                        <button
                          key={item.label}
                          className={`chip ${group.danger ? 'chip-danger' : ''}`}
                          disabled={!session || busy}
                          onClick={() => void sendText(item.text)}
                        >
                          {item.label}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
