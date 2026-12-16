// Contratto con il backend (nexus/backend/nexus/api/schemas.py).

export type ModuleStatus = 'in_preparation' | 'partial' | 'available';

export interface Module {
  id: string;
  code: string;
  name: string;
  summary: string;
  phase: number;
  status: ModuleStatus;
  planned_features: string[];
  implemented_features: string[];
}

export type ProjectStatus = 'active' | 'archived';

export interface Project {
  id: number;
  title: string;
  description: string;
  status: ProjectStatus;
  is_demo: boolean;
  research_question?: string;
  objectives?: string;
  hypotheses?: string;
  scope?: string;
  period_start?: number | null;
  period_end?: number | null;
  /** Biblioteca NEXUS (sola lettura). */
  library?: boolean;
  owner_id?: number;
  my_role?: 'owner' | 'editor' | 'viewer';
  created_at: string;
  updated_at: string;
}

export interface Activity {
  id: number;
  actor: string;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  summary: string;
  created_at: string;
}

export interface Notification {
  id: number;
  level: 'info' | 'warning' | 'error';
  title: string;
  body: string;
  read_at: string | null;
  created_at: string;
}

export interface SearchQuery {
  id: number;
  query: string;
  results_count: number;
  created_at: string;
}

export interface SearchHit {
  type: 'project' | 'module' | 'document' | 'event' | 'entity' | 'series' | 'report';
  id: string;
  title: string;
  snippet: string;
  url: string;
}

export interface SearchResult {
  query: string;
  hits: SearchHit[];
  searched_scopes: string[];
  unavailable_scopes: string[];
}

export type ConnectorStatus = 'unknown' | 'reachable' | 'degraded' | 'unreachable';

export interface Connector {
  id: string;
  name: string;
  category: string;
  homepage: string;
  terms_url: string;
  requires_api_key: boolean;
  implemented: boolean;
  planned_phase: number;
  notes: string;
  last_status: ConnectorStatus;
  last_checked_at: string | null;
  last_http_status: number | null;
  last_latency_ms: number | null;
  last_error: string | null;
}

export interface AIProvider {
  id: string;
  name: string;
  kind: 'local' | 'remote';
  requires_credentials: boolean;
  implemented: boolean;
  notes: string;
}

export interface SystemStatus {
  version: string;
  environment: string;
  database: string;
  database_ok: boolean;
  ai_mode: 'local' | 'remote';
  ai_provider: AIProvider;
  ai_providers: AIProvider[];
  server_time: string;
  auth_mode?: 'local' | 'multi';
}

export const WIDGET_IDS = [
  'modules',
  'sources',
  'searches',
  'projects',
  'indicators',
  'events',
  'reports',
  'ai',
  'notifications',
] as const;
export type WidgetId = (typeof WIDGET_IDS)[number];

export interface DashboardLayout {
  order: WidgetId[];
  hidden: WidgetId[];
}

export interface UnavailableSection {
  available: false;
  reason: string;
  planned_phase: number;
}

export interface Dashboard {
  generated_at: string;
  layout: DashboardLayout;
  modules: Module[];
  sources: {
    total: number;
    implemented: number;
    by_status: Partial<Record<ConnectorStatus, number>>;
    items: Connector[];
  };
  recent_searches: SearchQuery[];
  projects: { active_count: number; archived_count: number; items: Project[] };
  indicators: DataSection | UnavailableSection;
  events: DataSection | UnavailableSection;
  reports: DataSection | UnavailableSection;
  ai: { mode: 'local' | 'remote'; provider: string; runs: unknown[]; note: string };
  notifications: { unread_count: number; items: Notification[] };
  recent_activity: Activity[];
}

// --- Fase 2: Research Core ---------------------------------------------------

export type VerificationStatus = 'unverified' | 'verified_user' | 'verified_registry' | 'registry_mismatch' | 'registry_incomplete' | 'not_found';

export type FieldCheck = { status: 'match' | 'mismatch' | 'missing_local' | 'missing_registry'; local: unknown; registry: unknown; label: string };
export interface VerificationDetails {
  registry: string;
  registry_url: string;
  checked_at: string;
  doi_exists: boolean;
  fields: Record<string, FieldCheck>;
  registry_metadata?: { title?: string; authors?: string[]; year?: number | null; container?: string; url?: string; licenses?: string[] };
}

