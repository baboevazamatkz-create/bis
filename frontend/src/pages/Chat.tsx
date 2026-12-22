import { Claims, RuleReview } from './Verification';
import { useEffect, useRef, useState, type ReactNode } from "react";
import { activeProject, api, download, fetchBlob, openFile, streamChat, type ChatReply, type Citation, type DocRef } from "../api";
import Icon from "../components/Icon";
import SiteDrawing from "../components/SiteDrawing";
import RecentFiles from "../components/RecentFiles";
import { PTO_SUGGESTIONS } from "../modules/executive/config";
import { takeAssistantTask } from '../modules/executive/assistantTask';
import { navigate } from '../modules/navigation';

interface Msg {
  role: "user" | "assistant";
  content: string;
  agent?: string | null;
  meta?: Partial<ChatReply> & { routed_by?: string };
}

interface Agent {
  name: string;
  title: string;
  description: string;
}

const evidenceField: Record<string, string> = {
  builder: 'Подрядчик', designer: 'Проектировщик', performer: 'Исполнитель', next_works: 'Последующие работы',
  period: 'Период работ', date: 'Дата акта', attachments: 'Приложения', tests: 'Испытания', aosr_refs: 'Акты скрытых работ',
  permit: 'Разрешение на нагружение', copies: 'Число экземпляров', object: 'Объект', developer: 'Застройщик (Заказчик)', works: 'Работы', project_docs: 'Рабочая документация',
  work_start: 'Начало работ', work_end: 'Окончание работ', materials: 'Материалы', executive_docs: 'Исполнительные документы',
  norms: 'Нормативные основания', representative_builder: 'Представитель подрядчика',
  representative_developer_control: 'Строительный контроль заказчика', representative_performer: 'Исполнитель',
  representative_builder_control: 'Строительный контроль подрядчика', representative_designer: 'Проектировщик',
  coverage: 'Полнота чтения', completion: 'Выполнение работ', contract_end: 'Срок по карточке договора',
  change_basis: 'Основание переноса', new_deadline: 'Предлагаемый срок', sender: 'Отправитель', addressee: 'Адресат', contract: 'Договор', project: 'Проект',
  sender_inn: 'ИНН отправителя', sender_kpp: 'КПП отправителя',
  sender_ogrn: 'ОГРН отправителя', sender_address: 'Адрес отправителя',
  form: 'Форма', signer: 'Подписант', signer_name: 'Подписант',
  signer_position: 'Должность подписанта', subject: 'Тема', body: 'Текст',
};
function fieldLabel(field: string) {
  return evidenceField[field.replace(/^representatives\./, 'representative_')] ?? field.replace(/_/g, ' ');
}
const evidenceSource: Record<string, string> = {
  project_fact: 'факт проекта', organization_card: 'карточка организации', project_card: 'карточка проекта',
  contract_card: 'карточка договора', project_structure: 'структура проекта',
  appointment: 'приказ о назначении', approved_library_form: 'подтверждённая форма',
  model_proposal: 'предложение модели', user_correction: 'исправление пользователя',
  unresolved: 'источник не определён', draft_request: 'текущий черновик',
  registered_template: 'шаблон организации', fresh_draft: 'новый черновик',
  styles_only: 'оформление архивного образца', sender_brand_and_styles: 'бланк архивного образца',
};

const SUGGESTIONS = [
  "Какая допустимая толщина слоя обратной засыпки?",
  "Что просрочено по договорам и поручениям?",
  "Покажи план-факт по корпусу 1",
  "Какой перерасход материалов за май 2026?",
  "Что можно закрыть в КС-2 за май 2026 по договору ГП-01/2026?",
  "Сделай АОСР на армирование фундаментной плиты в осях 1-5, корпус 1",
  "Подготовь письмо заказчику о направлении исполнительной документации",
];

function citationPath(item: Citation) {
  if (item.fact_snapshot_id) return `/brain/facts/snapshots/${item.fact_snapshot_id}/file${item.object_id ? `?object_id=${item.object_id}` : ''}`;
  if (item.document_id) return `/documents/${item.document_id}/file`;
  return item.source_id ? `/knowledge/sources/${item.source_id}/file` : null;
}

