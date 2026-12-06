import { PROJECT_KEY, validateProject } from './project-data.js';
export const ACTS_ORIGIN = 'https://bis-act-workbench.atomicbrink3.chatgpt.site';
export const SCHEME_ORIGIN = 'https://bis-new-workspace.atomicbrink3.chatgpt.site';
const PREFIX = 'bis:project:';
export function listenForProject({ win = window, allowedOrigin = SCHEME_ORIGIN, onUpdate }) {
  let session = '', revision = 0;
  const receive = event => {
    if (event.origin !== allowedOrigin || !win.opener || event.source !== win.opener) return;
    const message = event.data;
    if (!message || typeof message !== 'object' || typeof message.session !== 'string' || !/^[a-zA-Z0-9-]{10,100}$/.test(message.session)) return;
    if (message.type === PREFIX + 'hello') {
      if (session !== message.session) { session = message.session; revision = 0; }
      event.source.postMessage({ type: PREFIX + 'ready', session }, allowedOrigin); return;
    }
    if (message.type !== PREFIX + 'update' || message.session !== session || !Number.isSafeInteger(message.revision) || message.revision <= revision) return;
    try {
      const blocks = validateProject(message.blocks);
      let stored = true;
      try { win.localStorage.setItem(PROJECT_KEY, JSON.stringify(blocks)); } catch { stored = false; }
      revision = message.revision;
      onUpdate(blocks, stored);
      event.source.postMessage({ type: PREFIX + 'saved', session, revision, stored }, allowedOrigin);
    } catch { event.source.postMessage({ type: PREFIX + 'error', session }, allowedOrigin); }
  };
  const storage = event => {
    if (event.key !== PROJECT_KEY || !event.newValue) return;
    try { onUpdate(validateProject(JSON.parse(event.newValue)), true); } catch { /* invalid source is ignored */ }
  };
  win.addEventListener('message', receive); win.addEventListener('storage', storage);
  return () => { win.removeEventListener('message', receive); win.removeEventListener('storage', storage); };
}
export function createActsLink({ win = window, actsOrigin = ACTS_ORIGIN, getBlocks, onStatus }) {
  let peer = null, ready = false, session = '', revision = 0, timer, attempts = 0;
  const update = () => {
    if (!ready || !peer || peer.closed) return;
    peer.postMessage({ type: PREFIX + 'update', session, revision: ++revision, blocks: getBlocks() }, actsOrigin);
  };
  const receive = event => {
    if (event.origin !== actsOrigin || !peer || event.source !== peer || event.data?.session !== session) return;
    if (event.data.type === PREFIX + 'ready') { ready = true; win.clearInterval(timer); update(); }
    if (event.data.type === PREFIX + 'saved' && event.data.revision === revision) onStatus(event.data.stored ? 'Данные переданы в блок ИД' : 'Данные переданы. В блоке ИД хранение доступно только до закрытия вкладки.');
    if (event.data.type === PREFIX + 'error') onStatus('Блок ИД отклонил данные схемы.');
  };
  win.addEventListener('message', receive);
  return {
    open() {
      if (win.location.origin === actsOrigin) { win.location.assign('/'); return; }
      if (peer && !peer.closed && ready) { update(); peer.focus(); return; }
      win.clearInterval(timer); ready = false; revision = 0; attempts = 0; session = win.crypto.randomUUID();
      peer = win.open(actsOrigin + '/?from=structure', '_blank');
      if (!peer) { onStatus('Разрешите открытие вкладки блока ИД в браузере.'); return; }
      onStatus('Передаю данные в блок ИД…');
      const hello = () => {
        if (!peer || peer.closed || ++attempts > 60) { win.clearInterval(timer); onStatus('Вкладки не связались. В блоке ИД можно импортировать данные схемы из файла.'); return; }
        peer.postMessage({ type: PREFIX + 'hello', session }, actsOrigin);
      };
      timer = win.setInterval(hello, 500); hello();
    }, update,
    dispose() { win.clearInterval(timer); win.removeEventListener('message', receive); },
  };
}