export interface Source {
  id: number;
  source_type: string;
  title: string;
  authors: string[];
  year: number | null;
  publisher: string;
  container: string;
  pages: string;
  doi: string;
  isbn: string;
  url: string;
  accessed_at: string;
  notes: string;
  license?: string;
  provenance?: string;
  /** Fonte primaria (documento d'epoca, dato originale) o secondaria; '' = non indicato. */
  evidence_class?: '' | 'primary' | 'secondary';
  verification_status: VerificationStatus;
  verification_note: string;
  verified_at: string | null;
  verification_details?: VerificationDetails | null;
  is_demo: boolean;
  /** Biblioteca NEXUS (sola lettura). */
  library?: boolean;
  citation: string;
  created_at: string;
}

export type SourceInput = Omit<Source, 'id' | 'verification_status' | 'verification_note' | 'verified_at' | 'verification_details' | 'is_demo' | 'citation' | 'created_at'>;

export interface DocumentInfo {
  id: number;
  title: string;
  filename: string;
  kind: string;
  category: 'source_material' | 'user_work' | 'dataset';
  origin: string;
  origin_url: string;
  license_note: string;
  license_id?: string | null;
  author: string;
  year: number | null;
  sha256: string;
  size_bytes: number;
  page_count: number | null;
  char_count: number;
  chunk_count: number;
  status: string;
  error: string | null;

  flagged_chunks: number;
  project_id: number | null;
  source_id: number | null;
  is_demo: boolean;
  /** Biblioteca NEXUS (sola lettura). */
  library?: boolean;
  created_at: string;
}

export interface Chunk {
  id: number;
  ordinal: number;
  page: number | null;
  locator: string;
  text: string;
  injection_flag: boolean;
}

export type Support = 'strong' | 'partial' | 'weak' | 'none';

export interface RetrievalHit {
  chunk_id: number;
  document_id: number;
  document_title: string;
  page: number | null;
  locator: string;
  text: string;
  score: number;
  /** Posizione nella classifica (1 = il più pertinente trovato). */
  relevance?: number;
  /** Quota dei concetti della domanda presenti nel passaggio. */
  coverage?: number;
  /** Concetti riuniti nella stessa frase (la migliore è best_sentence). */
  support: Support;
  matched_terms?: string[];
  missing_terms?: string[];
  best_sentence?: string;
  citation?: string;
  injection_flag: boolean;
  source_label: string;
}

export interface RetrievalResult {
  query: string;
  mode: 'hybrid' | 'text' | 'semantic';
  semantic_engine: string;
  hits: RetrievalHit[];
}

export type ClaimType = 'documented_fact' | 'interpretation' | 'hypothesis' | 'estimate' | 'missing' | 'to_verify';

export interface Claim {
  type: ClaimType;
  text: string;
  support: Support;
  coverage: number;
  evidence: number[];
  citations?: string[];
  note: string;
}

export interface AskResult {
  question: string;
  mode: 'local_extractive' | 'ai_grounded';
  provider: string;
  claims: Claim[];
  passages: RetrievalHit[];
  disclaimer: string;
  issues?: string[];
  model?: string;
  answer_status?: 'supported' | 'partial' | 'unsupported';
}

// --- Fase 3: Historical Intelligence / Time Machine / Knowledge Graph -------------

export const CATEGORIES = {
  economic: 'Storia economica',
  monetary: 'Storia monetaria',
  banking: 'Storia bancaria',
  industrial: 'Storia industriale',
  war_geopolitics: 'Guerre e geopolitica',
  revolution: 'Rivoluzioni',
  financial_crisis: 'Crisi finanziarie',
  empires: 'Imperi e potenze economiche',
  capitalism: 'Evoluzione del capitalismo',
} as const;
export type Category = keyof typeof CATEGORIES;

export const RELIABILITY = {
  established: 'Consolidata',
  probable: 'Probabile',
  disputed: 'Controversa',
  unverified: 'Non verificata',
} as const;
export type Reliability = keyof typeof RELIABILITY;

export const KNOWLEDGE_KINDS = {
  contemporary: "Nota all'epoca",
  later_discovery: 'Scoperta successiva',
  archival_release: "Apertura d'archivio",
  historiography: 'Storiografia',
} as const;

export interface KnowledgeItem {
  id: number;
  content: string;
  known_since_year: number;
  kind: keyof typeof KNOWLEDGE_KINDS;
  source_id: number | null;
  /** Data del fatto, della pubblicazione e della disponibilità (AAAA, AAAA-MM o AAAA-MM-GG). */
  refers_to?: string;
  published_on?: string;
  available_on?: string;
  source_citation?: string;
  availability?: 'then' | 'later' | 'not_applicable';
}

