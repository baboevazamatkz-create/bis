import { Claims, RuleReview } from '../../pages/Verification';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { activeProject, api, DEMO, download, openFile, setActiveProject, STATUS_LABELS, type DocumentRow } from '../../api';
import { PageHead } from '../../components';
import ProjectPrompt from "../../components/ProjectPrompt";
import AosrForm from '../../pages/AosrForm';
import { navigate } from '../navigation';
import TaskComposer from './TaskComposer';
import RunList from './RunList';
import ProjectFragments from './ProjectFragments';
import ProjectStructure from './ProjectStructure';
import { askAssistant } from './assistantTask';

type Category = 'documents' | 'schemes' | 'project' | 'contracts';
interface Item extends DocumentRow { reading_status: string; chunks: number; contract_kind: string; reading: { warnings?: string[]; empty_pages?: number[]; segments?: number; with_text?: number } }
interface Result { documents: Item[]; total: number; has_more: boolean; needs_project: boolean }
const TITLES = { documents: 'Общий реестр', schemes: 'Исполнительные схемы', project: 'Проект', contracts: 'Договоры' };
const PLACEHOLDERS = {
  documents: 'Например: подготовь АООК на фундаментную плиту по имеющимся актам и протоколам…',
  schemes: 'Например: подготовь исполнительную схему участка 123 по проекту и загруженной съёмке…',
  project: 'Например: какие кабели и объёмы предусмотрены проектом на участке 123?',
  contracts: 'Например: какие сроки, аванс и гарантийные обязательства установлены генподрядом?',
};
interface PackageCheck {
  acts: number;
  complete: number;
  missing_refs: number;
  items?: { document_id: string; title: string; complete: boolean; issues: string[];
    refs: { kind: string; title: string; number: string; found: boolean; document_id: string | null }[] }[];
}

const READ: Record<string, string> = { indexed: 'Текст доступен', partial: 'Прочитано частично', unread: 'Текст не прочитан', reading: 'Перечитывается…' };

