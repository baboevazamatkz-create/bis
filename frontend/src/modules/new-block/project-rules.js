// Owner's BIS terminology agreement. This is a product rule, not a legal definition.
export const CLIENT_ROLE = 'Застройщик (Заказчик)';
const clientAliases = new Set(['Застройщик', 'Заказчик', CLIENT_ROLE, 'Застройщик / Заказчик', 'Заказчик / Застройщик']);
export function canonicalRole(role) {
  const value = String(role || '').trim();
  return clientAliases.has(value) ? CLIENT_ROLE : value;
}
export function representativeFields(row) {
  // Do not guess a job title from legacy free text or resurrect an explicitly cleared name.
  const representativeName = typeof row.representativeName === 'string' ? row.representativeName : typeof row.contact === 'string' ? row.contact : '';
  const representativePosition = typeof row.representativePosition === 'string' ? row.representativePosition : '';
  return { representativeName: representativeName.slice(0, 2000), representativePosition: representativePosition.slice(0, 2000), contact: representativeName.slice(0, 2000) };
}
export function representativeText(row) {
  const { representativeName, representativePosition } = representativeFields(row);
  return representativeName.trim() ? [representativePosition.trim(), representativeName.trim()].filter(Boolean).join(', ') : '';
}