export interface EventInput {
  title: string;
  start_year: number;
  start_month: number | null;
  start_day: number | null;
  end_year: number | null;
  end_month: number | null;
  end_day: number | null;
  period: string;
  region: string;
  countries: string[];
  categories: Category[];
  description: string;
  causes: string;
  consequences: string;
  people: string[];
  institutions: string[];
  economic_implications: string;
  reliability: Reliability;
  reliability_note: string;
}

export interface HistoricalEvent extends EventInput {
  id: number;
  date_label: string;
  is_demo: boolean;
  /** Biblioteca NEXUS (sola lettura). */
  library?: boolean;
  sources: { source_id: number; citation: string; verification_status: VerificationStatus; pages: string; note: string; license_ids?: string[] }[];
  knowledge: KnowledgeItem[];
  entity_id: number | null;
  source_warning: string | null;
  created_at: string;
  updated_at: string;
}

export interface TimelineEvent {
  id: number;
  title: string;
  date_label: string;
  start_year: number;
  end_year: number | null;
  status_at_date: 'concluded' | 'ongoing' | 'not_applicable';
  countries: string[];
  categories: Category[];
  reliability: Reliability;
  description: string;
  consequences: string | null;
  consequences_hidden: boolean;
  known_then: KnowledgeItem[];
  known_later: KnowledgeItem[];
  hidden_later_count: number;
  is_demo: boolean;
  /** Biblioteca NEXUS (sola lettura). */
  library?: boolean;
  sources?: { source_id: number; citation: string; year: number | null; pages: string; evidence_class: string; published_after: boolean }[];
  date_precision?: 'day' | 'month' | 'year';
}

export interface Completeness {
  score: number; level: 'high' | 'medium' | 'low'; method: string; gaps: string[];
  components: { key: string; label: string; ok: number; total: number; ratio: number | null }[];
}

export interface Timeline {
  as_of_year: number | null;
  hindsight: boolean;
  events: TimelineEvent[];
  indicators: { series_id: number; name: string; unit: string; source: string; last_date: string; last_value: number; caveat: string; retrospective?: boolean;
    published?: number | null; retrieved_at?: string | null; availability?: 'available' | 'retrospective' | 'unknown' }[];
  hidden_future_events: number;
  notes: string[];
  completeness?: Completeness | null;
}

export const ENTITY_TYPES = {
  person: 'Persona',
  state: 'Stato sovrano',
  company: 'Azienda',
  bank: 'Banca',
  institution: 'Istituzione',
  event: 'Evento',
  document: 'Documento',
  theory: 'Teoria economica',
  indicator: 'Indicatore',
  organization: 'Organizzazione',
  economic_system: 'Sistema economico',
  phenomenon: 'Fenomeno',
  concept: 'Concetto',
  hypothesis: 'Ipotesi',
} as const;
export type EntityType = keyof typeof ENTITY_TYPES;

export const RELATION_TYPES = {
  caused: 'Ha causato',
  influenced: 'Ha influenzato',
  contemporary_of: 'È contemporaneo a',
  related_to: 'È collegato a',
  financed: 'Ha finanziato',
  involved_in: 'È stato coinvolto in',
  replaced: 'Ha sostituito',
  preceded: 'Ha preceduto',
  consequence_of: 'È conseguenza di',
  occurred_during: 'È avvenuto durante',
  opposed_to: 'Si contrappone a',
  participant_in: 'Ha partecipato a',
} as const;
export type RelationType = keyof typeof RELATION_TYPES;

export const PROVENANCE = {
  sourced: 'Documentata',
  user_hypothesis: "Ipotesi dell'utente",
  ai_hypothesis: "Ipotesi AI (da verificare)",
} as const;
export type Provenance = keyof typeof PROVENANCE;

export interface Entity {
  id: number;
  entity_type: EntityType;
  name: string;
  description: string;
  aliases: string[];
  start_year: number | null;
  end_year: number | null;
  event_id: number | null;
  document_id: number | null;
  is_demo: boolean;
  /** Biblioteca NEXUS (sola lettura). */
  library?: boolean;
}

