export const PROJECT_KEY = 'bis:project-structure:v1';
export const SOURCE_FIELDS = { name: 'Название', address: 'Адрес', code: 'Шифр проекта', inn: 'ИНН', contact: 'Представитель', phone: 'Телефон', note: 'Примечание / виды работ' };
export function validateProject(input) {
  if (!Array.isArray(input) || !input.length || input.length > 200) throw Error('Некорректная структура объекта');
  const ids = new Set();
  const blocks = input.map(row => {
    if (!row || typeof row.id !== 'string' || !/^[a-zA-Z0-9-]{1,100}$/.test(row.id) || ids.has(row.id)) throw Error('Некорректный блок');
    ids.add(row.id);
    const block = { id: row.id, parent: row.parent === null ? null : String(row.parent), role: String(row.role || '').slice(0, 100) };
    for (const field of Object.keys(SOURCE_FIELDS)) block[field] = typeof row[field] === 'string' ? row[field].slice(0, 2000) : '';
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
export function sourceOptions(blocks) {
  return blocks.flatMap(block => Object.entries(SOURCE_FIELDS).filter(([field]) => block.id === 'object' ? ['name', 'address', 'code', 'note'].includes(field) : field !== 'code').map(([field, title]) => ({
    key: block.id + '|' + field, blockId: block.id, field,
    label: `${block.role}${block.name ? ' · ' + block.name : ''} — ${title}`,
    value: block[field] || '',
  })));
}
const rules = {
  object_name: ['object', 'name'], object_address: ['object', 'address'], project_code: ['object', 'code'],
  developer: [['Застройщик'], 'name'], technical_customer: [['Технический заказчик', 'Заказчик'], 'name'],
  customer: [['Заказчик'], 'name'], contractor: [['Подрядчик'], 'name'],
  general_contractor: [['Генподрядчик'], 'name'], subcontractor: [['Субподрядчик'], 'name'],
  builder: [['Генподрядчик', 'Подрядчик'], 'name'], designer: [['Проектировщик'], 'name'],
  construction_control: [['Строительный контроль'], 'name'], author_supervision: [['Авторский надзор'], 'name'],
  representative_developer: [['Застройщик'], 'contact'], representative_customer: [['Технический заказчик', 'Заказчик'], 'contact'],
  representative_general_contractor: [['Генподрядчик'], 'contact'], representative_contractor: [['Подрядчик'], 'contact'],
  representative_subcontractor: [['Субподрядчик'], 'contact'], representative_designer: [['Проектировщик'], 'contact'],
};
export function suggestSource(slot, blocks) {
  let rule = rules[slot.semantic];
  if (!rule && slot.semantic === 'custom' && blocks.some(block => block.role === slot.label?.trim())) rule = [[slot.label.trim()], 'name'];
  if (!rule) return null;
  const [target, field] = rule;
  const candidates = blocks.filter(block => typeof target === 'string' ? block.id === target : target.includes(block.role));
  return candidates.length === 1 && candidates[0][field]?.trim() ? candidates[0].id + '|' + field : null;
}
export function applyProject(slots, currentValues, currentBindings, blocks) {
  const values = { ...currentValues }, bindings = { ...currentBindings };
  const sources = new Map(sourceOptions(blocks).map(source => [source.key, source]));
  let changed = false;
  for (const slot of slots) {
    let binding = bindings[slot.id];
    if (binding && values[slot.id] && values[slot.id] !== binding.lastValue) { delete bindings[slot.id]; changed = true; continue; }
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
