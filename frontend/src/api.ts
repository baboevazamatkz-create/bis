// Клиент API BIS: JWT в localStorage, JSON и multipart-запросы, скачивание файлов с авторизацией.
// В демо-сборке (VITE_DEMO=1) запросы обслуживает mock на снимке данных настоящего backend.
import { mockApi, mockBlob } from "./demo/mock";

export const DEMO = import.meta.env.VITE_DEMO === "1";

const TOKEN_KEY = "bis_token";
let organizationScope = "";
export function setOrganizationScope(id: string) { organizationScope = id; }
export function activeProject(): string {
  try { return localStorage.getItem(`bis:project:${organizationScope}`) ?? ""; } catch { return ""; }
}
export function setActiveProject(id: string) {
  try { if (id) localStorage.setItem(`bis:project:${organizationScope}`, id); else localStorage.removeItem(`bis:project:${organizationScope}`); } catch { /* optional */ }
  window.dispatchEvent(new Event("bis:project"));
}
function projectHeader(headers: Headers) {
  const project = activeProject();
  if (project) headers.set("X-BIS-Project", project);
}

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string | null) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* хранилище недоступно — токен живёт до перезагрузки */
  }
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function detail(data: unknown, status?: number): string {
  if (data && typeof data === "object" && "detail" in data) {
    const d = (data as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((e) => `${(e.loc ?? []).join(".")}: ${e.msg}`).join("; ");
  }
  return status ? `Ошибка сервера (HTTP ${status}). Подробности — в окне запуска BIS.` : "Ошибка запроса";
}

type RequestOptions = RequestInit & { timeoutMs?: number };

// Keep the deadline active through response body consumption, not just headers.
async function request<T>(path: string, options: RequestOptions, read: (response: Response) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  let timedOut = false;
  const abort = () => controller.abort();
  if (options.signal?.aborted) abort();
  else options.signal?.addEventListener('abort', abort, { once: true });
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, options.timeoutMs ?? 30_000);
  try {
    const response = await fetch(`/api${path}`, { ...options, signal: controller.signal });
    return await read(response);
  } catch (e) {
    if (controller.signal.aborted) throw new ApiError(timedOut ? 408 : 499, timedOut
      ? (path === '/ai/models/check' || path === '/workspace/ocr-check'
          ? 'BIS не завершил проверку ИИ вовремя. Это тайм-аут запроса, а не удаление ключа. Подробности записаны в logs/bis.log и logs/thread-dump.log.'
          : (options.method && !['GET', 'HEAD'].includes(options.method.toUpperCase())
            ? 'BIS не подтвердил выполнение операции вовремя. Проверьте результат перед повтором. Подробности: logs/bis.log и logs/thread-dump.log.'
            : 'BIS не вернул данные вовремя. Проверьте состояние сервера; подробности: logs/bis.log и logs/thread-dump.log.'))
      : 'Ожидание запроса остановлено. Операция на сервере могла продолжиться.');
    if (e instanceof TypeError) throw new ApiError(503, 'Нет связи с BIS. Проверьте окно запуска программы и повторите запрос.');
    throw e;
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener('abort', abort);
  }
}