export interface Relation {
  id: number;
  source_entity_id: number;
  target_entity_id: number;
  relation_type: RelationType;
  provenance: Provenance;
  source_id: number | null;
  chunk_id: number | null;
  evidence_note: string;
  confidence: 'low' | 'medium' | 'high';
  start_year: number | null;
  ai_run_id: number | null;
  evidence_label: string;
  created_at: string;
}

export interface GraphNode {
  id: number;
  name: string;
  entity_type: EntityType;
  x: number;
  y: number;
  degree: number;
  betweenness: number;
  is_focus: boolean;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: Relation[];
  stats: { entities: number; relations: number; shown_nodes: number; shown_edges: number; components: number; by_provenance: Record<Provenance, number>;
    bridges?: { source_entity_id: number; source_name: string; target_entity_id: number; target_name: string; chunk_id: number; quote: string }[] };
}

export interface DataItem {
  id: string;
  title: string;
  subtitle: string;
  date: string;
  url: string;
  is_demo: boolean;
  /** Biblioteca NEXUS (sola lettura). */
  library?: boolean;
}

export interface DataSection {
  available: true;
  total: number;
  items: DataItem[];
  note: string;
}

// --- Fase 4: Financial Intelligence ---------------------------------------------------

export const SERIES_CATEGORIES = {
  stocks: 'Azioni', indices: 'Indici', bonds: 'Obbligazioni', commodities: 'Materie prime', precious_metals: 'Oro e metalli preziosi',
  fx: 'Valute', crypto: 'Criptovalute', rates: "Tassi d'interesse", inflation: 'Inflazione', public_debt: 'Debito pubblico',
  gdp: 'PIL', unemployment: 'Disoccupazione', trade_balance: 'Bilance commerciali', other: 'Altro',
} as const;
export type SeriesCategory = keyof typeof SERIES_CATEGORIES;
export type Frequency = 'D' | 'W' | 'M' | 'Q' | 'A';
export const FREQUENCY_LABEL: Record<Frequency, string> = { D: 'Giornaliera', W: 'Settimanale', M: 'Mensile', Q: 'Trimestrale', A: 'Annuale' };

export interface SeriesInfo {
  id: number;
  name: string;
  category: SeriesCategory;
  country: string;
  connector: string;
  source_series_id: string;
  source_label: string;
  source_url: string;
  license_note: string;
  license_id?: string | null;
  unit: string;
  frequency: Frequency;
  start_date: string | null;
  end_date: string | null;
  source_last_updated: string;
  retrieved_at: string | null;
  from_cache: boolean;
  observation_count: number;
  missing_count: number;
  description: string;
  is_demo: boolean;
  /** Biblioteca NEXUS (sola lettura). */
  library?: boolean;
  last_value: number | null;
  last_date: string | null;
  created_at: string;
}

export interface Point { date: string; value: number | null }

export interface SeriesDetail extends SeriesInfo {
  observations: Point[];
  import_warnings: string[];
}

export interface Preset { connector: string; label: string; category: SeriesCategory; params: Record<string, unknown> }

export interface Analysis {
  series_id: number;
  frequency: Frequency;
  metrics_basis: 'levels' | 'rates';
  summary: Record<string, number | string | null>;
  returns?: Record<string, number | string | null>;
  changes?: Record<string, number | string | null>;
  drawdown?: { max_drawdown: number; peak_date: string; trough_date: string; recovery_date: string | null };
  drawdown_series?: Point[];
  returns_series: Point[];
  moving_averages: Record<string, Point[]>;
  anomalies: { date: string; change: number; z: number }[];
  timeseries: { linear_trend?: { slope_per_period: number }; adf?: { statistic: number; p_value: number; interpretation: string; nobs: number }; acf?: number[]; note?: string };
  warnings: string[];
  source: { label: string; url: string; unit: string; frequency: Frequency; last_updated: string; retrieved_at: string | null };
}

export interface Comparison {
  frequency: Frequency;
  common_observations: number;
  basis: 'returns' | 'levels';
  period: { start: string; end: string };
  procedure: string[];
  correlation: Record<string, Record<string, number | null>>;
  aligned: Record<string, Point[]>;
  rebased_100: Record<string, Point[] | null>;
  notes: string[];
  series: { id: number; name: string; unit: string; frequency: Frequency; source: string }[];
}

export interface CredentialInfo { provider: string; configured: boolean; hint: string; config: Record<string, string>; updated_at: string | null }

// --- Fase 5: AI Research ----------------------------------------------------------------

