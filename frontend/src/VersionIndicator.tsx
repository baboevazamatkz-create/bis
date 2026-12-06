import { useEffect, useRef, useState } from 'react';
import './VersionIndicator.css';

type Build = { sha: string | null; built_at: string | null; release: string | null; dirty: boolean | null };
declare const __BIS_BUILD__: Build;
const unknown: Build = { sha: null, built_at: null, release: null, dirty: null };

function validBuild(value: unknown): Build {
  if (!value || typeof value !== 'object') return unknown;
  const data = value as Partial<Build>;
  return {
    sha: typeof data.sha === 'string' && /^[0-9a-f]{40}$/i.test(data.sha) ? data.sha.toLowerCase() : null,
    built_at: typeof data.built_at === 'string' && /T.*(?:Z|[+-]\d{2}:\d{2})$/.test(data.built_at)
      && !Number.isNaN(Date.parse(data.built_at)) ? new Date(data.built_at).toISOString() : null,
    release: typeof data.release === 'string' && data.release.length <= 120
      && !/[\x00-\x1f\\/]/.test(data.release) ? data.release : null,
    dirty: typeof data.dirty === 'boolean' ? data.dirty : null,
  };
}

const frontend = validBuild(__BIS_BUILD__);
const display = (value: string | null) => value || 'неизвестно';
const changes = (value: boolean | null) => value === null ? 'неизвестно' : value ? 'есть' : 'нет';

export default function VersionIndicator({ standalone = false }: { standalone?: boolean }) {
  const footer = useRef<HTMLElement>(null);
  useEffect(() => {
    const element = footer.current;
    if (!element) return;
    const observer = new ResizeObserver(() => document.documentElement.style.setProperty(
      '--bis-version-height', element.getBoundingClientRect().height + 'px'));
    observer.observe(element);
    return () => { observer.disconnect(); document.documentElement.style.removeProperty('--bis-version-height'); };
  }, []);
  const [backend, setBackend] = useState<Build>(unknown);
  const [status, setStatus] = useState('');
  const [fetchError, setFetchError] = useState(false);
  const mismatch = !!frontend.sha && !!backend.sha && frontend.sha !== backend.sha;
  useEffect(() => {
    if (standalone) return;
    let active = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    void fetch('/api/version', { cache: 'no-store', signal: controller.signal, credentials: 'same-origin' })
      .then(async response => {
        if (!response.ok) throw new Error('version');
        const build = validBuild(await response.json());
        if (active) { setBackend(build); setFetchError(false); }
      }).catch(() => { if (active) setFetchError(true); }).finally(() => clearTimeout(timeout));
    return () => { active = false; controller.abort(); clearTimeout(timeout); };
  }, [standalone]);
  const displayedSha = standalone ? frontend.sha : backend.sha;
  const diagnostics = [
    'BIS',
    'Frontend SHA: ' + display(frontend.sha),
    'Сборка интерфейса: ' + display(frontend.built_at),
    'Релиз интерфейса: ' + display(frontend.release),
    'Незакоммиченные изменения интерфейса: ' + changes(frontend.dirty),
    ...(!standalone ? [
      'Backend SHA: ' + display(backend.sha),
      'Сборка сервера: ' + display(backend.built_at),
      'Релиз сервера: ' + display(backend.release),
      'Незакоммиченные изменения сервера: ' + changes(backend.dirty),
    ] : []),
  ].join('\n');
  async function copy() {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(diagnostics);
      } else {
        const element = document.createElement('textarea');
        element.value = diagnostics;
        element.style.position = 'fixed';
        element.style.opacity = '0';
        document.body.appendChild(element);
        try {
          element.select();
          if (!document.execCommand('copy')) throw new Error('copy');
        } finally { element.remove(); }
      }
      setStatus('Скопировано');
    } catch { setStatus('Не удалось скопировать. Выделите сведения ниже.'); }
  }
  return <footer ref={footer} className="version-footer">
    {mismatch && <span className="version-warning" role="status">Версии интерфейса и сервера различаются. Обновите страницу</span>}
    <details className="version-details">
      <summary title={standalone ? 'Версия интерфейса' : 'Версии запущенного интерфейса и сервера'}>
        {displayedSha ? 'Версия: ' + displayedSha.slice(0, 8) : 'Версия неизвестна'}
        {(backend.dirty || frontend.dirty) && ' · с изменениями'}
      </summary>
      <div className="version-panel">
        <strong>Запущенная версия BIS</strong>
        {fetchError && <p>Версия сервера недоступна.</p>}
        <pre>{diagnostics}</pre>
        <button type="button" className="btn small" onClick={() => void copy()}>Скопировать</button>
        <span className="small" role="status">{status}</span>
      </div>
    </details>
  </footer>;
}
