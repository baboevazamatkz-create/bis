import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';

export function buildInfo(root) {
  const unknown = { sha: null, built_at: null, release: null, dirty: null };
  if (process.env.BIS_BUILD_METADATA_FILE) {
    return JSON.parse(readFileSync(process.env.BIS_BUILD_METADATA_FILE, 'utf8'));
  }
  try {
    const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
    const top = git('rev-parse', '--show-toplevel');
    if (top.replaceAll('\\', '/') !== root.replaceAll('\\', '/')) return unknown;
    const sha = git('rev-parse', 'HEAD');
    return { sha, built_at: new Date().toISOString(), release: 'pto_' + sha.slice(0, 12),
      dirty: !!git('status', '--porcelain', '--untracked-files=normal') };
  } catch {
    return unknown;
  }
}
