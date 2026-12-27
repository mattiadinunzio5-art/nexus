import { lang } from '../i18n';
import type {
  CausalChainResult,
  DocumentTable,
  LibrarySummary,
  LicenseRegistry,
  DiscoveryAnalysis,
  DiscoveryAnomaly,
  DiscoveryConnection,
  DiscoveryHypothesis,
  DiscoveryOverview,
  DiscoverySession,
  ForesightResult,
  TransmissionStep,
  AlertKind,
  Lesson,
  LessonSummary,
  ProjectComment,
  ProjectHistoryItem,
  SeriesAlert,
  AdminUser,
  Member,
  Plan,
  User,
  Briefing,
  Embed,
  NoteItem,
  Report,
  DocTable,
  ReportCheck,
  ReportTrace,
  TrashItem,
  StorageCheck,
  HypothesisEdit,
  SectionVersion,
  ReportSummary,
  SimulationRun,
  SimulationSummary,
  ResearchRun,
  RunSummary,
  Analysis,
  Comparison,
  CredentialInfo,
  Preset,
  SeriesDetail,
  SeriesInfo,
  EntityType,
  Entity,
  EventInput,
  GraphData,
  HistoricalEvent,
  KnowledgeItem,
  Relation,
  Timeline,
  AskResult,
  Chunk,
  DocumentInfo,
  RetrievalResult,
  Source,
  SourceInput,
  Activity,
  Connector,
  Dashboard,
  DashboardLayout,
  Module,
  Notification,
  Project,
  ProjectInput,
  SectionReview,
  DocumentProposals,
  ProjectStatus,
  SearchResult,
  SystemStatus,
  SourceAssessment,
} from './types';

/** Errore uniforme: riflette il formato {error: {code, message, details}} del backend. */
export interface AuthConfig {
  mode: 'local' | 'multi' | 'supabase';
  allow_registration: boolean;
  /** Demo pubblica in sola lettura disponibile (versione online). */
  demo?: boolean;
  supabase_url?: string | null;
  supabase_anon_key?: string | null;
  site_url?: string | null;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

// In locale il frontend parla con /api (proxy di Vite). Online VITE_API_URL indica il server della piattaforma.
const API_ORIGIN = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/+$/, '') ?? '';
const BASE = `${API_ORIGIN}/api`;

/** Versione online: fornisce il token di sessione dell'account (Supabase) da inviare al server. */
let tokenProvider: (() => Promise<string | null>) | null = null;
export function setTokenProvider(fn: (() => Promise<string | null>) | null) {
  tokenProvider = fn;
}

async function authHeaders(): Promise<Record<string, string>> {
  const token = tokenProvider ? await tokenProvider() : null;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** Scarica un file dal server (con le credenziali) e lo salva sul dispositivo. */
export async function downloadFile(path: string, fallbackName = 'download'): Promise<void> {
  const res = await fetch(BASE + path, { credentials: 'same-origin', headers: { 'X-Nexus-Client': 'web', 'X-Nexus-Lang': lang(), ...(await authHeaders()) } });
  if (!res.ok) {
    let msg = `Errore HTTP ${res.status}`;
    try {
      msg = ((await res.json()) as { error?: { message?: string } }).error?.message ?? msg;
    } catch {
      /* non JSON */
    }
    throw new ApiError(res.status, `http_${res.status}`, msg);
  }
  const cd = res.headers.get('content-disposition') ?? '';
  const m = /filename\*=UTF-8''([^;]+)/i.exec(cd) ?? /filename="?([^";]+)"?/i.exec(cd);
  const name = m ? decodeURIComponent(m[1]) : fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Query string dai soli parametri valorizzati. */
export function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
}

/** Richieste che si possono ripetere senza effetti doppi (letture e ricerche). */
const RETRYABLE_POST = ['/research/ask', '/research/search', '/credentials/ai-accounts/models'];
const RETRY_DELAYS = import.meta.env.MODE === 'test' ? [0, 0] : [3000, 8000, 15000];
const TIMEOUT_MS = 120_000;

