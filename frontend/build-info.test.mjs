import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { buildInfo } from './build-info.mjs';

test('frontend provenance: missing Git, correct repository, dirty tree and unrelated ancestor', () => {
  const root = mkdtempSync(join(tmpdir(), 'bis-frontend-identity-'));
  try {
    const unknown = { sha: null, built_at: null, release: null, dirty: null };
    assert.deepEqual(buildInfo(root), unknown);
    const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8' }).trim();
    git('init', '-q');
    writeFileSync(join(root, 'source.txt'), 'committed');
    git('add', '.');
    git('-c', 'user.name=BIS Test', '-c', 'user.email=bis@example.invalid', 'commit', '-qm', 'fixture');
    const clean = buildInfo(root);
    assert.equal(clean.sha, git('rev-parse', 'HEAD'));
    assert.equal(clean.dirty, false);
    assert(clean.built_at.endsWith('Z'));
    writeFileSync(join(root, 'source.txt'), 'uncommitted');
    assert.equal(buildInfo(root).dirty, true);
    const unrelated = join(root, 'unrelated'); mkdirSync(unrelated);
    assert.deepEqual(buildInfo(unrelated), unknown);
  } finally { rmSync(root, { recursive: true, force: true }); }
});
