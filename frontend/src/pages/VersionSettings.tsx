import { useState } from 'react';
import { api, openFile } from '../api';
import { RuleEditor } from './Verification';

interface Props {
  v: {id: string; form_kind: string | null; approved_at: string | null;
      mapping?: {classification?: {category: string; status: string}; letter_purpose?: string}};
  path: string;
  canWrite: boolean;
  busy: boolean;
  action: (fn: () => Promise<unknown>, message: string) => Promise<void>;
}
const CATEGORIES: Record<string, string> = { blank_form: 'Пустой бланк', filled_template: 'Шаблон с полями',
  letter_example: 'Образец письма', organization_details: 'Реквизиты организации',
  appointment_order: 'Приказ о назначении', workflow_rule: 'Правило документооборота',
  contract: 'Договор', project_document: 'Документ проекта', other: 'Другое' };

export function VersionSettings({v, path, canWrite, busy, action}: Props) {
  const [choice, setChoice] = useState<string>();
  return <details className="small">
    <summary>Назначение и регламенты</summary>
    <div className="row">
        <span className="small">Назначение: {CATEGORIES[v.mapping?.classification?.category ?? 'other'] ?? 'Не определено'}
          {v.mapping?.classification?.status === 'confirmed' ? ' · подтверждено' : ' · предположение'}</span>
        {canWrite && <>
          <select aria-label={`Назначение ${path}`} value={choice ?? v.mapping?.classification?.category ?? 'other'}
            onChange={(e) => setChoice(e.target.value)}>
            {Object.entries(CATEGORIES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <button className="btn small" disabled={busy} onClick={() => void action(() => api(`/libraries/versions/${v.id}/classification`, {
            method: 'PATCH', json: { category: choice ?? v.mapping?.classification?.category ?? 'other' },
          }), 'Назначение документа подтверждено')}>Подтвердить назначение</button>
          {v.mapping?.classification?.category === 'workflow_rule' && v.mapping.classification.status === 'confirmed' && <RuleEditor id={v.id}/>}
        </>}
        <button className="btn small" onClick={() => void openFile(`/libraries/versions/${v.id}/file`, path)}>Оригинал</button>
        {canWrite && v.approved_at && v.form_kind === 'letter' && <>
          <label>Применять бланк
            <select disabled={busy} value={v.mapping?.letter_purpose ?? 'auto'} onChange={event => {
              const purpose = event.target.value;
              void action(() => api(`/libraries/versions/${v.id}/letter-purpose`, {
                method: 'PATCH', json: { purpose },
              }), 'Назначение сохранено для этой версии бланка');
            }}>
              <option value="auto">По названию файла</option>
              <option value="general">Для обычных писем</option>
              <option value="claim_reply">Для ответов на претензии</option>
            </select>
          </label>
          <button className="btn small" disabled={busy} onClick={() => void action(() => api('/documents/forms/preference', {
            method: 'POST', json: { kind: 'letter', version_id: v.id },
          }), 'Форма письма сохранена как предпочтительная в своей области')}>Предпочитать среди подходящих</button></>}
    </div>
  </details>;
}
