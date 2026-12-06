import { CLIENT_ROLE, canonicalRole, representativeText } from './project-rules.js';
import './workspace.css';
import './scheme.css';
import { createActsLink } from './project-transfer.js';
import { type Block, roles, initialBlocks, readBlocks, emptyBlock, descendants, storageKey } from './model';

declare const __BIS_BUILD__: { sha: string | null; dirty: boolean | null };
const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)!;
$('#build').textContent = __BIS_BUILD__.sha ? __BIS_BUILD__.sha.slice(0, 8) + (__BIS_BUILD__.dirty ? ' · с изменениями' : '') : 'неизвестна';
const esc = (text: string) => text.replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]!);
let blocks: Block[];
try { blocks = readBlocks(localStorage.getItem(storageKey)); }
catch { blocks = initialBlocks(); showStorageError('Не удалось прочитать сохранённую схему. Новые изменения будут храниться до закрытия страницы.'); }
let storageFailed = !$('#storage-error').hidden;
let editing: Block | null = null;
let isNew = false;
let opener: HTMLElement | null = null;
const dialog = $<HTMLDialogElement>('#block-dialog');
function showStorageError(message: string) { $('#storage-error').textContent = message; $('#storage-error').hidden = false; }
function save() {
  if (!storageFailed) try { localStorage.setItem(storageKey, JSON.stringify(blocks)); }
  catch { storageFailed = true; showStorageError('Хранилище браузера недоступно. Изменения сохранятся только до закрытия страницы.'); }
  render();
  actsLink.update();
}
function render() {
  const byParent = new Map<string | null, Block[]>();
  for (const block of blocks) {
    const siblings = byParent.get(block.parent) ?? [];
    siblings.push(block);
    byParent.set(block.parent, siblings);
  }

  const tones: Record<string, string> = {
    [CLIENT_ROLE]: 'client',
    'Технический заказчик': 'client',
    'Генподрядчик': 'general',
    'Подрядчик': 'contractor',
    'Субподрядчик': 'subcontractor',
  };

  function tree(parent: string | null): string {
    const children = byParent.get(parent);
    if (!children?.length) return '';
    const items = children.map(block => {
      const object = block.id === 'object';
      const tone = object ? 'object' : Object.prototype.hasOwnProperty.call(tones, block.role) ? tones[block.role] : 'neutral';
      const id = esc(block.id);
      const role = esc(block.role);
      const cardLabel = esc(block.role + ': ' + (block.name || 'заполнить'));
      const representative = representativeText(block);
      return `<li><div class="node-wrap" data-tone="${esc(tone)}">
        <button class="scheme-node ${block.name ? 'is-filled' : ''}" data-edit="${id}" aria-label="${cardLabel}">
          <span class="node-role">${role}</span>
          <strong>${esc(block.name || 'Не заполнено')}</strong>
          ${representative ? `<span class="node-detail">${esc(representative)}</span>` : ''}
          ${object && block.address ? `<span class="node-detail">${esc(block.address)}</span>` : ''}
        </button>
        <button class="node-add" data-add="${id}" aria-label="Добавить участника под блоком ${role}" title="Добавить участника">+</button>
      </div>${tree(block.id)}</li>`;
    });
    return '<ul>' + items.join('') + '</ul>';
  }
  $('#scheme').innerHTML = '<div class="scheme-tree">' + tree(null) + '</div>';
  const filled = blocks.filter(block => block.name).length;
  $('#save-status').textContent = `${filled} из ${blocks.length} заполнено · ${storageFailed ? 'В памяти страницы' : 'На этом устройстве'}`;
}
function field(key: keyof Block, label: string, options: { required?: boolean; multiline?: boolean; inputmode?: string } = {}) {
  return `<label class="field">${label}${options.multiline ? `<textarea name="${key}" maxlength="2000" rows="3"></textarea>` : `<input name="${key}" maxlength="${key === 'inn' ? 12 : 300}" ${options.required ? 'required' : ''} ${options.inputmode ? `inputmode="${options.inputmode}"` : ''} ${key === 'inn' ? 'pattern="([0-9]{10}|[0-9]{12})?" title="10 или 12 цифр"' : ''}>`}</label>`;
}
function openBlock(id: string | null, parent = 'object') {
  opener = document.activeElement as HTMLElement;
  isNew = id === null;
  editing = isNew ? emptyBlock(crypto.randomUUID(), parent, 'Субподрядчик') : { ...blocks.find(block => block.id === id)! };
  const root = editing.id === 'object';
  $('#dialog-title').textContent = isNew ? 'Новый участник' : editing.role;
  const excluded = descendants(blocks, editing.id);
  const parentChoices = blocks.filter(block => !excluded.has(block.id));
  $('#form-fields').innerHTML = (root ? '' : `<div class="form-row"><label class="field">Участник<select name="role" aria-label="Участник">${roles.map(role => `<option>${role}</option>`).join('')}</select></label><label class="field">Связан с блоком<select name="parent" aria-label="Связан с блоком">${parentChoices.map(block => `<option value="${esc(block.id)}">${esc(block.role + (block.name ? ' · ' + block.name : ''))}</option>`).join('')}</select></label></div><label class="field" id="custom-role-field" hidden>Название участника<input name="customRole" maxlength="100"></label>`)
    + field('name', root ? 'Название объекта' : 'Название организации', { required: true })
    + (root ? field('address', 'Адрес объекта') + field('code', 'Шифр проекта') : `<div class="form-row">${field('inn', 'ИНН', { inputmode: 'numeric' })}${field('phone', 'Телефон', { inputmode: 'tel' })}</div>` + `<fieldset class="representative-section"><legend>Представитель</legend><div class="form-row">${field('representativeName', 'ФИО представителя')}${field('representativePosition', 'Должность представителя')}</div></fieldset>` + field('address', 'Адрес организации'))
    + field('note', root ? 'Примечание' : 'Виды работ / примечание', { multiline: true });
  const form = $<HTMLFormElement>('#block-form');
  for (const [key, value] of Object.entries(editing)) {
    const input = form.elements.namedItem(key) as HTMLInputElement | null;
    if (input && value !== null) input.value = value;
  }
  if (!root) {
    const select = form.elements.namedItem('role') as HTMLSelectElement;
    const custom = form.elements.namedItem('customRole') as HTMLInputElement;
    if (!roles.includes(editing.role)) { select.value = 'Другое'; custom.value = editing.role; }
    const update = () => { $('#custom-role-field').hidden = select.value !== 'Другое'; custom.required = select.value === 'Другое'; };
    select.onchange = update; update();
  }
  $('#delete-block').hidden = root || isNew;
  dialog.showModal();
  (form.elements.namedItem('name') as HTMLInputElement).focus();
}
$('#scheme').onclick = event => {
  const target = (event.target as HTMLElement).closest<HTMLButtonElement>('button');
  if (target?.dataset.edit) openBlock(target.dataset.edit);
  if (target?.dataset.add) openBlock(null, target.dataset.add);
};
$('#add-block').onclick = () => openBlock(null, 'object');
$('#close-dialog').onclick = $('#cancel-dialog').onclick = () => dialog.close();
dialog.addEventListener('click', event => { if (event.target === dialog) { const rect = dialog.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close(); } });
dialog.addEventListener('close', () => { const id = editing?.id; const target = id ? document.querySelector<HTMLElement>(`[data-edit="${id}"]`) : null; (target || (opener?.isConnected ? opener : $('#add-block'))).focus(); editing = null; });
$('#block-form').onsubmit = event => {
  event.preventDefault();
  if (!editing) return;
  const data = new FormData($<HTMLFormElement>('#block-form'));
  const next = { ...editing };
  for (const key of ['name', 'inn', 'address', 'code', 'representativeName', 'representativePosition', 'phone', 'note'] as const) next[key] = String(data.get(key) ?? '').trim();
  next.contact = next.representativeName;
  const name = $<HTMLInputElement>('[name="name"]');
  if (!next.name) { name.setCustomValidity('Введите название'); name.reportValidity(); name.oninput = () => name.setCustomValidity(''); return; }
  if (next.id !== 'object') {
    next.role = canonicalRole(String(data.get('role') === 'Другое' ? data.get('customRole') : data.get('role')).trim());
    next.parent = String(data.get('parent'));
    if (!next.role) return;
  }
  if (isNew) blocks.push(next); else blocks = blocks.map(block => block.id === next.id ? next : block);
  save(); dialog.close();
};
$('#delete-block').onclick = () => {
  if (!editing || editing.id === 'object') return;
  const { id, parent } = editing;
  blocks = blocks.filter(block => block.id !== id).map(block => block.parent === id ? { ...block, parent } : block);
  save(); dialog.close();
};
render();

const actsLink = createActsLink({ getBlocks: () => blocks, onStatus: message => { $('#acts-status').textContent = message; } });
$('#open-acts').onclick = () => actsLink.open();
$('#export-project').onclick = () => {
  const blob = new Blob([JSON.stringify({ format: 'bis-project-v1', blocks }, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob), link = document.createElement('a');
  link.href = url; link.download = 'BIS-object.json'; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
};
window.addEventListener('pagehide', () => actsLink.dispose());