export interface AgentStep {
  ordinal: number;
  agent: 'planner' | 'researcher' | 'historian' | 'economist' | 'quant' | 'skeptic' | 'synthesizer' | 'verifier' | 'gap_checker' | 'reviewer';
  status: 'executed' | 'skipped' | 'failed';
  executor: 'local' | 'ai' | 'none';
  provider: string;
  model: string;
  summary: string;
  output: { claims?: Claim[]; rule_checks?: string[] } & Record<string, unknown>;
  issues: string[];
  error: string | null;
  duration_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
}

export interface Evidence { id: string; kind: 'passage' | 'event' | 'series'; label: string; text: string; source: string; injection_flag: boolean; ref: Record<string, number> }

export interface ProposedRelation { source: string; target: string; relation_type: RelationType; evidence: string[]; rationale: string }

export interface ResearchRun {
  id: number;
  question: string;
  status: 'queued' | 'running' | 'awaiting_approval' | 'approved' | 'rejected' | 'failed';
  mode: 'local' | 'ai';
  provider: string;
  model: string;
  project_id: number | null;
  plan: { sub_questions?: string[]; search_queries?: string[]; method?: string };
  evidence: Evidence[];
  result: { abstract?: string; claims?: Claim[]; proposed_relations?: ProposedRelation[]; limitations?: string[]; method?: string };
  error: string | null;
  attempts?: number;
  heartbeat_at?: string | null;
  started_at?: string | null;
  checkpoint_phases?: string[];
  decision_note: string;
  decided_at: string | null;
  finished_at: string | null;
  created_at: string;
  steps: AgentStep[];
}

export interface RunSummary { id: number; question: string; status: ResearchRun['status']; mode: string; provider: string; created_at: string; error?: string | null }

// --- Fase 6: Economic Laboratory ----------------------------------------------------------

export interface SimulationEnvelope {
  kind: string;
  title: string;
  hypotheses: string[];
  variables: Record<string, string>;
  parameters: Record<string, unknown>;
  method: string;
  data_used: string[];
  results: Record<string, unknown>;
  limitations: string[];
  counterfactual: boolean;
  label: string;
  warnings: string[];
}

export interface SimulationRun { id: number; kind: string; title: string; params: Record<string, unknown>; result: SimulationEnvelope; counterfactual: boolean; created_at: string }
export interface SimulationSummary { id: number; kind: string; title: string; counterfactual: boolean; created_at: string }

// --- Fase 7: Research Studio -------------------------------------------------------------

export type Embed =
  | { type: 'series'; series_id: number; caption: string; start_year?: number | null; end_year?: number | null }
  | { type: 'compare'; series_ids: number[]; caption: string; start_year?: number | null; end_year?: number | null; rebase?: boolean }
  | { type: 'simulation'; simulation_id: number; caption: string }
  | { type: 'table'; caption: string; columns: string[]; rows: string[][]; source_note?: string; document_id?: number | null };
export type CitationStyle = 'numeric' | 'footnotes' | 'author_date';
export type ReportTemplate = 'standard' | 'thesis';
export interface CheckItem { key: string; label: string; ok: boolean; blocking: boolean; detail: string }
export interface DocTable { caption: string; columns: string[]; rows: string[][]; source_note: string; truncated: boolean }

export interface ReportSection { id: number; ordinal: number; key: string; title: string; body: string; embeds: Embed[] }
export interface Report {
  id: number; title: string; subtitle: string; author: string; status: 'draft' | 'approved'; project_id: number | null; source_ids: number[];
  consulted_ids?: number[]; origin: string; contains_ai_text: boolean; citation_style: CitationStyle; template: ReportTemplate; created_at: string; updated_at: string; sections: ReportSection[];
}
export interface ReportSummary { id: number; title: string; status: 'draft' | 'approved'; project_id: number | null; origin: string; updated_at: string }
export interface ReportCheck {
  ready: boolean; checklist: CheckItem[]; empty_sections: string[]; invalid_citations: number[]; unverified_sources: { id: number; citation: string; status: string }[];
  cited_sources: number; bibliography_size: number; embed_problems: string[]; warnings: string[];
}
export type ClaimStatus = 'supported' | 'paragraph' | 'unsupported' | 'invalid_citation' | 'exempt';
export interface TraceRef { source_id: number; locator: string; has_page: boolean; valid: boolean; evidence_class: '' | 'primary' | 'secondary' }
export interface TraceClaim { paragraph: number; text: string; status: ClaimStatus; citations: TraceRef[] }
export interface ReportTrace {
  report_id: number;
  summary: { claims: number; supported: number; paragraph: number; unsupported: number; invalid: number; exempt: number; with_page: number; citations: number;
    primary_cited: number; secondary_cited: number; unclassified_cited: number; unused: number };
  sections: { section_id: number; key: string; title: string; claims: TraceClaim[] }[];
  bibliography: { source_id: number; number: number | null; citation: string; status: 'cited' | 'consulted' | 'unused'; evidence_class: string; verification_status: VerificationStatus; verified: boolean; locators: string[] }[];
  invalid_citations: number[];
  coherence: { section: string; kind: string; detail: string; sentence?: string }[];
}
export interface SectionVersion { id: number; created_at: string; reason: 'edit' | 'quote' | 'restore'; title: string; body: string; embeds: Embed[]; words: number; author: string }
export interface NoteItem { id: number; title: string; body: string; project_id: number | null; source_id: number | null; document_id: number | null; created_at: string; updated_at: string }

