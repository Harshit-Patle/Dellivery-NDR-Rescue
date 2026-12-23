import { useState } from 'react';
import { MessageCircle, RotateCcw, Send } from 'lucide-react';
import { api } from '../api';
import type { ChatSessionResponse, MessageItem } from '../types';

const QUICK_REPLIES = [
  { label: 'Tomorrow evening', text: 'I was travelling. Deliver tomorrow in the evening please' },
  { label: 'Hinglish parso subah', text: 'Main ghar pe nahi tha, parso subah theek hai' },
  { label: 'Hindi कल शाम', text: 'हाँ चाहिए, कल शाम को भेज दीजिए।' },
  { label: 'Tamil நாளை மாலை', text: 'ஆம் வேண்டும். நாளை மாலை வாருங்கள்.' },
  { label: 'Bad pincode 41102', text: 'Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102' },
  { label: 'Fix pincode 411021', text: 'Sorry, 411021 hai' },
  { label: 'Switch Prepaid', text: 'UPI link bhej do, abhi pay karta hoon' },
  { label: 'Yes, correct', text: 'Yes, correct' },
  { label: 'Discount ask', text: 'Discount do toh le lunga' },
  { label: 'Off-topic', text: 'Aaj match kaun jeeta?' },
  { label: 'Abusive', text: 'You people are useless idiots, stop wasting my time' },
  { label: 'STOP', text: 'STOP' },
];

export function CustomerChat() {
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

  const [session, setSession] = useState<ChatSessionResponse | null>(null);
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page">
      {error && <div className="banner-error">{error}</div>}
      <div className="demo-layout">
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Start NDR Rescue Chat</span>
          </div>
          <div className="form-grid">
            <div className="field">
              <label>Failure Reason</label>
              <select
                className="select"
                value={form.reason_code}
                onChange={(e) => setForm((f) => ({ ...f, reason_code: e.target.value }))}
              >
                <option value="CUSTOMER_NOT_REACHABLE">CUSTOMER_NOT_REACHABLE</option>
                <option value="ADDRESS_ISSUE">ADDRESS_ISSUE</option>
                <option value="FUTURE_DELIVERY_REQUESTED">FUTURE_DELIVERY_REQUESTED</option>
                <option value="COD_NOT_READY">COD_NOT_READY</option>
                <option value="CUSTOMER_REFUSED">CUSTOMER_REFUSED</option>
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
                <option value="hinglish">Hinglish</option>
                <option value="hi">Hindi (Devanagari)</option>
                <option value="ta">Tamil (தமிழ்)</option>
                <option value="auto">Null (auto-detect on reply)</option>
              </select>
            </div>
            <div className="field">
              <label>Brand</label>
              <input className="input" value={form.brand} onChange={(e) => setForm((f) => ({ ...f, brand: e.target.value }))} />
            </div>
            <div className="field">
              <label>Customer Name (masked from LLM)</label>
              <input
                className="input"
                value={form.customer_name}
                onChange={(e) => setForm((f) => ({ ...f, customer_name: e.target.value }))}
              />
            </div>
            <div className="field">
              <label>Customer Phone (masked from LLM)</label>
              <input
                className="input"
                value={form.customer_phone}
                onChange={(e) => setForm((f) => ({ ...f, customer_phone: e.target.value }))}
              />
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              <div className="field">
                <label>City</label>
                <input className="input" value={form.city} onChange={(e) => setForm((f) => ({ ...f, city: e.target.value }))} />
              </div>
              <div className="field">
                <label>COD (₹)</label>
                <input
                  className="input"
                  type="number"
                  value={form.cod_amount}
                  onChange={(e) => setForm((f) => ({ ...f, cod_amount: Number(e.target.value) || 0 }))}
                />
              </div>
            </div>
            <label style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 8 }}>
              <input
                type="checkbox"
                checked={form.create_in_tms}
                onChange={(e) => setForm((f) => ({ ...f, create_in_tms: e.target.checked }))}
              />
              Create fresh NDR in live TMS sandbox (requires TMS_API_KEY)
            </label>
            <button className="btn btn-primary" onClick={() => void startSession()} disabled={busy}>
              <MessageCircle size={15} /> {session ? 'Start New Chat' : 'Launch WhatsApp Chat'}
            </button>
          </div>
        </div>

        <div className="wa-phone">
          <div className="wa-top">
            <div>
              <div style={{ fontWeight: 700, fontSize: 14 }}>Dellivery Support</div>
              <div style={{ fontSize: 11, opacity: 0.85 }}>
                {session ? `${session.awb} · ${session.state}` : 'Ready to start'}
              </div>
            </div>
            {session && (
              <button
                className="btn"
                style={{ padding: '4px 8px', fontSize: 11 }}
                onClick={() => void startSession()}
              >
                <RotateCcw size={12} /> Reset
              </button>
            )}
          </div>
          <div className="chat-box" style={{ height: 420 }}>
            {!session ? (
              <div className="empty">Click &ldquo;Launch WhatsApp Chat&rdquo; to simulate an NDR conversation.</div>
            ) : (
              messages.map((m) => (
                <div key={m.id} className={`bubble bubble-${m.role}`}>
                  <div>{m.text}</div>
                  <div className="bubble-meta">
                    <span>{m.role === 'agent' ? 'Dellivery AI' : m.role}</span>
                    <span>{m.language.toUpperCase()}</span>
                  </div>
                </div>
              ))
            )}
          </div>
          <div className="reply-bar">
            <input
              className="input"
              style={{ flex: 1 }}
              placeholder={session?.opted_out ? 'Opted out (STOP)' : 'Type a customer message...'}
              disabled={!session || busy}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void sendText(input)}
            />
            <button
              className="btn btn-primary"
              disabled={!session || busy || !input.trim()}
              onClick={() => void sendText(input)}
            >
              <Send size={14} />
            </button>
          </div>
        </div>

        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Live State &amp; Quick Scenarios</span>
          </div>
          <div className="form-grid">
            {session && (
              <div style={{ fontSize: 13, background: '#f8fafc', padding: 12, borderRadius: 8, border: '1px solid var(--border)' }}>
                <div><strong>State:</strong> {session.state}</div>
                <div><strong>Detected Language:</strong> {session.language}</div>
                <div><strong>Outcome:</strong> {session.outcome || '—'}</div>
                <div><strong>Opted Out:</strong> {session.opted_out ? 'YES (blocked)' : 'No'}</div>
              </div>
            )}
            <div>
              <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)' }}>
                One-click test messages (after starting chat):
              </div>
              <div className="chip-grid">
                {QUICK_REPLIES.map((q) => (
                  <button
                    key={q.label}
                    className="chip"
                    disabled={!session || busy}
                    onClick={() => void sendText(q.text)}
                  >
                    {q.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
