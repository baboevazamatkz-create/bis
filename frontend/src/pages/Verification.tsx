import { useState } from 'react';
import { api } from '../api';

interface Source { title?: string; quote?: string; page?: number }
export interface Claim extends Source {
  text: string; status: string; refs: number[]; missing?: string[];
  interpretations?: (Source & { verdict: string; ref: number })[];
}
const labels: Record<string, string> = {
  quoted: 'Дословное совпадение', review: 'Требуется проверка', conflict: 'Возможное противоречие',
  invalid_reference: 'Недействительная ссылка', number_mismatch: 'В источнике нет числа',
  supports: 'модель видит подтверждение', contradicts: 'модель видит противоречие', unclear: 'неоднозначно',
  passed: 'Выполнено', failed: 'Нарушение', manual: 'Ручная проверка',
};
function Quote({ source }: { source: Source }) {
  return <div>{source.title} {source.page && ' · стр. ' + source.page} «{source.quote}»</div>;
}
export function Claims({ rows }: { rows?: Claim[] }) {
  if (!rows?.length) return null;
  return <details className="small">
    <summary>Сверка с источниками · требуют проверки {rows.filter(r => r.status !== 'quoted').length} из {rows.length}</summary>
    <p>Сравнение с прочитанными фрагментами. Даже точная цитата не гарантирует истинность вывода.</p>
    {rows.map((r, i) => <div className="note" key={i}>
      <strong>{labels[r.status]} {r.missing?.join(', ')}</strong> · {r.text}
      {r.quote && <Quote source={r}/>}
      {r.interpretations?.map((v, k) => <div key={k}>[{v.ref}] {labels[v.verdict]}<Quote source={v}/></div>)}
    </div>)}
  </details>;
}

interface Rule { quote: string; kind: string; check: string; target: string; condition: string }
export interface Check extends Rule, Omit<Source, 'quote'> { status: string }
interface Snapshot { checks: Check[]; sha256: string | null }
const checks: Record<string, string> = { manual: 'Проверить вручную', required: 'Обязательное поле',
  forbidden: 'Поле должно быть пустым', contains: 'Нужна фраза', excludes: 'Исключить фразу' };
const fields: Record<string, string> = { addressee: 'Адресат', attachments: 'Приложения', subject: 'Тема',
  signer_name: 'Подписант', contract_id: 'Договор', number: 'Номер', date: 'Дата', library_form: 'Бланк', body: 'Текст', works: 'Работы', materials: 'Материалы', project_docs: 'Проектные документы',
  executive_docs: 'Исполнительные документы', work_start: 'Начало работ', work_end: 'Окончание работ' };

export function RuleReview({ id, initial }: { id: string; initial?: Check[] }) {
  const [current, set] = useState<Snapshot>();
  const [message, notify] = useState('');
  const [advice, show] = useState<{index: number; field: string; quote: string; reason: string; verdict: string}[]>([]);
  const [busy, wait] = useState(false);
  async function interpret() {
    wait(true);
    try {
      const items = await api<typeof advice>('/documents/' + id + '/interpret-rules', { method: 'POST', json: current });
      show(items);
      notify('Сверено моделью пунктов с цитатами — ' + new Set(items.map(a => a.index)).size + '. Решение принимает проверяющий.');
    } catch (e) { notify(String(e)); } finally { wait(false); }
  }
  async function refresh(confirm = false) {
    notify(''); show([]);
    try {
      const result = await api<Snapshot>(confirm ? '/documents/' + id + '/review-rules' : '/documents/' + id + '/rule-checks',
        confirm ? { method: 'POST', json: current } : {});
      set(result);
      if (confirm) notify('Ручная проверка этой редакции подтверждена');
    } catch (e) { set(undefined); notify(String(e)); }
  }
  const rows = current?.checks ?? initial ?? [];
  const failed = rows.some(r => r.status === 'failed');
  return <details className="small">
    <summary>Регламенты {failed ? '· есть нарушения' : rows.length ? '· ' + rows.length : ''}</summary>
    <button className="btn small" disabled={busy} onClick={() => void refresh()}>Проверить текущую редакцию</button>
    {current && !rows.length && <p>Нет применимых подтверждённых требований</p>}
    {rows.map((r, i) => <div className="note" key={i}>
      <strong>{labels[r.status]}</strong> · {checks[r.check]} {fields[r.target] ?? r.target}
      <Quote source={r}/>
      {advice.filter(a => a.index === i).map((a, k) => <p key={k}>
        {labels[a.verdict]} · {fields[a.field]} «{a.quote}» · {a.reason}
      </p>)}
    </div>)}
    {current && rows.some(r => r.status === 'manual') &&
      <button className="btn small" disabled={busy} onClick={() => void interpret()}>Сопоставить с текстом через ИИ</button>}
    {current && !failed && rows.some(r => r.status === 'manual') &&
      <button className="btn small" disabled={busy} onClick={() => void refresh(true)}>Подтверждаю ручную проверку файла</button>}
    <div role="status">{message}</div>
  </details>;
}