function openCitation(item: Citation, onError: (message: string) => void) {
  const path = citationPath(item);
  if (path) void openFile(path, item.title, item.page).catch((error: Error) => onError(error.message));
}

function Citations({ items, text, onError, expanded }: { items: Citation[]; text: string; onError: (message: string) => void; expanded?: boolean }) {
  const refs = new Set<number>();
  for (const match of text.matchAll(/\[([0-9][0-9,;\s]*(?:стр\.\s*\d+)?)\]/g)) {
    for (const number of (match[1].split('стр')[0].match(/\d+/g) ?? [])) refs.add(Number(number));
  }
  const groups = new Map<string, { title: string; pages: Map<string, { item: Citation; numbers: number[]; content: string[] }> }>();
  items.forEach((item, index) => {
    if (!refs.has(index + 1) && !item.used) return;
    const key = item.document_id || item.fact_snapshot_id || item.source_id || item.title;
    if (!groups.has(key)) groups.set(key, { title: item.title, pages: new Map() });
    const group = groups.get(key)!;
    const page = String(item.page ?? 'text');
    if (!group.pages.has(page)) group.pages.set(page, { item, numbers: [], content: [] });
    const part = group.pages.get(page)!;
    part.numbers.push(index + 1);
    if (!part.content.includes(item.content)) part.content.push(item.content);
  });
  if (!groups.size) return null;
  const n = groups.size;
  const label = n % 10 === 1 && n % 100 !== 11 ? 'документ' : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? 'документа' : 'документов';
  return <details className="citations" open={expanded}><summary>Основания · {n} {label}</summary>
    {[...groups].map(([key, group]) => <div key={key} className="citation-document"><strong className="small">{group.title}</strong>
      {[...group.pages].map(([page, {item, numbers, content}]) => <details key={page}>
        <summary>[{numbers.join(', ')}] {item.page ? `Страница ${item.page}` : 'Фрагмент'}
          {citationPath(item) && <button className="link small" onClick={(event) => {
            event.preventDefault(); openCitation(item, onError);
          }}>Открыть{item.page ? ` стр. ${item.page}` : ''}</button>}
        </summary><div className="small" style={{whiteSpace: 'pre-wrap', marginTop: 6}}>{content.join('\n\n')}</div>
      </details>)}
    </div>)}
  </details>;
}