export interface BriefingItem { title: string; date?: string | null; source?: string; value?: number | null; unit?: string; flags?: string[]; url?: string; detail?: string; kind?: string; reason?: string; reliability?: string; previous?: { value: number; date: string } }
export interface BriefingSection { key: string; title: string; items: BriefingItem[]; empty_reason: string | null }
export interface Briefing { id: number; trigger: string; created_at: string; content: { date: string; generated_at: string; sections: BriefingSection[]; refresh: { series: string; status: string }[]; notes: string[] } }

// --- Fase 8: Business ------------------------------------------------------------------------

export interface User { id: number; email: string; display_name: string; role: string; plan: string; is_local: boolean }
export interface Plan { id: string; name: string; price_note: string; max_projects: number | null; max_documents: number | null; max_storage_mb: number | null; max_series: number | null; ai_runs_per_day: number | null }
export interface AdminUser { id: number; email: string; display_name: string; role: string; plan: string; is_active: boolean; is_local: boolean; created_at: string; last_login_at: string | null; usage: Record<string, number> }
export interface Member { user_id: number; email: string; display_name: string; role: 'owner' | 'editor' | 'viewer' }

// --- Roadmap: avvisi, collaborazione, lezioni ---------------------------------

export type AlertKind = 'new_data' | 'above' | 'below';

export interface SeriesAlert {
  id: number;
  series_id: number;
  kind: AlertKind;
  threshold: number | null;
  last_seen_date: string | null;
  last_triggered_at: string | null;
  active: boolean;
}

export interface ProjectComment {
  id: number;
  project_id: number;
  body: string;
  created_at: string;
  author: { user_id: number; display_name: string } | null;
}

export interface ProjectHistoryItem {
  id: number;
  action: string;
  summary: string;
  actor: string;
  created_at: string;
  user: string | null;
}

export interface LessonSummary {
  id: string;
  title: string;
  level: string;
  duration: string;
  summary: string;
}

export interface LessonTable {
  title: string; unit: string; columns: string[]; rows: string[][];
  source: string; source_url: string; license_id: string | null; notes: string;
}
export interface LessonGap { what: string; where: string; url: string }

export interface Lesson extends LessonSummary {
  goals: string[];
  key_dates: { date: string; event: string; source?: string }[];
  tables?: LessonTable[];
  gaps?: LessonGap[];
  series: { label: string; category: string; params: Record<string, unknown> }[];
  readings: { title: string; authors: string[]; year: number; publisher: string }[];
  steps: { title: string; detail: string; module: string }[];
}

// --- Discovery Intelligence ------------------------------------------------------

export type DiscoveryLevel = 'low' | 'medium' | 'high';
export interface DiscoveryElement { type: 'event' | 'series' | 'entity'; id: number; label: string }
export interface DiscoveryEvidence { kind: string; label: string; detail: string; ref?: Record<string, number> }

export interface DiscoveryConnection {
  id: number; session_id: number | null; kind: string; kind_label: string; title: string; elements: DiscoveryElement[]; period: string;
  evidence: DiscoveryEvidence[]; sources: number[]; reliability: DiscoveryLevel; reliability_reasons: string[]; explanation: string;
  caveats: string[]; score: number; status: 'new' | 'accepted' | 'dismissed'; graph_relation_id: number | null; created_at: string; library?: boolean;
}

