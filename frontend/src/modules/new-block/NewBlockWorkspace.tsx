import { useEffect, useState } from 'react';
import Icon from '../../components/Icon';
import VersionIndicator from '../../VersionIndicator';

// Independent entry point; no synthetic authentication, API, or project data.
// Future functionality belongs here and is shared by static and Windows builds.
export default function NewBlockWorkspace() {
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem('bis:theme') === 'dark' ? 'dark' : 'light'; }
    catch { return 'light'; }
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('bis:theme', theme); } catch { /* optional */ }
  }, [theme]);

  return <div className="layout new-block-workspace">
    <a className="skip-link" href="#main-content">Перейти к содержимому</a>
    <main className="main">
      <header className="app-header">
        <div className="header-location">
          <strong className="header-page">BIS</strong><span className="header-divider">/</span>
          <span className="header-page">Новый блок</span>
        </div>
        <button className="icon-button" aria-label={theme === 'dark' ? 'Светлая тема' : 'Тёмная тема'}
          onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
          <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={18} />
        </button>
      </header>
      <div id="main-content" tabIndex={-1} className="page-content">
        <div className="page-head"><h1>Новый блок</h1></div>
        <section className="panel" aria-label="Состояние разработки">
          <h2>Основа подготовлена</h2>
          <p className="muted">Здесь появится рабочее пространство после согласования назначения и первого сценария.</p>
        </section>
      </div>
      <VersionIndicator standalone />
    </main>
  </div>;
}