function Docs({ items, onError }: { items: DocRef[]; onError: (message: string) => void }) {
  const [revisions, setRevisions] = useState<Record<string, Partial<DocRef>>>({});
  if (!items?.length) return null;
  return (
    <div className="doc-cards">
      {items.map((d) => (
        <div className="doc-chip" key={d.id}>
          <span className="doc-chip-title" title={d.title}>{d.created && <small>Черновик · </small>}{d.title}</span>
          <button className="btn small" onClick={() => void openFile(`/documents/${d.id}/file`, d.title).catch((e) => onError(e.message))}>Открыть</button>
          <button className="btn small" onClick={() => void download(`/documents/${d.id}/file`, d.title).catch((e) => onError(e.message))} title="Скачать">⬇</button>
          <Claims rows={revisions[d.id]?.claim_checks ?? d.claim_checks}/>
          {d.created && <RuleReview key={JSON.stringify([revisions[d.id]?.claim_checks, revisions[d.id]?.rule_checks])} id={d.id} initial={revisions[d.id]?.rule_checks ?? d.rule_checks}/>}
          {!!(revisions[d.id]?.field_evidence ?? d.field_evidence)?.length && <details className="small"><summary>Использованные данные</summary>
            {(revisions[d.id]?.field_evidence ?? d.field_evidence)?.map((item, i) => <div key={item.field + i}>
              <strong>{fieldLabel(item.field)}</strong>: {Array.isArray(item.value) ? item.value.join(', ') : String(item.value ?? 'не определено')}
              {' · '}{evidenceSource[item.source.type] ?? item.source.type}{item.source.version ? ` · версия ${item.source.version.length === 64 ? item.source.version.slice(0, 12) : item.source.version}` : ''}
              {' · '}{item.status === 'user_confirmed' || item.status === 'approved' || item.status === 'registry' || item.status === 'confirmed_authority'
                ? 'подтверждено' : item.status === 'missing' ? 'нет данных' : item.status === 'conflict' ? 'противоречие' : 'проверьте'}
              {item.source.level && ' · ' + ({project: 'база проекта', organization: 'база организации', knowledge: 'общая база'}[item.source.level] ?? item.source.level)}
              {item.source.page != null && ` · стр. ${item.source.page}`}
              {item.source.fragment && <div className="muted">«{item.source.fragment}»</div>}
              {item.source.snapshot_id && item.source.has_file && <button className="btn small" onClick={() =>
                void openFile(`/brain/facts/snapshots/${item.source.snapshot_id}/file`, item.source.title ?? 'Основание').catch(e => onError(e.message))
              }>Открыть основание</button>}
              {!!item.conflicts?.length && <div>Варианты для проверки — {item.conflicts.join(' / ')}</div>}
            </div>)}
          </details>}
          {!!d.related_values?.length && <details className="small"><summary>Найденные основания</summary>
            <p>Снимок на момент подготовки. Проверьте применимость к документу.</p>
            {d.related_values.map((row, index) => {
              const value = row.value as Record<string, string> | null;
              const contract = d.related_values?.find(v => v.field === 'contract' && v.source.id === value?.contract_id);
              const number = (contract?.value as { number?: string })?.number;
              return <div key={index}>
                {row.field === 'contract' ? <strong>Договор № {value?.number} {value?.subject} {value?.end_date}</strong>
                  : row.field === 'obligation' ? <>Договор № {number}, {value?.description} · {value?.due || 'срок не указан'}</>
                  : row.field === 'relation' ? <>Связь документов · {value?.relation} · {Array.isArray(value?.titles) && value.titles.join(' → ')}</>
                  : <>{fieldLabel(row.field)} · {String(row.value)} · {row.entity_type === 'planned' ? 'по проекту' : 'требует проверки'}</>}
                {row.source.fragment && <> · {row.source.fragment}</>}
                {row.source.page && <> · стр. {row.source.page}</>}
                {row.conflicts?.map(message => <div key={message}>{message}</div>)}
              </div>;
            })}
          </details>}
          {d.kind === 'letter' && activeProject() && <button className="btn small" onClick={() => navigate('id', 'project')}>
            Исправить связи проекта для будущих писем
          </button>}
          {d.created && d.kind === 'letter' && d.status === 'draft' && <LetterDraftEditor id={d.id} onError={onError} onSaved={rows => setRevisions(prev => ({ ...prev, [d.id]: rows }))} />}
        </div>
      ))}
    </div>
  );
}

