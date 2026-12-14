import { createContext, useContext } from "react";
import { setActiveProject } from "../api";
import { navigate } from "../modules/navigation";
import Icon from "./Icon";

export const ProjectDirectory = createContext<{projects: {id:string; name:string; code:string}[]; canWrite:boolean}>({projects:[],canWrite:false});

export default function ProjectPrompt() {
  const { projects, canWrite } = useContext(ProjectDirectory);
  return <div className="project-prompt">
    <Icon name="project" size={24}/>
    <div><strong>Проект не выбран</strong><p>Выберите объект, чтобы работать с его документами.</p></div>
    {projects.length > 0 && <select value="" aria-label="Перейти к проекту" onChange={e => setActiveProject(e.target.value)}>
      <option value="" disabled>Выбрать проект</option>
      {projects.map(p => <option key={p.id} value={p.id}>{[p.code,p.name].filter(Boolean).join(" · ")}</option>)}
    </select>}
    {canWrite && <button className="btn" onClick={()=>navigate("id","project/new")}><Icon name="plus" size={16}/>Новый проект</button>}
  </div>;
}