export function RuleEditor({ id }: { id: string }) {
  const [rules, set] = useState<Rule[]>();
  const [notice, notify] = useState('');
  const [busy, wait] = useState(false);
  const [next, setNext] = useState<number>();
  async function load(save = false, offset = 0) {
    wait(true);
    try {
      const response = await api<{items: Rule[]; notice?: string; confirmed_at?: string; next_offset?: number}>('/libraries/versions/' + id + '/rules?offset=' + offset,
        { method: 'POST', ...(save ? {json: {items: rules}} : {}) });
      setNext(response.next_offset);
      set(offset ? [...(rules ?? []), ...response.items.filter(r => !rules?.some(x => x.quote === r.quote))] : response.items);
      notify(response.confirmed_at ? 'Подтверждено для этой версии' : response.notice ?? '');
    } catch (e) { notify(String(e)); } finally { wait(false); }
  }
  function edit(i: number, patch: Partial<Rule>) {
    set(rules?.map((r, j) => j === i ? {...r, ...patch} : r)); notify('Есть несохранённые изменения');
  }
  return <div>
    {!rules && <button disabled={busy} className="btn small" onClick={() => void load()}>Разобрать требования</button>}
    <p role="status">{notice}</p>
    {rules && <>
      <p>Сверьте цитаты и область действия с оригиналом. Для исключений и сложных условий оставьте ручную проверку.</p>
      {rules.map((r, i) => <fieldset key={i} disabled={busy}>
        <label>Цитата<textarea value={r.quote} onChange={e => edit(i, {quote: e.target.value})}/></label>
        <label>Код документа (* — все, letter — письмо, aosr — акт)<input value={r.kind} onChange={e => edit(i, {kind: e.target.value})}/></label>
        <label>Только если тема содержит<input value={r.condition} onChange={e => edit(i, {condition: e.target.value})}/></label>
        <select aria-label="Проверка" value={r.check} onChange={e => edit(i, {check: e.target.value, target: ''})}>
          {Object.entries(checks).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        {['required','forbidden'].includes(r.check) ? <select aria-label="Поле" value={r.target} onChange={e => edit(i, {target: e.target.value})}>
          <option value="">Выберите поле</option>
          {Object.entries(fields).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select> : r.check !== 'manual' && <label>Фраза в теме или тексте<input value={r.target} onChange={e => edit(i, {target: e.target.value})}/></label>}
        <button className="btn small" onClick={() => {set(rules.filter((_, j) => j !== i)); notify('Изменения не сохранены');}}>Убрать</button>
      </fieldset>)}
      <button disabled={busy} className="btn small" onClick={() => set([...rules, {quote:'', kind:'*', condition:'', check:'manual', target:''}])}>Добавить пункт</button>
      {next && <button disabled={busy} className="btn small primary" onClick={() => void load(false, next)}>Разобрать следующую часть регламента</button>}
      <button disabled={busy || !!next} className="btn small primary" onClick={() => void load(true)}>{rules.length ? 'Утвердить требования этой версии' : 'Снять все требования этой версии'}</button>
    </>}
  </div>;
}
