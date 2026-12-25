import { useState } from 'react';
import { LayoutDashboard, MessageSquare, ShieldCheck, SlidersHorizontal, Truck } from 'lucide-react';
import { OpsConsole } from './pages/OpsConsole';
import { CustomerChat } from './pages/CustomerChat';
import { BrandConfigPage } from './pages/BrandConfigPage';

type Tab = 'ops' | 'chat' | 'brands';

export default function App() {
  const [tab, setTab] = useState<Tab>('ops');

  return (
    <div className="app-layout">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <div className="logo-mark">
            <Truck size={18} />
          </div>
          <div className="brand-text">
            <span className="brand-name">Dellivery</span>
            <span className="brand-sub">NDR Rescue Console</span>
          </div>
        </div>

        <div className="sidebar-section">
          <div className="sidebar-label">Workspace</div>
          <nav className="side-nav" aria-label="Primary navigation">
            <button
              className={`side-link ${tab === 'ops' ? 'active' : ''}`}
              onClick={() => setTab('ops')}
            >
              <LayoutDashboard size={16} />
              <span>Ops Console</span>
              <span className="side-link-meta">M5</span>
            </button>
            <button
              className={`side-link ${tab === 'chat' ? 'active' : ''}`}
              onClick={() => setTab('chat')}
            >
              <MessageSquare size={16} />
              <span>WhatsApp Demo</span>
              <span className="side-link-meta">M3</span>
            </button>
            <button
              className={`side-link ${tab === 'brands' ? 'active' : ''}`}
              onClick={() => setTab('brands')}
            >
              <SlidersHorizontal size={16} />
              <span>Brand Config</span>
              <span className="side-link-meta">G2</span>
            </button>
          </nav>
        </div>

        <div className="sidebar-footer">
          <div className="status-card">
            <div className="status-row">
              <span className="pulse-dot" />
              <span>Pilot Active</span>
            </div>
            <div className="status-sub">
              EN · Hinglish · हिंदी · தமிழ்
              <br />
              Idempotent TMS writes
            </div>
          </div>
          <div className="status-card" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <ShieldCheck size={16} color="#0d9488" />
            <div className="status-sub" style={{ marginTop: 0 }}>
              <strong style={{ color: '#09090b' }}>PII Masking On</strong>
              <br />
              Zero phones/addrs in LLM
            </div>
          </div>
        </div>
      </aside>

      <main className="main-area">
        <div className="mobile-bar">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 700 }}>
            <div className="logo-mark" style={{ width: 28, height: 28 }}>
              <Truck size={15} />
            </div>
            <span>Dellivery NDR</span>
          </div>
          <div style={{ display: 'flex', gap: 4 }}>
            <button className={`btn btn-sm ${tab === 'ops' ? 'btn-active' : ''}`} onClick={() => setTab('ops')}>
              Ops
            </button>
            <button className={`btn btn-sm ${tab === 'chat' ? 'btn-active' : ''}`} onClick={() => setTab('chat')}>
              Chat
            </button>
            <button className={`btn btn-sm ${tab === 'brands' ? 'btn-active' : ''}`} onClick={() => setTab('brands')}>
              Brands
            </button>
          </div>
        </div>

        {tab === 'ops' && <OpsConsole />}
        {tab === 'chat' && <CustomerChat />}
        {tab === 'brands' && <BrandConfigPage />}
      </main>
    </div>
  );
}
