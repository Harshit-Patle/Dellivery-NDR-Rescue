import { useEffect, useState } from 'react';
import { Save } from 'lucide-react';
import { api } from '../api';
import type { BrandConfig } from '../types';

const ALL_ACTIONS = ['reattempt', 'address_update', 'prepaid', 'rto'];
const ALL_LANGS = ['en', 'hinglish', 'hi', 'ta'];

export function BrandConfigPage() {
  const [brands, setBrands] = useState<BrandConfig[]>([]);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api
      .listBrands()
      .then(setBrands)
      .catch((e) => setErr((e as Error).message));
  }, []);

  function updateBrand(idx: number, patch: Partial<BrandConfig>) {
    setBrands((prev) => prev.map((b, i) => (i === idx ? { ...b, ...patch } : b)));
  }

  function toggleItem(list: string[], item: string) {
    return list.includes(item) ? list.filter((x) => x !== item) : [...list, item];
  }

  async function handleSave(brand: BrandConfig) {
    setSavedMsg(null);
    setErr(null);
    try {
      await api.saveBrand(brand);
      setSavedMsg(`Saved configuration for ${brand.brand_name}.`);
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  return (
    <div className="page">
      {err && <div className="banner-error">{err}</div>}
      {savedMsg && <div className="banner-ok">{savedMsg}</div>}
      <div style={{ marginBottom: 14 }}>
        <h2 style={{ margin: '0 0 4px', fontSize: 18 }}>Per-Brand Agent Configuration (G2)</h2>
        <div style={{ fontSize: 13, color: 'var(--muted)' }}>
          Customize tone, allowed rescue actions, and supported languages per D2C brand.
        </div>
      </div>
      <div className="brands-grid">
        {brands.map((b, idx) => (
          <div key={b.brand_name} className="panel">
            <div className="panel-header">
              <span className="panel-title">{b.brand_name}</span>
              <button className="btn btn-primary" onClick={() => void handleSave(b)}>
                <Save size={14} /> Save
              </button>
            </div>
            <div className="form-grid">
              <div className="field">
                <label>Tone</label>
                <select
                  className="select"
                  value={b.tone}
                  onChange={(e) => updateBrand(idx, { tone: e.target.value })}
                >
                  <option value="warm_concise">Warm &amp; Concise</option>
                  <option value="friendly_casual">Friendly &amp; Casual</option>
                  <option value="empathetic_formal">Empathetic &amp; Formal</option>
                </select>
              </div>
              <div className="field">
                <label>Allowed Actions</label>
                <div className="check-row">
                  {ALL_ACTIONS.map((act) => (
                    <label key={act} style={{ fontWeight: 400, display: 'flex', alignItems: 'center', gap: 5 }}>
                      <input
                        type="checkbox"
                        checked={b.allowed_actions.includes(act)}
                        onChange={() => updateBrand(idx, { allowed_actions: toggleItem(b.allowed_actions, act) })}
                      />
                      {act}
                    </label>
                  ))}
                </div>
              </div>
              <div className="field">
                <label>Allowed Languages</label>
                <div className="check-row">
                  {ALL_LANGS.map((l) => (
                    <label key={l} style={{ fontWeight: 400, display: 'flex', alignItems: 'center', gap: 5 }}>
                      <input
                        type="checkbox"
                        checked={b.allowed_languages.includes(l)}
                        onChange={() => updateBrand(idx, { allowed_languages: toggleItem(b.allowed_languages, l) })}
                      />
                      {l}
                    </label>
                  ))}
                </div>
              </div>
              <div className="field">
                <label>Escalation / Ops Contact Copy</label>
                <input
                  className="input"
                  value={b.ops_contact_text}
                  onChange={(e) => updateBrand(idx, { ops_contact_text: e.target.value })}
                />
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
