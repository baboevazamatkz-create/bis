import './workspace.css';

declare const __BIS_BUILD__: { sha: string | null; dirty: boolean | null };
const label = document.getElementById('build');
if (label) label.textContent = __BIS_BUILD__.sha
  ? __BIS_BUILD__.sha.slice(0, 8) + (__BIS_BUILD__.dirty ? ' · с изменениями' : '')
  : 'неизвестна';
