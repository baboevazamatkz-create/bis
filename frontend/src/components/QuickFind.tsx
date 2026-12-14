import { useEffect, useRef, useState } from "react";
import { api, openFile, setActiveProject, type DocumentRow } from "../api";
import { destinations, navigate, routeIcon } from "../modules/navigation";
import Icon from "./Icon";

type Project = { id: string; name: string; code: string };
type Action = { label: string; icon: string; group: string; run: () => void };

export default function QuickFind({ projects, canWrite }: { projects: Project[]; canWrite: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const [docs, setDocs] = useState<DocumentRow[]>([]);
  const [message, setMessage] = useState("");
  const term = query.trim().toLocaleLowerCase();
  function show() {
    setQuery(""); setDocs([]); setIndex(0); setMessage(""); setOpen(true);
    dialog.current?.showModal(); input.current?.focus();
  }
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.code === "KeyK" && !e.repeat) {
        e.preventDefault();
        if (!document.querySelector('dialog[open], .modal-backdrop, .sidebar.is-open')) show();
      }
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  useEffect(() => {
    if (!open || term.length < 2) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setMessage("Поиск в реестре…");
      try {
        const result = await api<{documents: DocumentRow[]}>('/workspace/documents?category=documents&limit=6&q=' + encodeURIComponent(term), {signal: controller.signal});
        if (!controller.signal.aborted) {
          setDocs(result.documents.filter(d => d.file_name)); setMessage("");
        }
      } catch { if (!controller.signal.aborted) setMessage("Не удалось проверить реестр"); }
    }, 320);
    return () => {clearTimeout(timer); controller.abort();};
  }, [term, open]);
  const pages = [...destinations];
  if (canWrite) pages.push(["project/new", "Создать проект"], ["libraries/voice", "Настроить голос"]);
  const actions: Action[] = [
    ...pages.map(([id,label]) => ({label, group:"Разделы", icon:routeIcon(id), run:()=>navigate("id",id)})),
    ...projects.map(p=>({label:[p.code,p.name].filter(Boolean).join(" · "), group:"Переключить проект", icon:"project", run:()=>setActiveProject(p.id)})),
  ].filter(a=>a.label.toLocaleLowerCase().includes(term));
  for (const d of docs) actions.push({label:d.title, group:"Файлы реестра", icon:"documents", run:()=>{
    void openFile('/documents/'+d.id+'/file',d.file_name || d.title).catch(e=>{show(); setMessage(e.message);});
  }});
  useEffect(()=>{dialog.current?.querySelector(".chosen")?.scrollIntoView({block:"nearest"});},[index]);
  function select(item: Action) {dialog.current?.close(); item.run();}
  return <>
    <button className="finder-trigger" aria-label="Быстрый поиск" onClick={show}><Icon name="search"/><span>Быстрый поиск</span><kbd>Ctrl K</kbd></button>
    <dialog className="finder" ref={dialog} onClose={()=>setOpen(false)} aria-label="Быстрый поиск" onClick={e=>{if(e.target===dialog.current) dialog.current.close();}}>
      <div className="find-box">
        <div className="row"><Icon name="search"/><input ref={input} value={query} aria-label="Поиск разделов, проектов и файлов" placeholder="Раздел, проект или файл реестра"
          onChange={e=>{setQuery(e.target.value); setIndex(0); if (e.target.value.trim().toLocaleLowerCase() !== term) {setDocs([]); setMessage("");}}}
          onKeyDown={e=>{
            const delta = e.key==="ArrowDown"?1:e.key==="ArrowUp"?-1:0;
            if (delta && actions.length) {e.preventDefault();setIndex((index+delta+actions.length)%actions.length);}
            if (e.key==="Enter" && actions[index]) select(actions[index]);
          }}/>
          <button className="icon-button" aria-label="Закрыть поиск" onClick={()=>dialog.current?.close()}><Icon name="close"/></button>
        </div>
        <div className="find-results">
          {actions.map((a,i)=><div key={i}>
            {a.group!==actions[i-1]?.group && <strong>{a.group}</strong>}
            <button className={i===index?"chosen":""} onClick={()=>select(a)}><Icon name={a.icon}/>{a.label}</button>
          </div>)}
          <div role="status">{message || (!actions.length && "Совпадений нет")}</div>
        </div>
      </div>
    </dialog>
  </>;
}