export async function api<T = unknown>(path: string, options: RequestOptions & { json?: unknown } = {}): Promise<T> {
  if (DEMO) return mockApi<T>(path, options.method ?? "GET", options.json ?? options.body);
  const headers = new Headers(options.headers);
  if (!path.startsWith("/auth")) projectHeader(headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let body = options.body;
  if (options.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(options.json);
  }
  return request(path, { ...options, headers, body }, async (res) => {
  if (res.status === 401) {
    setToken(null);
    window.dispatchEvent(new Event("bis:logout"));
  }
  if (res.status === 204) return undefined as T;
  let invalidJson = false;
  const data = await res.json().catch(() => { invalidJson = true; return null; });
  if (!res.ok) throw new ApiError(res.status, detail(data, res.status));
  if (invalidJson) throw new ApiError(502, "Сервер вернул некорректный ответ. Обновите BIS и повторите запрос.");
  return data as T;
  });
}

export interface StreamEvent { type: "step" | "route" | "done" | "error"; label?: string; title?: string; agent?: string; reply?: unknown; detail?: string }

/** Ответ ассистента потоком: шаги работы приходят по мере выполнения, в конце — ответ целиком. */
export async function streamChat<T>(body: unknown, onEvent: (e: StreamEvent) => void,
  options: { signal?: AbortSignal; timeoutMs?: number } = {}): Promise<T> {
  if (DEMO) return api<T>("/chat", { method: "POST", json: body });
  const headers = new Headers({ "Content-Type": "application/json", Accept: "text/event-stream" });
  projectHeader(headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const controller = new AbortController();
  let timedOut = false;
  const abort = () => controller.abort();
  if (options.signal?.aborted) abort();
  else options.signal?.addEventListener("abort", abort, { once: true });
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, options.timeoutMs ?? 240_000);
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  try {
    const res = await fetch("/api/chat/stream", { method: "POST", headers, body: JSON.stringify(body), signal: controller.signal });
    if (!res.ok || !res.body) throw new ApiError(res.status, detail(await res.json().catch(() => ({})), res.status));
    reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf = (buf + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
      let cut: number;
      while ((cut = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        const data = chunk.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trimStart()).join("\n");
        if (!data) continue;
        const e = JSON.parse(data) as StreamEvent;
        onEvent(e);
        if (e.type === "done") return e.reply as T;
        if (e.type === "error") throw new ApiError(400, String(e.detail ?? "Ошибка"));
      }
    }
    throw new ApiError(500, "Ответ прервался — повторите вопрос");
  } catch (e) {
    if (controller.signal.aborted) throw new ApiError(timedOut ? 408 : 499,
      timedOut ? "Сервер не завершил ответ вовремя. Проверьте подключение модели и окно запуска BIS." :
        "Запрос остановлен. Если создавался документ, проверьте реестр перед повтором.");
    throw e;
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", abort);
    controller.abort();
    if (reader) { await reader.cancel().catch(() => {}); reader.releaseLock(); }
  }
}

export async function upload<T = unknown>(path: string, form: FormData): Promise<T> {
  return api<T>(path, { method: "POST", body: form, timeoutMs: 600_000 });
}

function responseFilename(res: Response): string | null {
  const disposition = res.headers.get('Content-Disposition') ?? '';
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  try { if (encoded) return decodeURIComponent(encoded[1]); } catch { /* use plain filename */ }
  return /filename="([^"\r\n]+)"/i.exec(disposition)?.[1] ?? null;
}

export async function fetchFile(path: string, init: RequestOptions = {}): Promise<{ blob: Blob; filename: string | null; headers: Headers }> {
  if (DEMO) return { blob: await mockBlob(path), filename: null, headers: new Headers() };
  const headers = new Headers(init.headers);
  projectHeader(headers);
  const token = getToken();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  return request(path, { timeoutMs: 90_000, ...init, headers }, async (res) => {
    if (!res.ok) throw new ApiError(res.status, detail(await res.json().catch(() => null), res.status));
    return { blob: await res.blob(), filename: responseFilename(res), headers: res.headers };
  });
}

/** Файл/предпросмотр с авторизацией как Blob (для изображений и аудио). */
export async function fetchBlob(path: string, init: RequestOptions = {}): Promise<Blob> {
  return (await fetchFile(path, init)).blob;
}