function LetterDraftEditor({ id, onError, onSaved }: { onSaved: (rows: Partial<DocRef>) => void; id: string; onError: (message: string) => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [fields, setFields] = useState({ subject: '', body: '', addressee: '', signer_name: '', signer_position: '' });
  async function begin() {
    setBusy(true); setSaved(false);
    try {
      const document = await api<{ data: { subject: string; body: string[]; addressee: string[];
        signer_name: string; signer_position: string } }>(`/documents/${id}`);
      setFields({ subject: document.data.subject, body: document.data.body.join('\n'),
        addressee: document.data.addressee.join('\n'), signer_name: document.data.signer_name,
        signer_position: document.data.signer_position });
      setOpen(true);
    } catch (error) { onError((error as Error).message); }
    finally { setBusy(false); }
  }
  async function save() {
    setBusy(true); setSaved(false);
    try {
      const result = await api<{ data: Partial<DocRef> }>(`/documents/${id}/letter-draft`, { method: 'PATCH', json: {
        subject: fields.subject, body: fields.body.split('\n').filter(Boolean),
        addressee: fields.addressee.split('\n').filter(Boolean),
        signer_name: fields.signer_name, signer_position: fields.signer_position,
      } });
      onSaved(result.data); setSaved(true); setOpen(false);
    } catch (error) { onError((error as Error).message); }
    finally { setBusy(false); }
  }
  return <div className="letter-draft-editor">
    <button className="btn small" disabled={busy} onClick={() => open ? setOpen(false) : void begin()}>
      {open ? 'Свернуть правку' : 'Исправить письмо'}
    </button>
    {saved && <span className="small">Черновик обновлён. Откройте файл.</span>}
    {open && <div className="letter-draft-fields">
      {(['subject', 'addressee', 'signer_name', 'signer_position', 'body'] as const).map((field) =>
        <label key={field} className="field">{{ subject: 'Тема', addressee: 'Адресат', signer_name: 'Подписант',
          signer_position: 'Должность', body: 'Текст письма' }[field]}
          <textarea value={fields[field]} onChange={(event) => setFields({ ...fields, [field]: event.target.value })} />
        </label>)}
      <button className="btn primary small" disabled={busy} onClick={() => void save()}>Сохранить исправления</button>
    </div>}
  </div>;
}

const DOC_LINK = /^(?:document:|\/?(?:api\/)?documents\/)([0-9a-f-]{36})(?:\/file)?$/i;
const MD = /\[([^\]]+)\]\(([^)\s]+)\)|\*\*([^*]+)\*\*/g;

/** Текст ответа: ссылки на документы — кнопки «открыть», внешние — ссылки, **жирный** — жирный. */
function Rich({ text, citations, onError }: { text: string; citations: Citation[]; onError: (message: string) => void }) {
  const out: ReactNode[] = [];
  function appendText(value: string, offset: number) {
    let position = 0;
    for (const match of value.matchAll(/\[(\d+)(?:\s+стр\.\s*\d+)?\]/g)) {
      const item = citations[Number(match[1]) - 1];
      if (!item || !citationPath(item)) continue;
      const index = match.index ?? 0;
      out.push(value.slice(position, index));
      out.push(<button className="citation-link" key={`ref-${offset + index}`} aria-label={`Открыть основание ${match[1]}: ${item.title}`}
        onClick={() => openCitation(item, onError)}>{match[0]}</button>);
      position = index + match[0].length;
    }
    out.push(value.slice(position));
  }
  let last = 0;
  for (const m of text.matchAll(MD)) {
    if (m.index! > last) appendText(text.slice(last, m.index), last);
    const [, label, url, bold] = m;
    if (bold) out.push(<b key={m.index}>{bold}</b>);
    else if (DOC_LINK.test(url)) {
      const id = DOC_LINK.exec(url)![1];
      out.push(<button key={m.index} className="link" onClick={() => void openFile(`/documents/${id}/file`, label).catch((e) => onError(e.message))}>{label}</button>);
    } else if (/^https?:\/\//.test(url)) {
      out.push(<a key={m.index} href={url} target="_blank" rel="noopener noreferrer">{label}</a>);
    } else out.push(label);
    last = m.index! + m[0].length;
  }
  appendText(text.slice(last), last);
  return <>{out}</>;
}