export default function WorkspaceDocuments({ category, canWrite = false, openProjectForm = false, navigation }: { category: Category; canWrite?: boolean; openProjectForm?: boolean; navigation?: ReactNode }) {
  const [data, setData] = useState<Result | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [projectName, setProjectName] = useState('');
  const [projectCode, setProjectCode] = useState('');
  const [creatingProject, setCreatingProject] = useState(false);
  const [deletingProject, setDeletingProject] = useState(false);
  const [checking, setChecking] = useState(false);
  const [creatingAosr, setCreatingAosr] = useState(false);
  const request = useRef<AbortController | null>(null);
  const [filter, setFilter] = useState('all');
  const [query, setQuery] = useState('');
  const [searchMode, setSearchMode] = useState<'documents' | 'fragments'>('documents');
  const [appliedQuery, setAppliedQuery] = useState('');
  const [selected, setSelected] = useState<Item | null>(null);
  const [check, setCheck] = useState<PackageCheck | null>(null);
  const [needs, setNeeds] = useState<{ document_id: string; title: string; works: string; number: string | null; reason: string }[]>([]);
  async function load(more = false) {
    request.current?.abort();
    const controller = new AbortController(); request.current = controller;
    setBusy(true); setError('');
    try {
      const result = await api<Result>(`/workspace/documents?category=${category}&q=${encodeURIComponent(appliedQuery)}&offset=${more ? data?.documents.length ?? 0 : 0}`, { signal: controller.signal });
      setData((old) => more && old ? { ...result, documents: [...old.documents, ...result.documents] } : result);
      if (category === 'schemes' && !more) {
        const requested = await api<{ items: typeof needs }>('/workspace/scheme-needs', { signal: controller.signal });
        setNeeds(requested.items);
      }
    } catch (e) { if (!controller.signal.aborted) setError((e as Error).message); } finally { if (request.current === controller) setBusy(false); }
  }
  useEffect(() => { void load(); return () => request.current?.abort(); }, [category, appliedQuery]);
  useEffect(() => { if (selected) {
    const input = document.querySelector<HTMLTextAreaElement>('.task-composer textarea');
    input?.focus(); input?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  } }, [selected]);
  const rows = data?.documents.filter((d) => filter === 'all' || (category === 'contracts' ? d.contract_kind === filter :
    filter === 'ready' ? ['approved', 'signed'].includes(d.status) : !['approved', 'signed'].includes(d.status))) ?? [];
  async function checkPackage() {
    const project = activeProject();
    if (!project) return;
    setChecking(true); setError('');
    try { setCheck(await api(`/archive/id-check?object_id=${encodeURIComponent(project)}`)); } catch (e) { setError((e as Error).message); } finally { setChecking(false); }
  }
  function searchNow() { if (busy) return; if (query === appliedQuery) void load(); else setAppliedQuery(query); }
  async function deleteProject() {
    const id = activeProject();
    if (!id || deletingProject) return;
    setDeletingProject(true);
    setError('');
    try {
      const project = await api<{ name: string }>(`/objects/${id}`);
      if (!window.confirm(`Удалить проект «${project.name}»? Проектные подключения, диалоги и проектные записи будут удалены. Файлы на диске останутся, документы и договоры в BIS потеряют привязку к проекту.`)) return;
      await api(`/objects/${id}`, { method: 'DELETE' });
      if (activeProject() === id) setActiveProject('');
      window.dispatchEvent(new Event('bis:objects'));
      navigate('id', 'project');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setDeletingProject(false);
    }
  }
  async function createProject() {
    setCreatingProject(true);
    setError('');
    try {
      const project = await api<{ id: string }>('/objects', {
        method: 'POST', json: { name: projectName.trim(), code: projectCode.trim() || null },
      });
      setProjectName('');
      setProjectCode('');
      if (openProjectForm) navigate('id', 'project');
      setActiveProject(project.id);
      window.dispatchEvent(new Event('bis:objects'));
      void load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setCreatingProject(false);
    }
  }
  if (creatingAosr) return <>
    <button className="btn" onClick={() => setCreatingAosr(false)}>Вернуться к документам</button>
    <AosrForm aosrOnly onCreated={() => { setCreatingAosr(false); void load(); }} />
  </>;
  return <>
    <PageHead title={TITLES[category]} description={category === 'project' ? 'Рабочие чертежи, спецификации и состояние их чтения. Вопрос можно задать по любому документу.' :
      category === 'contracts' ? 'Генподряд и субподряд выбранного проекта. Условия и ответы — с привязкой к оригиналам.' :
      category === 'schemes' ? 'Готовые схемы и замечания к актам, для которых ещё нужны схемы.' :
      'Акты, письма и журналы. Выберите документ, чтобы открыть его или задать вопрос.'}>
      {category === 'documents' && canWrite && <button className="btn" onClick={() => setCreatingAosr(true)}>Создать АОСР</button>}
      {category === 'documents' && <button className="btn primary" disabled={checking || !activeProject()} onClick={() => void checkPackage()}>
        {checking ? 'Проверяю…' : 'Проверить комплектность'}
      </button>}
      <button className="btn" disabled={busy} onClick={() => void load()}>Обновить список</button>
      <button className="btn" onClick={() => navigate('id', 'libraries')}>Подключить документы</button>
    </PageHead>
    {navigation}
    {error && <div role="alert" className="alert error">{error}</div>}
    {category === 'project' && canWrite && (activeProject() || openProjectForm) && <details className="panel compact-panel" open={openProjectForm || undefined}>
      <summary>Добавить проект</summary>
      <form className="row" onSubmit={(e) => { e.preventDefault(); if (projectName.trim() && !creatingProject) void createProject(); }}>
        <label className="field">Название<input autoFocus={openProjectForm} required maxLength={300} value={projectName} onChange={(e) => setProjectName(e.target.value)} /></label>
        <label className="field">Шифр<input maxLength={60} value={projectCode} onChange={(e) => setProjectCode(e.target.value)} /></label>
        <button className="btn primary" disabled={creatingProject || !projectName.trim()}>Создать проект</button>
      </form>
    </details>}
    {data?.needs_project && !openProjectForm && <ProjectPrompt/>}
    {category === 'project' && !DEMO && activeProject() && <ProjectStructure key={activeProject()} projectId={activeProject()} />}
    <div className="document-workbench">
    <div className="panel document-register">
      {category === 'project' && <div className="tabs" role="group" aria-label="Режим поиска">
        <button className={`tab ${searchMode === 'documents' ? 'active' : ''}`} aria-pressed={searchMode === 'documents'} onClick={() => setSearchMode('documents')}>Поиск по списку</button>
        <button className={`tab ${searchMode === 'fragments' ? 'active' : ''}`} aria-pressed={searchMode === 'fragments'} onClick={() => setSearchMode('fragments')}>Поиск фрагментов</button>
      </div>}
      {searchMode === 'fragments' ? <ProjectFragments /> : <>
      <div className="row workspace-search"><input aria-label="Поиск документов" placeholder="Имя файла, номер документа или фрагмент текста" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') searchNow(); }} />
        <button className="btn" disabled={busy} onClick={searchNow}>Найти в списке</button>{appliedQuery && <button className="btn small" onClick={() => { setQuery(''); setAppliedQuery(''); }}>Сбросить поиск</button>}</div>
      <div className="row section-list-header"><h2>Документы {data ? `· ${data.total}` : ''}</h2>
        {category !== 'project' && <div className="tabs">{(category === 'contracts' ? [['all','Все'], ['general','Генподряд'], ['subcontract','Субподряд'], ['unclassified','Вид не определён']] :
          category === 'documents' || category === 'schemes' ? [['all','Все'], ['ready','Готово'], ['pending','На подготовке']] : [['all','Все']]).map(([key,label]) =>
          <button key={key} className={`tab ${filter === key ? 'active' : ''}`} aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>)}</div>}
      </div>
      {busy && !data && <p className="muted">Загружаю документы…</p>}
      {data && !rows.length && <p className="muted">{appliedQuery ? 'По запросу ничего не найдено. Измените запрос или сбросьте поиск.' : filter !== 'all' ? 'В загруженной части списка нет документов с выбранным статусом.' : 'Документов в этом списке пока нет. Подключите папку в «Базах данных» или дайте задание помощнику.'}</p>}
      <div className="workspace-documents">{rows.map((doc) => <article key={doc.id} className={`workspace-document ${selected?.id === doc.id ? 'selected' : ''}`}>
        <div className="workspace-document-copy"><strong>{doc.title}</strong><p className="small muted">{doc.file_name || doc.number || 'Документ BIS'}</p>
          {doc.source === 'generated' && <><Claims rows={doc.data?.claim_checks}/><RuleReview id={doc.id} initial={doc.data?.rule_checks}/></>}
          <div className="row"><span className={`badge ${doc.status}`}>{STATUS_LABELS[doc.status] ?? doc.status}</span>
            <span className={`small ${doc.reading_status === 'indexed' ? 'muted' : 'text-bad'}`}>{READ[doc.reading_status]}{doc.chunks ? ` · ${doc.chunks} фрагм.` : ''}</span></div>
          {!!doc.reading.warnings?.length && <p className="small text-bad">{doc.reading.warnings.join('; ')}</p>}
          {!!doc.reading.empty_pages?.length && <p className="small text-bad">Нет текста на страницах: {doc.reading.empty_pages.join(', ')}</p>}
        </div>
        <div className="row document-actions"><button className="btn small primary" onClick={() => setSelected(doc)}>Задать вопрос</button>
          {doc.file_name && <button className="btn small" onClick={() => void openFile(`/documents/${doc.id}/file`, (doc.file_name || doc.title)).catch((e) => setError(e.message))}>Открыть</button>}
          {category === 'schemes' && doc.file_name && <button className="btn small" onClick={() => void download(`/documents/${doc.id}/file`, doc.file_name ?? undefined).catch((e) => setError(e.message))}>Скачать</button>}
        </div>
      </article>)}</div>
      {data?.has_more && <button className="btn" disabled={busy} onClick={() => void load(true)}>Показать ещё</button>}
      </>}
    </div>
    <aside className="document-tools" aria-label="Документы и задания">
      {category === 'documents' && check && <section className="panel package-check" aria-label="Результат проверки комплектности">
        <h2>Проверка комплектности</h2>
        <p>Актов: {check.acts} · комплектных: {check.complete} · отсутствующих ссылок: {check.missing_refs}</p>
        {check.items?.filter((item) => !item.complete).map((item) => <details className="database-connection" key={item.document_id}>
          <summary>{item.title}</summary>
          {item.issues.map((issue, index) => <p className="small" key={index}>{issue}</p>)}
          {item.refs.filter((ref) => !ref.found).map((ref) => <p className="small text-bad" key={`${ref.kind}:${ref.number}`}>Не найдено · {ref.title} № {ref.number}</p>)}
          <button className="btn small" onClick={() => askAssistant(`Проверь замечания к акту «${item.title}».`, item.document_id, item.title)}>Спросить по акту</button>
        </details>)}
      </section>}
      <h2 className="tools-heading">Задание помощнику</h2>
      <TaskComposer placeholder={PLACEHOLDERS[category]} documentId={selected?.id} title={selected?.title} />
      {selected && <button className="btn small" onClick={() => setSelected(null)}>Снять выбор документа</button>}
      {category === 'documents' && <RunList canWrite={canWrite} />}
      {category === 'schemes' && <div className="panel"><h2>Какие схемы ещё нужны</h2><p className="small muted">По ссылкам и замечаниям имеющихся актов. Задание на другую схему можно дать текстом или голосом.</p>
        {!needs.length && <p className="muted">Не найдены акты с отсутствующими схемами.</p>}
        {needs.map((item, index) => <div className="database-connection" key={`${item.document_id}:${index}`}><strong>{item.number ? `Схема № ${item.number}` : item.works || item.title}</strong><p className="small muted">{item.title} · {item.reason}</p>
          <button className="btn small primary" onClick={() => askAssistant(`Подготовь исполнительную схему${item.number ? ` № ${item.number}` : ''} по работам акта «${item.title}». Используй проект и имеющуюся съёмку; покажи, если фактических данных недостаточно.`, item.document_id, item.title)}>Поручить подготовку схемы</button></div>)}
      </div>}
    </aside>
    </div>
    {category === 'project' && canWrite && activeProject() && <details className="panel project-admin">
      <summary>Управление проектом</summary>
      <p className="muted">Удаление касается выбранного объекта. Перед продолжением проверьте его название.</p>
        <button className="btn danger" disabled={deletingProject} onClick={() => void deleteProject()}>
          {deletingProject ? 'Удаление проекта…' : 'Удалить проект…'}
        </button>
    </details>}
  </>;
}
