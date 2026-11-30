import React from 'react';
import { createRoot } from 'react-dom/client';
import DocumentFormReview from '../src/modules/executive/DocumentFormReview';
import '../src/styles.css';
import '../src/shell.css';
const mapping = {format:'docx', example:true, fields:{number:'Номер акта', date_text:'Дата акта'}, required:['number'], targets:{'0:5:6':'Акт №1', '1:0:10':'01.05.2026'}, modes:{'0:5:6':'span','1:0:10':'span'}, entries:[{field:'number',target:'0:5:6',anchor:'Акт №1', mode:'span'}], layout:[{type:'paragraph' as const,id:'0',text:'Акт №1'},{type:'paragraph' as const,id:'1',text:'01.05.2026'}]};
function App(){const [open,setOpen]=React.useState(false);return <><button onClick={()=>setOpen(true)}>Открыть настройку</button>{open&&<DocumentFormReview form={{id:'test',name:'Учебный АОСР.docx',kind:'aosr',mapping}} canPreview onClose={()=>setOpen(false)} onApproved={()=>{}}/>}</>}
createRoot(document.getElementById('root')!).render(<App/>);