export default function Chat({ workspace = "platform" }: { workspace?: "platform" | "executive" }) {
  const [showHistory, setShowHistory] = useState(false);
  const executive = workspace === "executive";
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agent, setAgent] = useState(executive ? "assistant" : "");
  const [documentId, setDocumentId] = useState<string | null>(null);
  const [documentTitle, setDocumentTitle] = useState('');
  const [letterForms, setLetterForms] = useState<{ id: string; name: string; level: string }[]>([]);
  const [formVersionId, setFormVersionId] = useState('');
  const [sessions, setSessions] = useState<{ id: string; title: string }[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const editor = useRef<HTMLTextAreaElement>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState<string[]>([]);
  const [error, setError] = useState("");
  const bottom = useRef<HTMLDivElement>(null);
  const pending = useRef<AbortController | null>(null);
  const historyRequest = useRef<AbortController | null>(null);
  const audioStream = useRef<MediaStream | null>(null);
  const disposed = useRef(false);
  useEffect(() => { disposed.current = false; return () => {
    disposed.current = true;
    pending.current?.abort(); historyRequest.current?.abort();
    if (recorder.current) { recorder.current.onstop = null; if (recorder.current.state !== 'inactive') recorder.current.stop(); }
    audioStream.current?.getTracks().forEach((track) => track.stop());
  }; }, []);
  const [voice, setVoice] = useState<{ stt: boolean; tts: boolean } | null>(null);
  const [voiceStatusFailed, setVoiceStatusFailed] = useState(false);
  const [speakReplies, setSpeakReplies] = useState(false);
  const [recording, setRecording] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  async function loadVoiceStatus() {
    setVoiceStatusFailed(false);
    try {
      const status = await api<{ stt: boolean; tts: boolean }>("/voice/status");
      if (!disposed.current) setVoice(status);
    } catch {
      if (!disposed.current) setVoiceStatusFailed(true);
    }
  }

  useEffect(() => {
    const timer = setTimeout(() => { const task = takeAssistantTask(); if (task) {
      setDocumentId(task.document_id ?? null); setDocumentTitle(task.title ?? '');
      void send(task.text, task.document_id);
    } }, 0);
    return () => clearTimeout(timer);
  }, []);

  const loadSessions = () => api<{ id: string; title: string }[]>(`/chat/sessions?workspace=${workspace}`).then(setSessions).catch(() => {});

  useEffect(() => {
    api<Agent[]>("/agents").then((list) => setAgents(executive ? list.filter((a) => ["pto", "cad", "norms", "assistant"].includes(a.name)) : list)).catch(() => {});
    void loadVoiceStatus();
    loadSessions();
  }, []);

  useEffect(() => {
    function refreshForms() {
      setFormVersionId('');
      void api<{ id: string; name: string; level: string }[]>(`/documents/forms?kind=letter`)
        .then(setLetterForms).catch(() => setLetterForms([]));
    }
    refreshForms();
    window.addEventListener('bis:project', refreshForms);
    return () => window.removeEventListener('bis:project', refreshForms);
  }, [workspace]);

  async function speak(textToSpeak: string) {
    try {
      const blob = await fetchBlob("/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: textToSpeak.slice(0, 4000) }),
      });
      void new Audio(URL.createObjectURL(blob)).play();
    } catch {
      /* озвучивание необязательно */
    }
  }

  async function toggleRecording() {
    if (recording) {
      recorder.current?.stop();
      return;
    }
    setError('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (disposed.current) { stream.getTracks().forEach((track) => track.stop()); return; }
      audioStream.current = stream;
      const rec = new MediaRecorder(stream);
      const chunks: Blob[] = [];
      rec.ondataavailable = (e) => chunks.push(e.data);
      rec.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setRecording(false);
        const form = new FormData();
        form.append("file", new Blob(chunks, { type: rec.mimeType }), "voice.webm");
        try {
          const r = await api<{ text: string }>("/voice/transcribe", { method: "POST", body: form, timeoutMs: 120_000 });
          if (!disposed.current && r.text.trim()) { setText(r.text); }
          else if (!disposed.current) setError('Речь не распознана — повторите запись');
        } catch (e) {
          setError((e as Error).message);
        }
      };
      rec.start();
      recorder.current = rec;
      setRecording(true);
    } catch {
      audioStream.current?.getTracks().forEach((track) => track.stop());
      setError("Нет доступа к микрофону");
    }
  }

  useEffect(() => {
    // в новых браузерах scrollIntoView возвращает Promise — не отдаём его React как функцию очистки
    void bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  async function openSession(id: string) {
    historyRequest.current?.abort();
    const controller = new AbortController(); historyRequest.current = controller;
    try {
      const messages = await api<Msg[]>(`/chat/sessions/${id}?workspace=${workspace}`, { signal: controller.signal });
      if (controller.signal.aborted || disposed.current) return;
      setSessionId(id); setMessages(messages); setDocumentId(null); setDocumentTitle(''); setError('');
    } catch (e) { if (!controller.signal.aborted) setError((e as Error).message); }
  }

  async function send(message: string, selectedDocument?: string) {
    if (!message.trim() || busy || pending.current) return;
    historyRequest.current?.abort();
    setError("");
    setText("");
    setMessages((m) => [...m, { role: "user", content: message }]);
    setBusy(true);
    setSteps([]);
    const controller = new AbortController();
    pending.current = controller;
    try {
      const r = await streamChat<ChatReply>({ message, session_id: sessionId, agent: agent || null, workspace,
        document_id: selectedDocument || documentId || null, form_version_id: formVersionId || null }, (e) => {
        if (e.type === "route" && e.title) setSteps((s) => [...s, `Отвечает: ${e.title}`]);
        if (e.type === "step" && e.label) setSteps((s) => [...s, e.label!]);
      }, { signal: controller.signal });
      setSessionId(r.session_id);
      setMessages((m) => [...m, { role: "assistant", content: r.text, agent: r.agent, meta: r }]);
      if (speakReplies) speak(r.text);
      if (!sessionId) loadSessions();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      pending.current = null;
      setBusy(false);
      setSteps([]);
    }
  }

  const agentTitle = (name?: string | null) => agents.find((a) => a.name === name)?.title ?? name;

  const startPage = executive && messages.length === 0 && !busy;

  return (
    <div className={`chat ${showHistory ? "history-open" : ""} ${startPage ? "chat-start" : ""}`}>
      <div className="chat-sessions" onKeyDown={e=>{if(e.key==='Escape' && showHistory){
        setShowHistory(false);
        requestAnimationFrame(()=>document.querySelector<HTMLButtonElement>('.chat-recent .section-title button, .chat:not(.chat-start) .chat-history-toggle')?.focus());
      }}}><div className="chat-history-heading">ДИАЛОГИ</div>
        <button
          className="btn new-chat"
          disabled={busy}
          style={{ width: "100%", marginBottom: 16 }}
          onClick={() => {
            historyRequest.current?.abort();
            setSessionId(null);
            setMessages([]);
            setDocumentId(null); setDocumentTitle('');
            setError("");
            setShowHistory(false);
          }}
        >
          <Icon name="plus" size={16} /> Новый диалог
        </button>
        {sessions.length === 0 && <p className="history-empty">Здесь будут ваши<br />диалоги с Оркестратором.</p>}
        {sessions.map((s) => (
          <button key={s.id} className={`session-item ${s.id === sessionId ? "selected" : ""}`} disabled={busy} title={s.title} onClick={() => { void openSession(s.id); setShowHistory(false); }}>
            {s.title}
          </button>
        ))}
      </div>
      <div className="chat-main">
        <div className="chat-toolbar">
          {startPage ? <div className="chat-start-title">
            <div className="assistant-label"><Icon name="spark" size={18}/>Помощник ПТО</div>
            <h1>С чем помочь <br/>по проекту?</h1>
            <SiteDrawing/>
          </div> :
            <div className="chat-identity"><span className="synapse-avatar"><Icon name="spark" size={18} /></span><div><strong>Оркестратор</strong><span>Помощник {executive ? "инженера ПТО" : "по проекту"}</span></div></div>}
          <button className="btn small chat-history-toggle" aria-expanded={showHistory} onClick={() => setShowHistory(!showHistory)}><Icon name="chat" size={15} />{showHistory ? "Закрыть историю" : "История"}</button>
          {!executive && <div className="field agent-picker">
            <label className="sr-only" htmlFor="chat-agent">Специалист</label>
            <select id="chat-agent" aria-label="Специалист" value={agent} onChange={(e) => setAgent(e.target.value)}>
              {!executive && <option value="">Автоматически (супервизор)</option>}
              {agents.map((a) => (
                <option key={a.name} value={a.name} title={a.description}>
                  {a.title}
                </option>
              ))}
            </select>
          </div>}
          {!!letterForms.length && <div className="field agent-picker">
            <label className="sr-only" htmlFor="chat-letter-form">Форма письма</label>
            <select id="chat-letter-form" aria-label="Форма письма" value={formVersionId}
              onChange={(e) => setFormVersionId(e.target.value)}>
              <option value="">Форма письма: автоматически</option>
              {letterForms.map((form) => <option key={form.id} value={form.id}>
                {form.level === 'project' ? 'Проект' : 'Организация'} · {form.name}
              </option>)}
            </select>
          </div>}
          {voice?.tts && (
            <div className="field" style={{ flex: "0 0 auto" }}>
              <label>
                <input type="checkbox" style={{ width: "auto" }} checked={speakReplies} onChange={(e) => setSpeakReplies(e.target.checked)} /> Озвучивать ответы
              </label>
            </div>
          )}
        </div>
        <div className="messages">
          {!executive && messages.length === 0 && (
            <div className="chat-welcome">
              <div className="welcome-symbol"><Icon name="spark" size={30} /></div><span className="welcome-eyebrow">ВАШ ПРОЕКТ. ВЕСЬ КОНТЕКСТ.</span>
              <h2>С чего начнём?</h2>
              <p className="muted">Найду основания в документах, подготовлю черновик или помогу разобраться в проекте.</p>
              <div className="suggestions">
                {SUGGESTIONS.slice(0, 4).map((s, index) => (
                  <button key={s} className="suggestion-card" onClick={() => send(s)}><Icon name={["check", "documents", "project", "sources"][index]} size={19} />
                    <span>{s}</span><Icon name="arrow" size={16} />
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`msg ${m.role}`}>
              <div className="bubble">{m.role === "assistant" ? <Rich onError={setError} citations={m.meta?.citations ?? []} text={m.content.replace(/^Источники:\s*\[\d[^\n]*$/gm, '').trim() || m.content} /> : m.content}</div>
              {m.role === "assistant" && (
                <>
                  {m.meta?.workflow && <div className="small note">
                    <strong>{m.meta.workflow.title} · {m.meta.workflow.stage}</strong>
                    {m.meta.workflow.subject && <div>{m.meta.workflow.subject}</div>}
                    {m.meta.workflow.coverage && <div>Обработано источников {m.meta.workflow.coverage.read} из {m.meta.workflow.coverage.candidates}.
                      {' '}Не прочитано {m.meta.workflow.coverage.unread.length}, частично {m.meta.workflow.coverage.partial.length},
                      {' '}ошибок {m.meta.workflow.coverage.failed.length}.</div>}
                    {m.meta.workflow.verified && <div>Связанных оснований в полях {m.meta.workflow.evidence}</div>}
                    {!!m.meta.workflow.missing.length && <details><summary>Поля для проверки · {m.meta.workflow.missing.length}</summary>
                      {m.meta.workflow.missing.map(field => <div key={field}>{fieldLabel(field)}</div>)}
                    </details>}
                  </div>}
                  <Claims rows={m.meta?.claim_checks}/>
                  <Docs items={m.meta?.documents ?? []} onError={setError} />
                  <Citations items={m.meta?.citations ?? []} text={m.content} onError={setError} expanded={executive && i === messages.length - 1 ? true : undefined} />
                  {(m.meta?.provider === "offline" || m.meta?.model === "offline") && <p className="small text-bad">Ответ получен без языковой модели. Проверьте подключение ИИ; поиск по документам доступен отдельно в разделе «Оркестратор».</p>}
                  <div className="meta">{agentTitle(m.agent) || "Оркестратор"}
                    {(m.meta?.provider || !!m.meta?.trace?.length) && <details className="chat-tech"><summary>Детали ответа</summary><p>{m.meta?.provider}{m.meta?.routed_by ? ` · ${m.meta.routed_by}` : ""}</p>{m.meta?.trace?.map((t, n) => <span key={n}>{t.tool}{t.error ? " · ошибка" : ""}<br /></span>)}</details>}
                  </div>
                </>
              )}
            </div>
          ))}
          {busy && (
            <div className="msg assistant">
              <div className="bubble steps">
                {(steps.length ? steps : ["Разбираю вопрос"]).map((x, i, all) => (
                  <div key={i} className={i === all.length - 1 ? "step now" : "step"}>{i === all.length - 1 ? "⏳" : "✓"} {x}</div>
                ))}
                <button className="btn small" onClick={() => pending.current?.abort()}>Остановить запрос</button>
              </div>
            </div>
          )}
          <div ref={bottom} />
        </div>
        {error && <div className="alert error">{error}</div>}
        <div className="chat-compose-area">

          <div className="composer">
          <textarea
            ref={editor} aria-label="Сообщение Оркестратору"
            rows={2}
            value={text}
            placeholder="Спросите о проекте или опишите выполненную работу…"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                send(text);
              }
            }}
          />
          {startPage && <a className="data-link" aria-label="Источники помощника" href="#/id/libraries"><Icon name="sources" size={17}/>Базы данных</a>}
          {(voice?.stt || executive) && (
            <button type="button" className={`btn ${recording ? "recording" : ""}`}
              title={voiceStatusFailed ? "Повторить проверку распознавания речи" : voice?.stt === false ? "Настроить распознавание речи" : "Голосовая команда"}
              aria-label="Голосовая команда" disabled={busy || (!voice && !voiceStatusFailed)} onClick={() => {
                if (voice?.stt) void toggleRecording();
                else if (voice) navigate("id", "libraries/voice");
                else void loadVoiceStatus();
              }}>
              {recording ? "Стоп" : <><Icon name="mic" />{startPage && <span>Голос</span>}</>}
            </button>
          )}
          <button className="btn primary" aria-label="Отправить сообщение" disabled={busy || !text.trim()} onClick={() => send(text)}>
            <span>Отправить</span><Icon name="arrow" size={18} />
          </button>
        </div>
          {documentTitle && <p className="chat-document-context">{documentTitle}</p>}
          {startPage ? <><h2 className="task-heading">Быстрые задачи</h2><div className="suggestions chat-start-suggestions">
            {[
              ["Подготовить АОСР", "Подготовь АОСР по загруженным документам на ", "documents"],
              ["Проверить комплект ИД", PTO_SUGGESTIONS[0], "check"],
              ["Найти нужный чертёж", "Помоги найти рабочий чертёж по проекту. Уточни, какие сведения нужны для поиска.", "project"],
              ["Составить письмо", "Подготовь письмо заказчику по объекту о ", "mail"],
            ].map(([label, question, icon]) => <button className="suggestion-card" key={label} onClick={() => {
                setText(old => old.trim() ? old + "\n" + question : question);
                requestAnimationFrame(()=>{const el=editor.current; if(el){el.focus();el.setSelectionRange(el.value.length,el.value.length);}});
              }}>
              <Icon name={icon} size={20} /><span>{label}</span><Icon name="arrow" size={15}/>
            </button>)}
          </div></> : <div className="composer-caption"><span className="composer-keyboard">Enter ↵</span></div>}
        </div>
        {startPage && <aside className="chat-recent"><section>
          <div className="section-title"><h2>Недавние диалоги</h2><button aria-expanded={showHistory} onClick={()=>{
            setShowHistory(!showHistory);
            if (!showHistory) requestAnimationFrame(()=>document.querySelector<HTMLButtonElement>('.chat-sessions .new-chat')?.focus());
          }}>{showHistory ? 'Скрыть' : 'История'} <Icon name="clock" size={15}/></button></div>
          {sessions.length && !showHistory ? sessions.slice(0, 3).map((s) => <button key={s.id} className="chat-recent-item" onClick={() => void openSession(s.id)}>
            <Icon name="chat" size={17} /><span>{s.title}</span>
          </button>) : <div className="empty-shelf"><Icon name="chat" size={26}/>{showHistory ? "Выберите диалог в истории." : "Здесь появятся диалоги по проекту."}</div>}
          </section><RecentFiles/>
        </aside>}
      </div>
    </div>
  );
}