export type HypothesisStatus = 'to_verify' | 'verifying' | 'confirmed' | 'rejected' | 'inconclusive';
export interface VerificationCheck { check: string; outcome: string; detail: string; passages?: { label: string; text: string; document_id: number }[] }
export interface DiscoveryHypothesis {
  id: number; session_id: number | null; connection_id: number | null; title: string; description: string; phenomena: string[];
  motivation: string; supporting: string[]; contrary: string[]; missing: string[]; method: string[]; confidence: DiscoveryLevel;
  library?: boolean;
  status: HypothesisStatus; archived: boolean; verification: { at: string; checks: VerificationCheck[]; suggested: string; edited?: string[] }[];
  decision_note: string; decided_at: string | null; origin: string; graph_entity_id: number | null; created_at: string;
  /** Che cosa dimostra davvero: correlazione, associazione temporale, associazione, ipotesi, causalità documentata. */
  evidence_level?: { level: 'correlation' | 'temporal_association' | 'association' | 'hypothesis' | 'causal'; label: string; explanation: string; basis: string; basis_label: string };
  /** Almeno due controlli a favore, di cui uno documentario: solo allora si può confermare. */
  can_confirm?: boolean;
}
export type HypothesisEdit = Partial<Pick<DiscoveryHypothesis, 'title' | 'description' | 'supporting' | 'contrary' | 'missing' | 'method'>>;

export interface DiscoveryAnomaly {
  id: number; kind: string; title: string; what_changed: string; reference: string; period: string; data: Record<string, unknown>;
  alternatives: string[]; refs: { series_id?: number; series_ids?: number[]; event_ids?: number[] }; relevance: number;
  verifiability: DiscoveryLevel; status: 'open' | 'explained' | 'dismissed'; note: string; created_at: string; library?: boolean;
}

export interface DiscoveryStep {
  ordinal: number; step: string; label: string; status: string; executor: string; summary: string; counts: Record<string, number>;
  error: string | null; duration_ms: number; model: string;
}
export interface DiscoveryLead { kind: string; text: string; ref: Record<string, number> }
export interface DiscoverySession {
  id: number; mode: 'guided' | 'autonomous'; query: string; status: 'queued' | 'running' | 'paused' | 'stopped' | 'completed' | 'failed';
  cursor: number; steps_total: number; plan: string[]; scope: Record<string, unknown>; steps: DiscoveryStep[]; library?: boolean;
  result: { synthesis?: { text: string; executor: string; note?: string; references: string[] }; leads?: DiscoveryLead[]; counts?: Record<string, number> };
  limits: Record<string, number | string>; llm_calls: number; elapsed_ms: number; error: string | null; created_at: string;
}

export interface CausalLink { from: string; to: string; relation_type: string; class: string; label: string; evidence: string; alternatives: string[] }
export interface CausalChainResult { start: string; end: string; paths: { nodes: string[]; links: CausalLink[]; strength: string; strength_label: string }[]; common_causes: string[]; notes: string[] }
export interface TransmissionStep {
  from: string; to: string; class: string; label: string; evidence: string | null; uncertainty: string; variables: string[]; alternatives: string[];
  statistic: { r: number; p: number; p_adj: number; lag: number; n: number; freq: string } | null;
}
export interface ForesightVariable {
  series_id: number; name: string; unit: string; favorable: 'up' | 'down'; initial: { date: string; value: number };
  optimistic: number; central: number; adverse: number; fan: { step: number; p10: number; p50: number; p90: number }[]; source: string;
}
export interface ForesightResult {
  horizon_years: number; variables: ForesightVariable[]; excluded: string[];
  scenarios: Record<'optimistic' | 'central' | 'adverse', { title: string; definition: string; values: string[] }>;
  initial_conditions: string[]; triggers: string[]; consequences: { from: string; to: string; relation: string; documented: boolean }[];
  indicators_to_monitor: { series_id: number; name: string; adverse_threshold: number; optimistic_threshold: number }[];
  uncertainties: string[]; method: string; probability_note: string;
  /** Legami storici tra le variabili (correlazione delle variazioni nello stesso periodo): il modello non li usa. */
  dependencies?: { a: string; b: string; r: number | null; p?: number; n?: number; freq?: string; significant?: boolean; conflict?: boolean; note: string }[];
  data_notes?: string[];
  reproducibility?: { seed: number; n_paths: number; block: number; generator: string; numpy: string; data: Record<string, string> };
}
export interface DiscoveryAnalysis<T = unknown> { id: number; kind: 'causal_chain' | 'transmission' | 'foresight'; title: string; params: Record<string, unknown>; result: T; created_at: string }

