import { CLIENT_ROLE, canonicalRole, representativeFields, representativeText } from './project-rules.js';
export const PROJECT_KEY = 'bis:project-structure:v1';
export const SOURCE_FIELDS = { name: 'Название', address: 'Адрес', code: 'Шифр проекта', inn: 'ИНН', representativeName: 'ФИО представителя', representativePosition: 'Должность представителя', representative: 'Представитель — должность и ФИО', phone: 'Телефон', note: 'Примечание / виды работ' };
export function validateProject(input) {
  if (!Array.isArray(input) || !input.length || input.length > 200) throw Error('Некорректная структура объекта');
  const ids = new Set();
  const blocks = input.map(row => {
    if (!row || typeof row.id !== 'string' || !/^[a-zA-Z0-9-]{1,100}$/.test(row.id) || ids.has(row.id)) throw Error('Некорректный блок');
    ids.add(row.id);
    const block = { id: row.id, parent: row.parent === null ? null : String(row.parent), role: canonicalRole(String(row.role || '').slice(0, 100)) };
    for (const field of Object.keys(SOURCE_FIELDS).filter(field => field !== 'representative')) block[field] = typeof row[field] === 'string' ? row[field].slice(0, 2000) : '';
    Object.assign(block, representativeFields(row));
    return block;
  });
  if (blocks.filter(row => row.parent === null).length !== 1 || blocks.find(row => row.parent === null)?.id !== 'object') throw Error('Не найден единственный объект');
  for (const row of blocks) {
    const seen = new Set([row.id]); let parent = row.parent;
    while (parent !== null) {
      if (!ids.has(parent) || seen.has(parent)) throw Error('Некорректная связь участников');
      seen.add(parent); parent = blocks.find(block => block.id === parent).parent;
    }
  }
  return blocks;
}
function sourceValue(block, field) {
  if (field === 'representative') return representativeText(block);
  if (field === 'representativeName' || field === 'representativePosition') return representativeFields(block)[field];
  return block[field] || '';
}
export function sourceOptions(blocks) {
  return blocks.flatMap(block => Object.entries(SOURCE_FIELDS).filter(([field]) => block.id === 'object' ? ['name', 'address', 'code', 'note'].includes(field) : field !== 'code').map(([field, title]) => ({
    key: block.id + '|' + field, blockId: block.id, field,
    label: `${canonicalRole(block.role)}${block.name ? ' · ' + block.name : ''} — ${title}`,
    value: sourceValue(block, field),
  })));
}
const rules = {
  object_name: ['object', 'name'], object_address: ['object', 'address'], project_code: ['object', 'code'],
  developer: [[CLIENT_ROLE], 'name'], technical_customer: [['Технический заказчик', CLIENT_ROLE], 'name'],
  customer: [[CLIENT_ROLE], 'name'], contractor: [['Подрядчик'], 'name'],
  general_contractor: [['Генподрядчик'], 'name'], subcontractor: [['Субподрядчик'], 'name'],
  builder: [['Генподрядчик', 'Подрядчик'], 'name'], designer: [['Проектировщик'], 'name'],
  construction_control: [['Строительный контроль'], 'name'], author_supervision: [['Авторский надзор'], 'name'],
  representative_developer: [[CLIENT_ROLE], 'representative'], representative_customer: [['Технический заказчик', CLIENT_ROLE], 'representative'],
  representative_general_contractor: [['Генподрядчик'], 'representative'], representative_contractor: [['Подрядчик'], 'representative'],
  representative_subcontractor: [['Субподрядчик'], 'representative'], representative_designer: [['Проектировщик'], 'representative'],
};
function contextualRoles(slot) {
  let text = [slot.label, slot.anchor].filter(Boolean).join(' ');
  const roles = [];
  if (/техническ[а-яё]*\s+заказчик/iu.test(text)) { roles.push('Технический заказчик'); text = text.replace(/техническ[а-яё]*\s+заказчик[а-яё]*/giu, ''); }
  if (/застройщик|заказчик/iu.test(text)) roles.push(CLIENT_ROLE);
  if (/генподрядчик|генеральн[а-яё]*\s+подрядчик/iu.test(text)) { roles.push('Генподрядчик'); text = text.replace(/генподрядчик[а-яё]*|генеральн[а-яё]*\s+подрядчик[а-яё]*/giu, ''); }
  if (/субподрядчик/iu.test(text)) { roles.push('Субподрядчик'); text = text.replace(/субподрядчик[а-яё]*/giu, ''); }
  if (/подрядчик/iu.test(text)) roles.push('Подрядчик');
  if (/проектировщик/iu.test(text)) roles.push('Проектировщик');
  return roles;
}
export function suggestSource(slot, blocks) {
  let rule = rules[slot.semantic];
  if (!rule && ['representative_name', 'representative_position', 'representative', 'custom'].includes(slot.semantic)) {
    const field = slot.semantic === 'representative_position' || /должност/iu.test(slot.label || '') ? 'representativePosition'
      : slot.semantic === 'representative_name' || /ФИО|Ф\.\s*И\.\s*О\./iu.test(slot.label || '') ? 'representativeName'
      : slot.semantic === 'representative' ? 'representative' : null;
    const roles = contextualRoles(slot);
    if (field && roles.length === 1) rule = [roles, field];
  }
  if (!rule && slot.semantic === 'custom' && blocks.some(block => canonicalRole(block.role) === canonicalRole(slot.label?.trim()))) rule = [[canonicalRole(slot.label.trim())], 'name'];
  if (!rule) return null;
  const [target, field] = rule;
  let candidates = blocks.filter(block => typeof target === 'string' ? block.id === target : target.includes(canonicalRole(block.role)));
  if (Array.isArray(target) && target[0] === 'Технический заказчик' && candidates.some(block => block.role === 'Технический заказчик')) candidates = candidates.filter(block => block.role === 'Технический заказчик');
  return candidates.length === 1 && sourceValue(candidates[0], field).trim() ? candidates[0].id + '|' + field : null;
}
export function applyProject(slots, currentValues, currentBindings, blocks) {
  const values = { ...currentValues }, bindings = { ...currentBindings };
  const sources = new Map(sourceOptions(blocks).map(source => [source.key, source]));
  let changed = false;
  for (const slot of slots) {
    let binding = bindings[slot.id];
    if (binding && values[slot.id] && values[slot.id] !== binding.lastValue) { delete bindings[slot.id]; changed = true; continue; }
    if (binding?.key?.endsWith('|contact')) {
      const field = /^representative_(?:developer|customer|general_contractor|contractor|subcontractor|designer)$/.test(slot.semantic) ? 'representative' : 'representativeName';
      binding = { ...binding, key: binding.key.replace(/contact$/, field) }; bindings[slot.id] = binding; changed = true;
    }
    if (!binding && !values[slot.id]?.trim()) {
      const key = suggestSource(slot, blocks);
      if (key) { binding = { key, lastValue: '' }; bindings[slot.id] = binding; changed = true; }
    }
    if (!binding) continue;
    const source = sources.get(binding.key);
    const value = source?.value || '';
    if (values[slot.id] !== value || binding.lastValue !== value) changed = true;
    values[slot.id] = value; bindings[slot.id] = { key: binding.key, lastValue: value };
  }
  return { values, bindings, changed };
}
