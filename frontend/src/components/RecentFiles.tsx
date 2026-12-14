import { useEffect, useState } from "react";
import { api, openFile, type DocumentRow } from "../api";
import Icon from "./Icon";

export default function RecentFiles() {
  const [files, setFiles] = useState<DocumentRow[]>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api<{ documents: DocumentRow[] }>("/workspace/documents?category=documents&limit=5", {signal:controller.signal})
      .then(data => setFiles(data.documents.filter(d=>d.file_name).slice(0,3)))
      .catch(() => {if (!controller.signal.aborted) setError("Не удалось загрузить реестр");});
    return () => controller.abort();
  }, []);
  return <section className="recent-files">
    <div className="section-title"><h2>Последние документы</h2><a href="#/id/documents/registry">В реестр <Icon name="arrow" size={15}/></a></div>
    {error && <p className="text-bad" role="alert">{error}</p>}
    {files?.map(d => <button className="chat-recent-item" key={d.id} onClick={() => void openFile("/documents/"+d.id+"/file",d.file_name || d.title).catch(e=>setError(e.message))}>
      <Icon name="documents"/><span>{d.title}</span><small>{d.file_name?.split(".").pop()?.toUpperCase()}</small>
    </button>)}
    {!error && !files && <p className="muted">Загрузка…</p>}
    {!error && files?.length===0 && <div className="empty-shelf"><Icon name="sources" size={26}/><div>В реестре пока нет файлов<br/><a href="#/id/libraries">Подключить документы</a></div></div>}
  </section>;
}
