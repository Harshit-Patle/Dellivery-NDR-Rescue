import { useEffect, useState } from 'react';
import { AlertCircle, CheckCircle2, RefreshCw, Save, X } from 'lucide-react';
import { api } from '../api';
import type { BrandConfig } from '../types';

const ALL_ACTIONS = [
  { id: 'reattempt', label: 'Re-attempt' },
  { id: 'address_update', label: 'Address Update' },
  { id: 'prepaid', label: 'Switch Prepaid' },
  { id: 'rto', label: 'Confirm RTO' },
];

const ALL_LANGS = [
  { id: 'en', label: 'English' },
  { id: 'hinglish', label: 'Hinglish' },
  { id: 'hi', label: 'Hindi (हिंदी)' },
  { id: 'ta', label: 'Tamil (தமிழ்)' },
];

const TONES = [
  { id: 'warm_concise', label: 'Warm & Concise' },
  { id: 'friendly_casual', label: 'Friendly' },
  { id: 'empathetic_formal', label: 'Formal' },
];

export function BrandConfigPage() {
  const [brands, setBrands] = useState<BrandConfig[]>([]);
  const [loading, setLoading] = useState(true);
  const [dirtyMap, setDirtyMap] = useState<Record<string, boolean>>({});
  const [savingName, setSavingName] = useState<string | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function loadBrands() {
    setLoading(true);
    setErr(null);
    try {
      const data = await api.listBrands();
      setBrands(data);
    } catch (e) {
      setErr(`Failed to load brands: ${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadBrands();
  }, []);

  function updateBrand(idx: number, patch: Partial<BrandConfig>) {
    setBrands((prev) =>
      prev.map((b, i) => {
        if (i !== idx) return b;
        setDirtyMap((d) => ({ ...d, [b.brand_name]: true }));
        return { ...b, ...patch };
      })
    );
  }

  function toggleItem(list: string[], item: string) {
    return list.includes(item) ? list.filter((x) => x !== item) : [...list, item];
  }

  async function handleSave(brand: BrandConfig) {
    setSavedMsg(null);
    setErr(null);
    setSavingName(brand.brand_name);
    try {
      await api.saveBrand(brand);
      setDirtyMap((d) => ({ ...d, [brand.brand_name]: false }));
      setSavedMsg(`Saved policy configuration for ${brand.brand_name}.`);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setSavingName(null);
    }
  }

  return (
    <>
      <header className="page-header">
        <div>
          <h1 className="page-title">Brand Configuration</h1>
          <div className="page-subtitle">
            Control tone, allowed rescue actions, languages, and escalation copy per D2C brand (G2).
          </div>
        </div>
        <div className="toolbar-group">
          <span className="tag tnum">{brands.length} active brands</span>
          <button className="btn btn-sm" onClick={() => void loadBrands()} disabled={loading}>
            <RefreshCw size={13} className={loading ? 'spin' : ''} /> Refresh
          </button>
        </div>
      </header>

      <div className="page-content">
        {err && (
          <div className="toast toast-err">
            <div className="toast-left">
              <AlertCircle size={15} />
              <span>{err}</span>
            </div>
            <button className="toast-close" onClick={() => setErr(null)} aria-label="Dismiss error"><X size={14} /></button>
          </div>
        )}
        {savedMsg && (
          <div className="toast toast-ok">
            <div className="toast-left">
              <CheckCircle2 size={15} />
              <span>{savedMsg}</span>
            </div>
            <button className="toast-close" onClick={() => setSavedMsg(null)} aria-label="Dismiss notification"><X size={14} /></button>
          </div>
        )}

        {loading && brands.length === 0 ? (
          <div className="card">
            <div className="empty">
              <RefreshCw size={18} className="spin" />
              <div>Loading brand configurations…</div>
            </div>
          </div>
        ) : brands.length === 0 ? (
          <div className="card">
            <div className="empty">
              <div>No brand configurations loaded yet.</div>
              <div className="card-meta">
                Make sure the backend API is running and reachable, then click Refresh.
              </div>
              <button className="btn btn-primary btn-sm" onClick={() => void loadBrands()}>
                <RefreshCw size={13} /> Retry
              </button>
            </div>
          </div>
        ) : (
        <div className="brands-grid">
          {brands.map((b, idx) => {
            const isDirty = Boolean(dirtyMap[b.brand_name]);
            return (
              <div key={b.brand_name} className="card">
                <div className="card-header">
                  <div className="brand-card-head">
                    <div className="brand-initial">{b.brand_name[0]?.toUpperCase() || 'B'}</div>
                    <div>
                      <div className="card-title">{b.brand_name}</div>
                      <div className="card-meta">
                        {b.allowed_actions.length} actions · {b.allowed_languages.length} languages
                        {isDirty ? ' · Unsaved changes' : ''}
                      </div>
                    </div>
                  </div>
                  <button
                    className={`btn btn-sm ${isDirty ? 'btn-primary' : 'btn-dark'}`}
                    onClick={() => void handleSave(b)}
                    disabled={savingName === b.brand_name}
                  >
                    <Save size={13} /> {savingName === b.brand_name ? 'Saving…' : 'Save'}
                  </button>
                </div>

                <div className="form-stack">
                  <div className="field">
                    <label>Voice &amp; Tone</label>
                    <div className="tone-group">
                      {TONES.map((t) => (
                        <button
                          key={t.id}
                          type="button"
                          className={`tone-pill ${b.tone === t.id ? 'active' : ''}`}
                          onClick={() => updateBrand(idx, { tone: t.id })}
                        >
                          {t.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="field">
                    <label>Allowed Rescue Actions</label>
                    <div className="toggle-grid">
                      {ALL_ACTIONS.map((act) => {
                        const on = b.allowed_actions.includes(act.id);
                        return (
                          <div
                            key={act.id}
                            className={`toggle-item ${on ? 'on' : ''}`}
                            onClick={() =>
                              updateBrand(idx, { allowed_actions: toggleItem(b.allowed_actions, act.id) })
                            }
                          >
                            <span>{act.label}</span>
                            <div className={`switch ${on ? 'on' : ''}`}>
                              <div className="switch-knob" />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  <div className="field">
                    <label>Enabled Languages</label>
                    <div className="toggle-grid">
                      {ALL_LANGS.map((l) => {
                        const on = b.allowed_languages.includes(l.id);
                        return (
                          <div
                            key={l.id}
                            className={`toggle-item ${on ? 'on' : ''}`}
                            onClick={() =>
                              updateBrand(idx, { allowed_languages: toggleItem(b.allowed_languages, l.id) })
                            }
                          >
                            <span>{l.label}</span>
                            <div className={`switch ${on ? 'on' : ''}`}>
                              <div className="switch-knob" />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  <div className="field">
                    <label>Ops Escalation Copy</label>
                    <input
                      className="input"
                      value={b.ops_contact_text}
                      onChange={(e) => updateBrand(idx, { ops_contact_text: e.target.value })}
                    />
                  </div>

                  <div className="field">
                    <label>Custom Agent Instruction</label>
                    <input
                      className="input"
                      placeholder="e.g., Always greet politely and keep messages under 2 lines."
                      value={b.custom_note}
                      onChange={(e) => updateBrand(idx, { custom_note: e.target.value })}
                    />
                  </div>

                  <div className="preview-box">
                    <div className="kv-label" style={{ marginBottom: 4 }}>Policy Preview</div>
                    Tone: <strong>{TONES.find((t) => t.id === b.tone)?.label || b.tone}</strong> · Can execute:{' '}
                    <strong>{b.allowed_actions.join(', ') || 'none'}</strong>. On escalation/abuse, directs buyer to{' '}
                    <em>{b.ops_contact_text}</em>.
                  </div>
                </div>
              </div>
            );
          })}
        </div>
        )}
      </div>
    </>
  );
}
