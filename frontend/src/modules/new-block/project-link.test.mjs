import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyProject, validateProject, PROJECT_KEY } from './project-data.js';
import { listenForProject, SCHEME_ORIGIN } from './project-transfer.js';
const blocks = () => validateProject([{ id: 'object', parent: null, role: 'Объект', name: 'Корпус А', address: 'Адрес объекта', code: 'РД-1' }, { id: 'customer', parent: 'object', role: 'Заказчик', name: 'Заказчик А', contact: 'Иванов', inn: '7701234567' }, { id: 's1', parent: 'customer', role: 'Субподрядчик', name: 'Один' }, { id: 's2', parent: 'customer', role: 'Субподрядчик', name: 'Два' }]);
test('Known fields bind by meaning while manual and ambiguous values remain intact', () => {
  const slots = [{ id: 'a', semantic: 'object_name' }, { id: 'b', semantic: 'object_address' }, { id: 'c', semantic: 'subcontractor' }, { id: 'd', semantic: 'organization_inn' }, { id: 'e', semantic: 'representative_customer' }];
  const result = applyProject(slots, { b: 'Ручной адрес' }, {}, blocks());
  assert.equal(result.values.a, 'Корпус А'); assert.equal(result.values.b, 'Ручной адрес');
  assert.equal(result.values.e, 'Иванов'); assert.equal(result.values.c, undefined); assert.equal(result.values.d, undefined);
});
test('Only linked unchanged values update; deleting a source clears a stale linked value', () => {
  const slots = [{ id: 'a', semantic: 'object_name' }, { id: 'b', semantic: 'custom' }];
  const first = applyProject(slots, { b: 'Иванов' }, { b: { key: 'customer|contact', lastValue: 'Иванов' } }, blocks());
  const next = blocks(); next[0].name = 'Корпус Б'; next[1].representativeName = 'Петров';
  const updated = applyProject(slots, { ...first.values, a: 'Моя правка' }, first.bindings, next);
  assert.equal(updated.values.a, 'Моя правка'); assert.equal(updated.bindings.a, undefined); assert.equal(updated.values.b, 'Петров');
  const deleted = applyProject(slots, updated.values, updated.bindings, [next[0]]);
  assert.equal(deleted.values.b, '');
});
function receiver() {
  const handlers = {}, replies = [], updates = [], saved = new Map();
  const opener = { postMessage: (...args) => replies.push(args) };
  const win = { opener, localStorage: { setItem: (key, value) => saved.set(key, value) }, addEventListener: (name, fn) => { handlers[name] = fn; }, removeEventListener() {} };
  listenForProject({ win, onUpdate: (...args) => updates.push(args) });
  const session = '12345678-1234-1234-1234-123456789012';
  const send = (data, origin = SCHEME_ORIGIN, source = opener) => handlers.message({ data: { session, ...data }, origin, source });
  return { send, updates, replies, saved, opener };
}
test('Transfer accepts only the expected origin, opener, session and increasing revision', () => {
  const r = receiver();
  r.send({ type: 'bis:project:hello' }, 'https://untrusted.invalid');
  r.send({ type: 'bis:project:hello' }, SCHEME_ORIGIN, {});
  assert.equal(r.replies.length, 0);
  r.send({ type: 'bis:project:hello' });
  assert.equal(r.replies[0][1], SCHEME_ORIGIN);
  r.send({ type: 'bis:project:update', revision: 1, blocks: blocks() });
  r.send({ type: 'bis:project:update', revision: 1, blocks: blocks() });
  r.send({ type: 'bis:project:update', revision: 2, blocks: blocks(), session: 'different-session' });
  assert.equal(r.updates.length, 1); assert.ok(r.saved.has(PROJECT_KEY));
});
test('Invalid transferred trees never overwrite existing project data', () => {
  const r = receiver(); r.send({ type: 'bis:project:hello' });
  const data = blocks(); data[1].parent = 's1';
  r.send({ type: 'bis:project:update', revision: 1, blocks: data });
  assert.equal(r.updates.length, 0); assert.equal(r.saved.size, 0);
  assert.equal(r.replies.at(-1)[0].type, 'bis:project:error');
});


test('Developer and customer are the same BIS role without merging existing organizations', () => {
  const rows = blocks(); rows[1].role = 'Заказчик';
  const slots = [{ id: 'd', semantic: 'developer' }, { id: 'c', semantic: 'customer' }];
  const result = applyProject(slots, {}, {}, rows);
  assert.equal(result.values.d, 'Заказчик А'); assert.equal(result.values.c, 'Заказчик А');
  rows.push({ ...rows[1], id: 'another-client', role: 'Застройщик', name: 'Другая организация' });
  assert.equal(applyProject(slots, {}, {}, rows).values.d, undefined);
});
test('FIO and position are independent sources, and role paragraphs receive both', () => {
  const rows = blocks(); rows[1].representativeName = 'Иванов И.И.'; rows[1].representativePosition = 'Директор';
  const slots = [{ id: 'full', semantic: 'representative_developer' }, { id: 'name', semantic: 'representative_name', anchor: 'ФИО представителя заказчика' }, { id: 'job', semantic: 'representative_position', anchor: 'Должность представителя застройщика' }];
  const result = applyProject(slots, {}, {}, rows);
  assert.equal(result.values.full, 'Директор, Иванов И.И.'); assert.equal(result.values.name, 'Иванов И.И.'); assert.equal(result.values.job, 'Директор');
  assert.equal(applyProject([{ id: 'ambiguous', semantic: 'representative_name' }], {}, {}, rows).values.ambiguous, undefined);
});
test('Old contacts and saved act links migrate without losing text or manual edits', () => {
  const rows = blocks(); rows[1].representativePosition = 'Директор';
  const result = applyProject([{ id: 'p', semantic: 'representative_customer' }], { p: 'Иванов' }, { p: { key: 'customer|contact', lastValue: 'Иванов' } }, rows);
  assert.equal(result.values.p, 'Директор, Иванов'); assert.equal(result.bindings.p.key, 'customer|representative');
  const explicitEmpty = validateProject([{ id: 'object', parent: null, role: 'Объект' }, { id: 'client', parent: 'object', role: 'Заказчик', contact: 'Старое значение', representativeName: '', representativePosition: 'Директор' }]);
  assert.equal(explicitEmpty[1].representativeName, ''); assert.equal(explicitEmpty[1].contact, '');
});
test('Technical customer and developer have different details and representatives', () => {
  const slots = ['technical_customer', 'customer', 'representative_customer', 'representative_technical_customer']
    .map(semantic => ({ id: semantic, semantic }));
  const rows = blocks();
  const empty = applyProject(slots, {}, {}, rows);
  assert.equal(empty.values.technical_customer, undefined);
  rows.push({ id: 'tc', parent: 'object', role: 'Технический заказчик', name: 'Техзаказчик', representativeName: 'Петров' });
  const result = applyProject(slots, {}, {}, rows);
  assert.equal(result.values.customer, 'Заказчик А');
  assert.equal(result.values.technical_customer, 'Техзаказчик');
  assert.equal(result.values.representative_customer, 'Иванов');
  assert.equal(result.values.representative_technical_customer, 'Петров');
});