export const NETWORK_MESSAGES = {
  offline: 'Sei offline: controlla la connessione a Internet e riprova.',
  waking: 'Il server NEXUS non risponde: sul piano gratuito può impiegare fino a un minuto per riavviarsi dopo un periodo di inattività. Riprova tra poco.',
  timeout: "La richiesta ha impiegato troppo tempo (oltre 2 minuti): riprova, oppure restringi la ricerca a meno documenti.",
};

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Avvisa l'interfaccia mentre si riprova (banner «riconnessione in corso»). */
function announce(state: 'retrying' | 'ok') {
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('nexus:connection', { detail: state }));
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase();
  const canRetry = method === 'GET' || RETRYABLE_POST.some((p) => path.startsWith(p));
  let res: Response | undefined;
  for (let attempt = 0; ; attempt++) {
    const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : undefined;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), TIMEOUT_MS) : undefined;
    let failure: 'network' | 'timeout' | 'unavailable' | undefined;
    try {
      res = await fetch(BASE + path, {
        ...init,
        signal: ctrl?.signal,
        credentials: 'same-origin',
        headers: {
          // Intestazione richiesta dal backend per le modifiche autenticate via cookie (protezione CSRF).
          'X-Nexus-Client': 'web',
          'X-Nexus-Lang': lang(),
          ...(await authHeaders()),
          ...(init.body && !(init.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
          ...(init.headers as Record<string, string> | undefined),
        },
      });
      // 502/503/504: il server si sta riavviando o il proxy non lo raggiunge.
      if ([502, 503, 504].includes(res.status)) failure = 'unavailable';
    } catch (e) {
      failure = (e as { name?: string })?.name === 'AbortError' ? 'timeout' : 'network';
    } finally {
      if (timer) clearTimeout(timer);
    }
    if (!failure) {
      if (attempt > 0) announce('ok');
      break;
    }
    if (canRetry && failure !== 'timeout' && attempt < RETRY_DELAYS.length) {
      announce('retrying');
      await sleep(RETRY_DELAYS[attempt]);
      continue;
    }
    announce('ok');
    if (typeof navigator !== 'undefined' && navigator.onLine === false) throw new ApiError(0, 'offline', NETWORK_MESSAGES.offline);
    if (failure === 'timeout') throw new ApiError(0, 'timeout', NETWORK_MESSAGES.timeout);
    throw new ApiError(res?.status ?? 0, 'network_error', NETWORK_MESSAGES.waking);
  }
  if (!res) throw new ApiError(0, 'network_error', NETWORK_MESSAGES.waking);
  if (res.status === 204) return undefined as T;
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    /* risposta non JSON */
  }
  if (res.status === 401 && typeof window !== 'undefined') window.dispatchEvent(new Event('nexus:unauthorized'));
  if (!res.ok) {
    const err = (body as { error?: { code?: string; message?: string; details?: unknown } } | null)?.error;
    throw new ApiError(res.status, err?.code ?? `http_${res.status}`, err?.message ?? `Errore HTTP ${res.status}`, err?.details);
  }
  return body as T;
}

export type FeedbackInput = {
  name: string; email: string; role: 'docente' | 'ricercatore' | 'dottorando' | 'studente' | 'altro'; affiliation: string;
  subject: string; tried: string; helped: string; wrong: string; missing: string; use_again: 'si' | 'forse' | 'no' | '';
  value: string; usefulness: number | null; accuracy: number | null; contact_ok: boolean; lang: 'it' | 'en'; source: string;
  website: string;
};
export type FeedbackItem = Omit<FeedbackInput, 'website'> & { id: number; created_at: string };

const json = (method: string, data?: unknown): RequestInit => ({
  method,
  body: data === undefined ? undefined : JSON.stringify(data),
});

export type ScopeParams = { origin?: 'mine' | 'library'; project_id?: number };
export type ProjectItemType = 'document' | 'source' | 'event' | 'entity' | 'series' | 'relation';
export interface ProjectOverview {
  project_id: number; role: string; counts: Record<ProjectItemType, number>; from_library: number; verified_sources: number;
  reports: { id: number; title: string; status: string }[]; research_runs: number;
  checks: { key: string; label: string; ok: boolean; detail?: string }[]; progress: number;
}

