import { useState } from 'react';
import { LayoutDashboard, MessageSquare, Settings } from 'lucide-react';
import { OpsConsole } from './pages/OpsConsole';
import { CustomerChat } from './pages/CustomerChat';
import { BrandConfigPage } from './pages/BrandConfigPage';

type Tab = 'ops' | 'chat' | 'brands';

export default function App() {
  const [tab, setTab] = useState<Tab>('ops');

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-mark">
          <span>Dellivery NDR Rescue</span>
          <span className="brand-badge">PILOT v1.1</span>
        </div>
        <nav className="nav-tabs">
          <button className={`nav-tab ${tab === 'ops' ? 'active' : ''}`} onClick={() => setTab('ops')}>
            <LayoutDashboard size={15} /> Ops Console
          </button>
          <button className={`nav-tab ${tab === 'chat' ? 'active' : ''}`} onClick={() => setTab('chat')}>
            <MessageSquare size={15} /> WhatsApp Chat Demo
          </button>
          <button className={`nav-tab ${tab === 'brands' ? 'active' : ''}`} onClick={() => setTab('brands')}>
            <Settings size={15} /> Brand Config
          </button>
        </nav>
      </header>

      {tab === 'ops' && <OpsConsole />}
      {tab === 'chat' && <CustomerChat />}
      {tab === 'brands' && <BrandConfigPage />}
    </div>
  );
}
