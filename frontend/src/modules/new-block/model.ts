import { CLIENT_ROLE, canonicalRole, representativeFields } from './project-rules.js';
export type Block = {
  id: string; parent: string | null; role: string; name: string; inn: string;
  address: string; code: string; contact: string; representativeName: string; representativePosition: string; phone: string; note: string;
};
export const roles = [CLIENT_ROLE, 'Технический заказчик', 'Генподрядчик', 'Подрядчик', 'Субподрядчик', 'Проектировщик', 'Строительный контроль', 'Другое'];
export const storageKey = 'bis:project-structure:v1';
export function emptyBlock(id: string, parent: string | null, role: string): Block {
  return { id, parent, role: canonicalRole(role), name: '', inn: '', address: '', code: '', contact: '', representativeName: '', representativePosition: '', phone: '', note: '' };
}
export function initialBlocks(): Block[] {
  return [emptyBlock('object', null, 'Объект'), emptyBlock('customer', 'object', 'Заказчик'),
    emptyBlock('general', 'customer', 'Генподрядчик'), emptyBlock('contractor', 'general', 'Подрядчик'),
    emptyBlock('sub-1', 'contractor', 'Субподрядчик'), emptyBlock('sub-2', 'contractor', 'Субподрядчик')];
}
export function descendants(blocks: Block[], id: string): Set<string> {
  const found = new Set([id]);
  for (let changed = true; changed;) {
    changed = false;
    for (const block of blocks) if (block.parent && found.has(block.parent) && !found.has(block.id)) { found.add(block.id); changed = true; }
  }
  return found;
}
export function readBlocks(raw: string | null): Block[] {
  if (!raw) return initialBlocks();
  const value: unknown = JSON.parse(raw);
  if (!Array.isArray(value) || !value.length || value.length > 200) throw new Error('Некорректная сохранённая схема');
  const ids = new Set<string>();
  const blocks = value.map((item: unknown) => {
    if (!item || typeof item !== 'object') throw new Error('Некорректный блок');
    const data = item as Record<string, unknown>;
    if (typeof data.id !== 'string' || !/^[a-zA-Z0-9-]{1,100}$/.test(data.id) || ids.has(data.id)) throw new Error('Некорректный идентификатор');
    ids.add(data.id);
    const result = emptyBlock(data.id, typeof data.parent === 'string' ? data.parent : null, '');
    for (const key of ['role', 'name', 'inn', 'address', 'code', 'contact', 'representativeName', 'representativePosition', 'phone', 'note'] as const) {
      result[key] = typeof data[key] === 'string' ? data[key].slice(0, 2000) : '';
    }
    Object.assign(result, representativeFields(data));
    result.role = canonicalRole(result.role);
    return result;
  });
  const roots = blocks.filter(block => block.parent === null);
  if (roots.length !== 1 || roots[0].id !== 'object') throw new Error('Некорректный объект');
  for (const block of blocks) {
    const seen = new Set([block.id]);
    let parent = block.parent;
    while (parent) {
      if (!ids.has(parent) || seen.has(parent)) throw new Error('Некорректная связь блоков');
      seen.add(parent); parent = blocks.find(item => item.id === parent)!.parent;
    }
  }
  return blocks;
}
