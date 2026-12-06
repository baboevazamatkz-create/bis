import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import ts from 'typescript';
const source = readFileSync(new URL('./model.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { initialBlocks, readBlocks, descendants } = await import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));

test('Persisted object and participant details survive a round trip', () => {
  const rows = initialBlocks();
  rows[0].name = 'Объект <тест>';
  rows[4].inn = '7701234567';
  assert.deepEqual(readBlocks(JSON.stringify(rows)), rows);
});
test('Cycles, missing parents and duplicate identifiers are rejected', () => {
  for (const change of [rows => { rows[1].parent = rows[4].id; }, rows => { rows[1].parent = 'missing'; }, rows => { rows[1].id = rows[0].id; }]) {
    const rows = initialBlocks(); change(rows);
    assert.throws(() => readBlocks(JSON.stringify(rows)));
  }
});
test('Parent choices exclude the selected participant and all its descendants', () => {
  const rows = initialBlocks();
  const excluded = descendants(rows, 'general');
  assert.ok(excluded.has('general') && excluded.has('contractor') && excluded.has('sub-1') && excluded.has('sub-2'));
  assert.ok(!excluded.has('object') && !excluded.has('customer'));
});
test('Multiple roots and invalid persisted data cannot silently replace the scheme', () => {
  const rows = initialBlocks(); rows[1].parent = null;
  assert.throws(() => readBlocks(JSON.stringify(rows)));
  assert.throws(() => readBlocks('{broken'));
  assert.throws(() => readBlocks('[]'));
});