export interface DiscoveryOverview {
  connections: number; connections_new: number; hypotheses: number; hypotheses_by_status: Record<HypothesisStatus, number>; anomalies_open: number;
  running: { id: number; mode: string; query: string; status: string; cursor: number; steps_total: number }[];
  latest_connections: DiscoveryConnection[]; latest_hypotheses: DiscoveryHypothesis[]; latest_anomalies: DiscoveryAnomaly[];
  /** Risultati della Discovery sulla Biblioteca NEXUS (sola lettura); null se la Biblioteca non esiste. */
  library?: { connections: number; hypotheses: number; anomalies: number; last_run: string | null; session_id: number | null } | null;
  archive: { events: number; series: number; entities: number };
}

/** Contenuto della Biblioteca NEXUS (dati aperti condivisi in sola lettura). */
export type LibrarySummary =
  | { available: false }
  | { available: true; events: number; series: number; entities: number; relations: number; sources: number; documents: number };

/** NEXUS Copyright & Data Policy: una scheda del registro delle licenze. */
export type Permission = 'yes' | 'conditional' | 'no';
export interface LicenseEntry {
  id: string; name: string; publisher: string; homepage: string; applies_to: string; license: string; license_url: string;
  attribution: string; commercial: Permission; commercial_note: string; redistribution: Permission; redistribution_note: string;
  territorial: string; modifications: string; terms_url: string; verified_on: string; status: 'verified' | 'per_item'; notes: string;
  library_counts: Partial<Record<'series' | 'documents' | 'events' | 'entities' | 'relations', number>>;
}
export interface LicenseRegistry { version: string; updated: string; library_licenses: string[]; licenses: LicenseEntry[] }

export type ProjectInput = Partial<Pick<Project, 'title' | 'description' | 'status' | 'research_question' | 'objectives' | 'hypotheses' | 'scope' | 'period_start' | 'period_end'>>;

export interface ReviewIssue { kind: 'uncited' | 'overclaim' | 'inconsistency' | 'clarity'; quote: string; comment: string }
export interface SectionReview { mode: 'ai' | 'local'; provider: string; model?: string; issues: ReviewIssue[]; note: string }
interface Anchored { quote: string; chunk_id: number; locator: string }
export interface DocumentProposals {
  provider: string; model: string; document_id: number; note: string;
  events: (Anchored & { title: string; start_year: number; start_month?: number | null; start_day?: number | null; end_year: number | null; countries: string[]; description: string })[];
  entities: (Anchored & { name: string; entity_type: EntityType; existing_id?: number })[];
  applied?: { added: { events: number; entities: number; relations: number }; skipped: string[] };
  relations: (Anchored & { source: string; target: string; relation_type: string; auto?: boolean })[];
}

// --- File: cestino e integrità -----------------------------------------------------------------------
export interface TrashItem { id: number; document_id: number; title: string; filename: string; kind: string; size_bytes: number; deleted_at: string; purge_after: string; recoverable: boolean }
export interface StorageCheck {
  id: number; status: 'ok' | 'problems' | 'failed'; trigger: string; started_at: string; finished_at: string | null;
  result: { documents?: number; files?: number; trash_items?: number; hash_checked?: number; problems?: number; error?: string;
    missing_files?: { document_id: number; key: string }[]; size_mismatch?: { document_id: number; key: string }[]; hash_mismatch?: { document_id: number; key: string }[];
    orphan_files?: { key: string; size: number }[]; trash_missing?: { trash_id: number; key: string }[]; expired_trash?: number[] };
}

/** Valutazione di una fonte, dimensione per dimensione (Confidence System). */
export interface SourceAssessment {
  source_id: number;
  authority: 'high' | 'medium' | 'low';
  originality: 'primary' | 'secondary' | 'derived' | 'tertiary' | 'unknown';
  identity: 'confirmed' | 'declared' | 'incomplete' | 'doubtful' | 'unchecked';
  timing: string | null;
  verified: boolean;
  qualified: boolean;
  doubtful: boolean;
  aggregator: string | null;
  year: number | null;
  reasons: string[];
  content_note: string;
}

export interface DocumentTable { index: number; chunk_id: number; page: number | null; locator: string; columns: number; rows: [string, number[]][]; first: string; last: string }