export async function download(path: string, fallbackName = "document") {
  if (DEMO) {
    // в демо-странице скачивание недоступно — показываем предпросмотр документа
    window.dispatchEvent(new CustomEvent("bis:preview", { detail: path }));
    return;
  }
  const token = getToken();
  const headers = new Headers(); projectHeader(headers);
  if (token) headers.set('Authorization', `Bearer ${token}`);
  return request(path, { headers, timeoutMs: 90_000 }, async (res) => {
  if (!res.ok) throw new ApiError(res.status, "Не удалось скачать файл");
  const name = responseFilename(res) || fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
}

/** Открыть документ: PDF, картинки и текст — в новой вкладке, остальное (Word, Excel, DWG) — скачать. */
export async function openFile(path: string, fallbackName = "document", page?: number | null) {
  if (DEMO) return download(path, fallbackName);
  const tab = window.open("", "_blank"); // окно открываем сразу по нажатию — иначе браузер его заблокирует
  try {
    const { blob, filename } = await fetchFile(path);
    if (tab && /^(application\/pdf|image\/|text\/)/.test(blob.type)) {
      // PDF открывается сразу на странице, где найден ответ
      tab.location.href = URL.createObjectURL(blob) + (page && blob.type === "application/pdf" ? `#page=${page}` : "");
      return;
    }
    tab?.close();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a"); a.href = url; a.download = filename || fallbackName; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  } catch (e) {
    tab?.close();
    throw e;
  }
}

// --- типы -------------------------------------------------------------------------------------

export interface User {
  id: string;
  email: string;
  full_name: string;
  position: string | null;
  role: string;
  is_platform_admin: boolean;
  organization_id: string;
}

export interface Citation {
  used?: boolean;
  fact_snapshot_id?: string;
  object_id?: string;
  source_id?: string;
  chunk_id: string;
  citation: string;
  title: string;
  content: string;
  status: string;
  section_path: string | null;
  page?: number | null;
  document_id?: string | null;
}

export interface DocRef {
  claim_checks?: import('./pages/Verification').Claim[];
  rule_checks?: import('./pages/Verification').Check[];
  created?: boolean;
  id: string;
  kind: string;
  title: string;
  status: string;
  number: string | null;
  related_values?: DocRef['field_evidence'];
  field_evidence?: { field: string; value: unknown; entity_type: string; source: {
    type: string; id?: string | null; version?: string | null; title?: string; snapshot_id?: string; has_file?: boolean; page?: number | null; fragment?: string | null; level?: string;
  }; status: string; current: boolean; conflicts: string[]; method: string }[];
}

export interface ChatReply {
  workflow?: { title: string; stage: string; subject?: string; verified: boolean; missing: string[]; evidence: number;
    coverage?: { read: number; candidates: number; unread: unknown[]; partial: unknown[]; failed: unknown[] } };
  claim_checks?: DocRef['claim_checks'];
  session_id: string;
  agent: string;
  agent_title: string;
  routed_by: string;
  text: string;
  citations: Citation[];
  documents: DocRef[];
  trace: { tool: string; error: boolean }[];
  provider: string | null;
  model: string | null;
}

export interface Issue {
  level: "error" | "warning";
  field: string;
  message: string;
}

export interface DocumentRow {
  id: string;
  kind: string;
  title: string;
  number: string | null;
  date: string | null;
  status: string;
  source: string;
  file_name: string | null;
  issues: Issue[];
  created_by: string | null;
  created_at: string;
  reject_reason: string | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  data?: Record<string, any>;
}

export interface Source {
  id: string;
  kind: string;
  title: string;
  designation: string | null;
  status: string;
  chunk_count: number;
  is_global: boolean;
  file_name: string | null;
  meta: Record<string, unknown>;
}

export const STATUS_LABELS: Record<string, string> = {
  draft: "Черновик",
  on_approval: "На согласовании",
  approved: "Утверждён",
  rejected: "Отклонён",
  signed: "Подписан",
  registered: "Зарегистрирован",
  closed: "Закрыт",
  active: "Действует",
  cancelled: "Отменён",
  replaced: "Заменён",
  unknown: "Не проверен",
};

// --- ИИ-конвейер ---------------------------------------------------------------------------------

export interface Evidence {
  type: string;
  label: string | null;
  id?: string;
  event_id?: string;
}

export interface AIAction {
  id: string;
  event_id: string | null;
  specialist: string;
  specialist_title: string;
  kind: string;
  kind_title: string;
  title: string;
  summary: string | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  payload: Record<string, any>;
  evidence: Evidence[];
  confidence: number;
  severity: "info" | "warning" | "critical";
  status: "proposed" | "applied" | "rejected" | "failed" | "new";
  auto: boolean;
  corrected: boolean;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  result: Record<string, any>;
  object_id: string | null;
  reviewed_at: string | null;
  reason: string | null;
  created_at: string | null;
  editable: string[];
}

export interface IntakeEvent {
  id: string;
  created_at: string | null;
  source: string;
  kind: "photo" | "voice" | "document" | "text";
  text: string | null;
  file_name: string | null;
  mime: string | null;
  file_url: string | null;
  object_id: string | null;
  object_name: string | null;
  sender: string | null;
  status: string;
  detected_type: string | null;
  dispatcher: { type: string; title: string; confidence: number; by: string } | null;
  transcript: string | null;
  excerpt: string | null;
  reply: string | null;
  needs_ocr: boolean;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  vision: Record<string, any> | null;
  error: string | null;
  document_id: string | null;
  actions: AIAction[];
}