export const api = {
  projectOverview: (id: number) => request<ProjectOverview>(`/projects/${id}/overview`),
  projectItems: (id: number, item_type: ProjectItemType) => request<{ id: number; label: string; library: boolean }[]>(`/projects/${id}/items${qs({ item_type })}`),
  addProjectItem: (id: number, item_type: ProjectItemType, item_id: number) => request<{ linked: boolean }>(`/projects/${id}/items`, json('POST', { item_type, item_id })),
  removeProjectItem: (id: number, item_type: ProjectItemType, item_id: number) => request<void>(`/projects/${id}/items/${item_type}/${item_id}`, { method: 'DELETE' }),
  linkedProjects: (item_type: ProjectItemType, item_id: number) => request<number[]>(`/projects/linked/${item_type}/${item_id}`),
  health: () => request<{ status: 'ok'; version: string }>('/health'),
  sendFeedback: (data: FeedbackInput) => request<{ ok: boolean; id?: number }>('/feedback', json('POST', data)),
  feedbackList: () => request<FeedbackItem[]>('/feedback'),
  systemStatus: () => request<SystemStatus>('/system/status'),

  modules: () => request<Module[]>('/modules'),
  module: (id: string) => request<Module>(`/modules/${encodeURIComponent(id)}`),

  dashboard: () => request<Dashboard>('/dashboard'),
  saveLayout: (layout: DashboardLayout) => request<DashboardLayout>('/dashboard/layout', json('PUT', layout)),

  projects: (status?: ProjectStatus) => request<Project[]>(`/projects${status ? `?status=${status}` : ''}`),
  createProject: (data: { title: string; description: string } & ProjectInput) => request<Project>('/projects', json('POST', data)),
  updateProject: (id: number, data: ProjectInput) =>
    request<Project>(`/projects/${id}`, json('PATCH', data)),
  deleteProject: (id: number) => request<void>(`/projects/${id}?confirm=true`, { method: 'DELETE' }),

  activity: (limit = 50, offset = 0) => request<Activity[]>(`/activity?limit=${limit}&offset=${offset}`),

  notifications: (unreadOnly = false) => request<Notification[]>(`/notifications${unreadOnly ? '?unread_only=true' : ''}`),
  markRead: (id: number) => request<Notification>(`/notifications/${id}/read`, { method: 'POST' }),
  markAllRead: () => request<{ updated: number }>('/notifications/read-all', { method: 'POST' }),

  connectors: () => request<Connector[]>('/connectors'),
  checkConnector: (id: string) => request<Connector>(`/connectors/${encodeURIComponent(id)}/check`, { method: 'POST' }),

  search: (q: string) => request<SearchResult>(`/search?q=${encodeURIComponent(q)}`),

  // Fase 2
  documents: (params: { project_id?: number; category?: string; origin?: 'mine' | 'library' } = {}) => request<DocumentInfo[]>(`/documents${qs(params)}`),
  document: (id: number) => request<DocumentInfo>(`/documents/${id}`),
  uploadDocument: (form: FormData) => request<DocumentInfo>('/documents', { method: 'POST', body: form }),
  importGutenberg: (data: { ebook_id: number; title: string; author: string }) =>
    request<DocumentInfo>('/documents/gutenberg', json('POST', data)),
  updateDocument: (id: number, data: Partial<DocumentInfo>) => request<DocumentInfo>(`/documents/${id}`, json('PATCH', data)),
  deleteDocument: (id: number) => request<{ deleted: boolean; storage_verified: boolean; trash_id: number; recoverable: boolean; recoverable_until: string | null }>(`/documents/${id}?confirm=true`, { method: 'DELETE' }),
  documentTrash: () => request<TrashItem[]>('/documents/trash'),
  restoreDocument: (trashId: number) => request<DocumentInfo>(`/documents/trash/${trashId}/restore`, { method: 'POST' }),
  purgeDocument: (trashId: number) => request<void>(`/documents/trash/${trashId}?confirm=true`, { method: 'DELETE' }),
  storageCheck: () => request<{ last: StorageCheck | null }>('/admin/storage/check'),
  runStorageCheck: () => request<StorageCheck>('/admin/storage/check', { method: 'POST' }),
  storageCleanup: () => request<{ removed_orphans: string[]; purged_trash: number[]; failed: unknown[] }>('/admin/storage/cleanup?confirm=true', { method: 'POST' }),
  chunks: (id: number, offset = 0, limit = 50) => request<Chunk[]>(`/documents/${id}/chunks?offset=${offset}&limit=${limit}`),
  documentFilePath: (id: number) => `/documents/${id}/file`,

  sources: (q?: string, scope: ScopeParams & { limit?: number; offset?: number } = {}) => request<Source[]>(`/sources${qs({ q, ...scope })}`),
  findSources: (params: { q?: string; origin?: 'mine' | 'library'; limit?: number; project_id?: number }) => request<Source[]>(`/sources${qs(params)}`),
  source: (id: number) => request<Source>(`/sources/${id}`),
  createSource: (data: Partial<SourceInput>) => request<Source>('/sources', json('POST', data)),
  updateSource: (id: number, data: Partial<SourceInput>) => request<Source>(`/sources/${id}`, json('PUT', data)),
  verifySource: (id: number, method: 'user' | 'registry', note = '') =>
    request<Source>(`/sources/${id}/verify`, json('POST', { method, note })),
  sourceAssessment: (id: number) => request<SourceAssessment>(`/sources/${id}/assessment`),
  deleteSource: (id: number) => request<void>(`/sources/${id}?confirm=true`, { method: 'DELETE' }),

  researchSearch: (q: string, mode = 'hybrid', limit = 10) =>
    request<RetrievalResult>(`/research/search${qs({ q, mode, limit })}`),
  reviewSection: (reportId: number, sectionId: number) => request<SectionReview>(`/reports/${reportId}/sections/${sectionId}/review`, { method: 'POST' }),
  documentTables: (id: number) => request<DocumentTable[]>(`/documents/${id}/tables`),
  tableToSeries: (id: number, index: number, data: { column: number; name: string; unit: string; category: string }) =>
    request<{ id: number; name: string; import_warnings: string[] }>(`/documents/${id}/tables/${index}/series`, json('POST', data)),
  extractFromDocument: (id: number, apply = false) => request<DocumentProposals>(`/documents/${id}/extract${apply ? '?apply=true' : ''}`, { method: 'POST' }),
  ask: (question: string, document_ids?: number[], use_ai = false, project_id?: number) =>
    request<AskResult>('/research/ask', json('POST', { question, document_ids, use_ai, project_id })),

  // Fase 3
  events: (params: Record<string, string | number | undefined> = {}) => request<HistoricalEvent[]>(`/history/events${qs(params)}`),
  event: (id: number) => request<HistoricalEvent>(`/history/events/${id}`),
  createEvent: (data: EventInput) => request<HistoricalEvent>('/history/events', json('POST', data)),
  updateEvent: (id: number, data: EventInput) => request<HistoricalEvent>(`/history/events/${id}`, json('PUT', data)),
  deleteEvent: (id: number) => request<void>(`/history/events/${id}?confirm=true`, { method: 'DELETE' }),
  linkEventSource: (id: number, source_id: number, pages = '') => request<HistoricalEvent>(`/history/events/${id}/sources`, json('POST', { source_id, pages })),
  unlinkEventSource: (id: number, source_id: number) => request<HistoricalEvent>(`/history/events/${id}/sources/${source_id}`, { method: 'DELETE' }),
  addKnowledge: (id: number, data: Omit<KnowledgeItem, 'id' | 'known_since_year'> & { known_since_year: number | null }) => request<HistoricalEvent>(`/history/events/${id}/knowledge`, json('POST', data)),
  deleteKnowledge: (id: number, itemId: number) => request<HistoricalEvent>(`/history/events/${id}/knowledge/${itemId}`, { method: 'DELETE' }),
  linkEvents: (id: number, data: Record<string, unknown>) => request<Relation>(`/history/events/${id}/links`, json('POST', data)),
  timeline: (params: Record<string, string | number | boolean | undefined>) => request<Timeline>(`/history/timeline${qs(params)}`),

  graph: (params: { focus?: number; depth?: number; relation_types?: string[]; provenance?: string[]; entity_types?: string[]; project_id?: number }) => {
    const p = new URLSearchParams();
    if (params.project_id) p.set('project_id', String(params.project_id));
    if (params.focus) p.set('focus', String(params.focus));
    if (params.depth) p.set('depth', String(params.depth));
    for (const k of ['relation_types', 'provenance', 'entity_types'] as const) for (const v of params[k] ?? []) p.append(k, v);
    const s = p.toString();
    return request<GraphData>(`/graph${s ? `?${s}` : ''}`);
  },
  graphPath: (source: number, target: number) => request<{ found: boolean; entity_ids: number[]; relations: Relation[] }>(`/graph/path?source=${source}&target=${target}`),
  entities: (q?: string, entity_type?: EntityType) => request<Entity[]>(`/graph/entities${qs({ q, entity_type })}`),
  findEntities: (params: { q?: string; origin?: 'mine' | 'library'; limit?: number; project_id?: number }) => request<Entity[]>(`/graph/entities${qs(params)}`),
  entity: (id: number) => request<Entity>(`/graph/entities/${id}`),
  createEntity: (data: Partial<Entity>) => request<Entity>('/graph/entities', json('POST', data)),
  deleteEntity: (id: number) => request<void>(`/graph/entities/${id}?confirm=true`, { method: 'DELETE' }),
  entityRelations: (id: number) => request<Relation[]>(`/graph/entities/${id}/relations`),
  createRelation: (data: Record<string, unknown>) => request<Relation>('/graph/relations', json('POST', data)),
  deleteRelation: (id: number) => request<void>(`/graph/relations/${id}`, { method: 'DELETE' }),

  // Fase 4
  presets: () => request<Preset[]>('/finance/presets'),
  seriesList: (category?: string, q?: string, origin?: 'mine' | 'library', project_id?: number, offset?: number) => request<SeriesInfo[]>(`/finance/series${qs({ category, q, origin, project_id, offset })}`),
  series: (id: number) => request<SeriesDetail>(`/finance/series/${id}`),
  importSeries: (data: Record<string, unknown>) => request<SeriesDetail>('/finance/series/import', json('POST', data)),
  uploadSeries: (form: FormData) => request<SeriesDetail>('/finance/series/upload', { method: 'POST', body: form }),
  refreshSeries: (id: number) => request<SeriesDetail>(`/finance/series/${id}/refresh`, { method: 'POST' }),
  deleteSeries: (id: number) => request<void>(`/finance/series/${id}?confirm=true`, { method: 'DELETE' }),
  analysis: (id: number, ma: number[], returns = 'simple', metrics?: string) => {
    const p = new URLSearchParams({ returns });
    for (const w of ma) p.append('ma', String(w));
    if (metrics) p.set('metrics', metrics);
    return request<Analysis>(`/finance/series/${id}/analysis?${p}`);
  },
  compare: (data: { series_ids: number[]; target_frequency?: string | null; method: string; mode: string }) =>
    request<Comparison>('/finance/compare', json('POST', data)),

  credentials: () => request<CredentialInfo[]>('/credentials'),
  setCredential: (data: { provider: string; secret?: string; base_url?: string; model?: string }) => request<CredentialInfo>('/credentials', json('PUT', data)),
  deleteCredential: (provider: string) => request<void>(`/credentials/${provider}`, { method: 'DELETE' }),

  // Fase 5
  aiAccounts: () => request<{ id: string; name: string; key_url: string; free: string }[]>('/credentials/ai-accounts'),
  aiAccountModels: (service: string, key: string) => request<string[]>('/credentials/ai-accounts/models', json('POST', { service, key })),
  connectAiAccount: (service: string, key: string, model: string) => request<{ service: string; name: string; model: string }>('/credentials/ai-accounts/connect', json('POST', { service, key, model })),
  aiStatus: () => request<{ provider: string; shared: boolean; shared_available: boolean; daily_limit: number | null; used_today: number | null; usage_today?: { requests: number; failed: number; input_tokens: number; output_tokens: number; spend_eur: number; reserved_eur: number; daily_budget_eur: number | null }; platform_today?: { requests: number; failed: number; input_tokens: number; output_tokens: number; spend_eur: number; reserved_eur: number; total_daily_limit: number; daily_budget_eur: number | null; pricing_status: string } }>('/ai/provider'),
  usePlatformAI: () => request<void>('/ai/provider', { method: 'DELETE' }),
  aiPlatform: () => request<{ enabled: boolean; provider: string; daily_limit: number; total_daily_limit: number; daily_budget_eur: number | null; user_daily_budget_eur: number | null }>('/ai/platform'),
  setAiPlatform: (data: { enabled: boolean; provider: string; daily_limit: number; total_daily_limit: number; daily_budget_eur: number | null; user_daily_budget_eur: number | null }) => request<{ enabled: boolean; provider: string; daily_limit: number }>('/ai/platform', json('PUT', data)),
  selectProvider: (provider: string, effort = 'medium') => request<{ provider: string }>('/ai/provider', json('PUT', { provider, effort })),
  runs: () => request<RunSummary[]>('/research/runs'),
  run: (id: number) => request<ResearchRun>(`/research/runs/${id}`),
  createRun: (data: { question: string; series_ids?: number[]; project_id?: number | null }) => request<ResearchRun>('/research/runs', json('POST', data)),
  decideRun: (id: number, data: { decision: 'approve' | 'reject'; note?: string; accepted_relations?: number[] }) =>
    request<ResearchRun>(`/research/runs/${id}/decision`, json('POST', data)),

  // Fase 6
  runSimulation: (kind: string, data: Record<string, unknown>) => request<SimulationRun>(`/lab/simulations/${kind}`, json('POST', data)),
  simulations: () => request<SimulationSummary[]>('/lab/simulations'),
  simulation: (id: number) => request<SimulationRun>(`/lab/simulations/${id}`),
  renameSimulation: (id: number, title: string) => request<SimulationRun>(`/lab/simulations/${id}`, json('PATCH', { title })),
  deleteSimulation: (id: number) => request<void>(`/lab/simulations/${id}?confirm=true`, { method: 'DELETE' }),

  // Fase 8
  authConfig: () => request<AuthConfig>('/auth/config'),
  me: () => request<User>('/me'),
  login: (email: string, password: string) => request<User>('/auth/login', json('POST', { email, password })),
  register: (email: string, password: string, display_name: string) => request<User>('/auth/register', json('POST', { email, password, display_name })),
  logout: () => request<void>('/auth/logout', { method: 'POST' }),
  openDemo: (lang: 'it' | 'en' = 'it') => request<{ token: string; expires_at: string; lang?: 'it' | 'en' }>(`/auth/demo?lang=${lang}`, { method: 'POST' }),
  sessions: () => request<{ id: number; created_at: string; last_seen_at: string | null; user_agent: string; ip: string; current: boolean }[]>('/auth/sessions'),
  revokeSession: (id: number) => request<void>(`/auth/sessions/${id}`, { method: 'DELETE' }),
  assistantToken: () => request<{ active: boolean; created_at?: string; expires_at?: string; last_seen_at?: string | null }>('/auth/assistant-token'),
  createAssistantToken: () => request<{ token: string; expires_at: string }>('/auth/assistant-token', { method: 'POST' }),
  revokeAssistantToken: () => request<void>('/auth/assistant-token', { method: 'DELETE' }),
  changePassword: (current: string, next: string) => request<void>('/auth/password', json('POST', { current, new: next })),
  updateProfile: (display_name: string) => request<User>('/me', json('PATCH', { display_name })),
  usage: () => request<{ plan: Plan; usage: Record<string, number> }>('/me/usage'),
  plans: () => request<{ plans: Plan[]; payments_enabled: boolean; note: string }>('/billing/plans'),
  adminUsers: () => request<AdminUser[]>('/admin/users'),
  adminUpdateUser: (id: number, data: Partial<Pick<AdminUser, 'role' | 'plan' | 'is_active'>>) => request<AdminUser>(`/admin/users/${id}`, json('PATCH', data)),
  adminStats: () => request<Record<string, unknown>>('/admin/stats'),
  members: (projectId: number) => request<Member[]>(`/projects/${projectId}/members`),
  addMember: (projectId: number, email: string, role: string) => request<Member[]>(`/projects/${projectId}/members?confirm=true`, json('POST', { email, role })),
  removeMember: (projectId: number, userId: number) => request<Member[]>(`/projects/${projectId}/members/${userId}`, { method: 'DELETE' }),

  // Fase 7
  reports: (project_id?: number) => request<ReportSummary[]>(`/reports${qs({ project_id })}`),
  report: (id: number) => request<Report>(`/reports/${id}`),
  createReport: (data: { title: string; subtitle?: string; author?: string; project_id?: number | null }) => request<Report>('/reports', json('POST', data)),
  reportFromRun: (runId: number) => request<Report>(`/reports/from-run/${runId}`, { method: 'POST' }),
  updateReport: (id: number, data: Partial<Pick<Report, 'title' | 'subtitle' | 'author' | 'project_id' | 'source_ids' | 'consulted_ids' | 'citation_style' | 'template'>>) => request<Report>(`/reports/${id}`, json('PATCH', data)),
  updateSection: (id: number, sectionId: number, data: { title?: string; body?: string; embeds?: Embed[] }) => request<Report>(`/reports/${id}/sections/${sectionId}`, json('PUT', data)),
  addQuote: (id: number, sectionId: number, data: { text: string; document_id: number; locator: string; comment?: string }) =>
    request<Report>(`/reports/${id}/sections/${sectionId}/quote`, json('POST', data)),
  documentTable: (documentId: number) => request<DocTable>(`/reports-tables/${documentId}`),
  addChapter: (id: number, title: string, after_key: string) => request<Report>(`/reports/${id}/chapters`, json('POST', { title, after_key })),
  moveChapter: (id: number, sectionId: number, direction: number) => request<Report>(`/reports/${id}/chapters/${sectionId}/move?direction=${direction}`, { method: 'POST' }),
  deleteChapter: (id: number, sectionId: number) => request<Report>(`/reports/${id}/chapters/${sectionId}`, { method: 'DELETE' }),
  checkReport: (id: number) => request<ReportCheck>(`/reports/${id}/check`),
  traceReport: (id: number) => request<ReportTrace>(`/reports/${id}/trace`),
  sectionVersions: (id: number, sectionId: number) => request<SectionVersion[]>(`/reports/${id}/sections/${sectionId}/versions`),
  restoreVersion: (id: number, sectionId: number, versionId: number) => request<Report>(`/reports/${id}/sections/${sectionId}/versions/${versionId}/restore`, { method: 'POST' }),
  setReportStatus: (id: number, value: 'approved' | 'draft') => request<Report>(`/reports/${id}/status?value=${value}`, { method: 'POST' }),
  exportPath: (id: number, fmt: 'pdf' | 'docx' | 'latex') => `/reports/${id}/export/${fmt}`,
  deleteReport: (id: number) => request<void>(`/reports/${id}?confirm=true`, { method: 'DELETE' }),
  notes: (project_id?: number) => request<NoteItem[]>(`/notes${qs({ project_id })}`),
  createNote: (data: Partial<NoteItem>) => request<NoteItem>('/notes', json('POST', data)),
  updateNote: (id: number, data: Partial<NoteItem>) => request<NoteItem>(`/notes/${id}`, json('PUT', data)),
  deleteNote: (id: number) => request<void>(`/notes/${id}?confirm=true`, { method: 'DELETE' }),
  generateBriefing: (refresh_sources = false) => request<Briefing>('/briefings', json('POST', { refresh_sources })),
  briefings: () => request<Briefing[]>('/briefings'),

  // Roadmap: avvisi, collaborazione, BibTeX, lezioni
  alerts: (series_id?: number) => request<SeriesAlert[]>(`/finance/alerts${qs({ series_id })}`),
  createAlert: (data: { series_id: number; kind: AlertKind; threshold?: number | null }) => request<SeriesAlert>('/finance/alerts', json('POST', data)),
  setAlertActive: (id: number, active: boolean) => request<SeriesAlert>(`/finance/alerts/${id}?active=${active}`, { method: 'PATCH' }),
  deleteAlert: (id: number) => request<void>(`/finance/alerts/${id}`, { method: 'DELETE' }),
  checkAlerts: () => request<{ checked: number; errors: { series_id: number; error: string }[] }>('/finance/alerts/check', { method: 'POST' }),
  comments: (projectId: number) => request<ProjectComment[]>(`/projects/${projectId}/comments`),
  addComment: (projectId: number, body: string) => request<ProjectComment>(`/projects/${projectId}/comments`, json('POST', { body })),
  deleteComment: (projectId: number, id: number) => request<void>(`/projects/${projectId}/comments/${id}`, { method: 'DELETE' }),
  projectHistory: (projectId: number) => request<ProjectHistoryItem[]>(`/projects/${projectId}/history`),
  bibtexPath: () => '/sources/export.bib',
  importBibtex: (form: FormData) => request<{ created: number; skipped: { key: string; reason: string }[] }>('/sources/import/bibtex', { method: 'POST', body: form }),
  lessons: () => request<LessonSummary[]>('/lessons'),
  lesson: (id: string) => request<Lesson>(`/lessons/${encodeURIComponent(id)}`),
  // Discovery Intelligence
  librarySummary: () => request<LibrarySummary>('/library/summary'),
  licenses: () => request<LicenseRegistry>('/licenses'),
  discoveryOverview: (projectId?: number) => request<DiscoveryOverview>(`/discovery/overview${qs({ project_id: projectId })}`),
  discoverySessions: (origin?: 'mine' | 'library', projectId?: number) => request<DiscoverySession[]>(`/discovery/sessions${qs({ origin, project_id: projectId })}`),
  discoverySession: (id: number) => request<DiscoverySession>(`/discovery/sessions/${id}`),
  startDiscovery: (mode: 'guided' | 'autonomous', query = '', projectId?: number | null) =>
    request<DiscoverySession>('/discovery/sessions', json('POST', { mode, query, project_id: projectId ?? undefined })),
  controlDiscovery: (id: number, action: 'pause' | 'resume' | 'stop') => request<DiscoverySession>(`/discovery/sessions/${id}/${action}`, { method: 'POST' }),
  discoveryConnections: (params: { status?: string; kind?: string; session_id?: number; origin?: 'mine' | 'library' } = {}) => request<DiscoveryConnection[]>(`/discovery/connections${qs(params)}`),
  discoveryConnection: (id: number) => request<DiscoveryConnection>(`/discovery/connections/${id}`),
  setConnectionStatus: (id: number, status: 'new' | 'accepted' | 'dismissed') => request<DiscoveryConnection>(`/discovery/connections/${id}/status`, json('POST', { status })),
  hypothesisFromConnection: (id: number) => request<DiscoveryHypothesis>(`/discovery/connections/${id}/hypothesis`, { method: 'POST' }),
  discoveryHypotheses: (params: { status?: string; archived?: boolean; origin?: 'mine' | 'library' } = {}) => request<DiscoveryHypothesis[]>(`/discovery/hypotheses${qs(params)}`),
  discoveryHypothesis: (id: number) => request<DiscoveryHypothesis>(`/discovery/hypotheses/${id}`),
  verifyHypothesis: (id: number) => request<DiscoveryHypothesis>(`/discovery/hypotheses/${id}/verify`, { method: 'POST' }),
  editHypothesis: (id: number, data: HypothesisEdit) => request<DiscoveryHypothesis>(`/discovery/hypotheses/${id}`, json('PATCH', data)),
  decideHypothesis: (id: number, status: string, note: string) => request<DiscoveryHypothesis>(`/discovery/hypotheses/${id}/decision`, json('POST', { status, note })),
  archiveHypothesis: (id: number, archived: boolean) => request<DiscoveryHypothesis>(`/discovery/hypotheses/${id}/archive?archived=${archived}`, { method: 'POST' }),
  hypothesisToGraph: (id: number) => request<DiscoveryHypothesis>(`/discovery/hypotheses/${id}/graph`, { method: 'POST' }),
  discoveryAnomalies: (status?: string, origin?: 'mine' | 'library') => request<DiscoveryAnomaly[]>(`/discovery/anomalies${qs({ status, origin })}`),
  updateAnomaly: (id: number, status: string, note: string) => request<DiscoveryAnomaly>(`/discovery/anomalies/${id}`, json('POST', { status, note })),
  causalChains: (start: number, end: number, max_depth = 5) => request<DiscoveryAnalysis<CausalChainResult>>('/discovery/causal/chains', json('POST', { start, end, max_depth })),
  causalTemplates: () => request<{ id: string; title: string; steps: { label: string; connector: string; series_id: string }[] }[]>('/discovery/causal/templates'),
  transmission: (series_ids: number[], labels: string[]) => request<DiscoveryAnalysis<{ steps: TransmissionStep[]; notes: string[] }>>('/discovery/causal/transmission', json('POST', { series_ids, labels })),
  foresight: (variables: { series_id: number; favorable: 'up' | 'down' }[], horizon_years: number, triggers: string[]) =>
    request<DiscoveryAnalysis<ForesightResult>>('/discovery/foresight', json('POST', { variables, horizon_years, triggers })),
  discoveryAnalyses: (kind?: string) => request<DiscoveryAnalysis[]>(`/discovery/analyses${qs({ kind })}`),
  discoveryAnalysis: (id: number) => request<DiscoveryAnalysis>(`/discovery/analyses/${id}`),
  deleteDiscoveryAnalysis: (id: number) => request<void>(`/discovery/analyses/${id}`, { method: 'DELETE' }),
  startLesson: (id: string) => request<{ project_id: number; note_id: number; sources_added: number }>(`/lessons/${encodeURIComponent(id)}/start`, { method: 'POST' }),
};
