export type NavTab = 'overview' | 'papers' | 'tasks' | 'trends' | 'settings';

export type ReadStatus = 'unread' | 'reading' | 'read' | 'archived';
export type SummaryStatus = 'pending' | 'screened' | 'summarized' | 'failed';
export type IngestionStatus = 'running' | 'completed' | 'failed' | 'partial';
export type Edition = 'private' | 'opensource' | 'showcase';
export type LanguageCode = 'en' | 'zh-CN' | 'zh-TW' | 'ja';
export type ProviderName = string;
export type TaskKey = 'screen' | 'deep_summary' | 'trend_report';
export type BackgroundTaskType =
  | 'backfill'
  | 'daily'
  | 'summarize'
  | 'index_embeddings'
  | 'sync_cloud'
  | 'venue_sync';
export type BackgroundTaskStatus = 'queued' | 'running' | 'completed' | 'failed' | 'partial';
export type ApiLogOrigin = 'local' | 'cloud';
export type ApiLogStatus = 'ok' | 'error';
export type ApiLogKind = 'llm' | 'academic' | 'storage';
export type ApiLogKindFilter = 'all' | ApiLogKind;
export type ApiLogGranularity = 'day' | 'month' | 'year';

export interface TopicConfig {
  name: string;
  keywords: string[];
  arxiv_categories: string[];
  venues: string[];
  search_terms: string[];
}

export interface ModelRoute {
  provider: ProviderName;
  model: string;
}

export interface ModelRoutes {
  screen: ModelRoute;
  deep_summary: ModelRoute;
  trend_report: ModelRoute;
}

export interface CapabilityFeatures {
  tasks: boolean;
  settings: boolean;
  edit_paper: boolean;
  resummarize: boolean;
  generate_report: boolean;
  api_logs: boolean;
  obsidian_export: boolean;
  [key: string]: boolean;
}

export interface CapabilitiesResponse {
  edition: Edition;
  read_only: boolean;
  features: CapabilityFeatures;
  available_providers: string[];
  supported_venue_sources: string[];
  brand_name?: string;
  default_language: LanguageCode;
  supported_languages: LanguageCode[];
}

export interface ResummarizeRequest {
  language?: LanguageCode | null;
}

export interface ScreeningSettings {
  min_score: number;
  deep_summary_min_score: number;
  daily_max_summaries: number | null;
}

export type UnpricedBudgetPolicy = 'allow_untracked' | 'block_when_budget_enabled';

export interface BudgetSettings {
  daily_usd_limit: number | null;
  max_calls_per_run: number | null;
  unpriced_policy: UnpricedBudgetPolicy;
}

export interface IntegrationsSettings {
  obsidian_enabled: boolean;
  drive_enabled: boolean;
}

export interface DedupSettings {
  title_similarity_threshold: number;
  fuzzy_title_min_length: number;
}

export interface BackfillSettings {
  target: number;
  years: number;
  year_weights: number[];
  candidate_multiplier: number;
}

export interface IngestionRun {
  id: number;
  task: string;
  source: string;
  status: IngestionStatus;
  started_at: string;
  finished_at: string | null;
  window_start: string | null;
  window_end: string | null;
  fetched_count: number;
  inserted_count: number;
  duplicate_count: number;
  pdf_download_count: number;
  error: string | null;
}

export interface UsageSummary {
  calls: number;
  ok_calls: number;
  error_calls: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
}

export interface UsageBreakdown extends UsageSummary {
  provider: string;
  task: string;
}

export interface BudgetStatus {
  daily_usd_limit: number | null;
  spent_today_usd: number;
  remaining_usd: number | null;
  exceeded: boolean;
}

export interface ApiLogTimelineItem {
  period: string;
  total_calls: number;
  llm_calls: number;
  academic_calls: number;
  storage_calls: number;
  ok_calls: number;
  error_calls: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  apis: string[];
}

export type ApiLogPeriod = ApiLogTimelineItem;

export interface ApiLogRecord {
  id: number;
  kind: ApiLogKind;
  created_at: string;
  origin: ApiLogOrigin;
  provider: string;
  model_or_operation: string;
  task: string | null;
  status: ApiLogStatus;
  status_code: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  estimated_cost_usd: number | null;
  duration_ms: number | null;
  error_type: string | null;
}

export type ErrorParams = Record<string, unknown>;

export interface CodedErrorResponse {
  detail: string;
  error_code: string;
  error_params: ErrorParams;
}

export interface ApiLogsResponse {
  budget: BudgetStatus;
  timeline: ApiLogTimelineItem[];
  items: ApiLogRecord[];
  total: number;
  page: number;
  page_size: number;
  total_pages?: number;
}

export interface DashboardOverview {
  total_papers: number;
  status_counts: Record<SummaryStatus, number>;
  read_status_counts: Record<ReadStatus, number>;
  new_papers_7d: number;
  new_papers_30d: number;
  funnel: {
    total: number;
    scored: number;
    passed_screening: number;
    deep_summary_eligible: number;
    summarized: number;
    pdf_archived: number;
    obsidian_exported: number;
  };
  llm_usage: {
    total: UsageSummary;
    last_30d: UsageSummary;
    by_provider_task_total: UsageBreakdown[];
    by_provider_task_30d: UsageBreakdown[];
  };
  recent_runs: IngestionRun[];
  embedding_count: number;
  budget: BudgetStatus | null;
}

export interface Paper {
  id: number;
  title: string;
  abstract: string;
  authors: string[];
  published_date: string | null;
  venue: string | null;
  arxiv_id: string | null;
  doi: string | null;
  semantic_scholar_id: string | null;
  openalex_id: string | null;
  score: number | null;
  category: string | null;
  tags: string[];
  code_url: string | null;
  pdf_path: string | null;
  obsidian_note_path: string | null;
  read_status: ReadStatus;
  source: string;
  source_url: string | null;
  citation_count: number;
  influential_citation_count: number;
  pdf_url: string | null;
  summary_status: SummaryStatus;
  hf_upvotes: number;
  summary_error: string | null;
  created_at: string;
}

export interface PaperListItem extends Paper {
  one_sentence: string;
  pdf_exists: boolean;
  obsidian_exists: boolean;
}

export interface PaperListResponse {
  items: PaperListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  query: string | null;
  available_years: number[];
  available_sources: string[];
}

export interface PaperNote {
  source_version: string;
  one_sentence: string;
  research_question: string;
  core_method: string;
  key_experiments: string;
  limitations_and_insights: string;
  related_topics: string[];
}

export interface PaperDetailResponse {
  paper: Paper;
  note: PaperNote | null;
  note_updated_at: string | null;
  pdf_exists: boolean;
  obsidian_exists: boolean;
  obsidian_synced?: boolean;
  archived_pdf?: boolean;
  warning?: string | null;
}

export interface PaperUpdatePayload {
  read_status?: ReadStatus;
  category?: string;
  tags?: string[];
  score?: number;
  sync_obsidian?: boolean;
}

export interface VenueSyncTaskRequest {
  sources: string[];
  year: number;
  limit_per_source: number;
  dry_run: boolean;
}

export interface TaskRecord {
  task_id: string;
  task_type: BackgroundTaskType;
  status: BackgroundTaskStatus;
  dry_run: boolean;
  params: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  logs: string[];
  result: Record<string, unknown> | null;
  error: string | null;
  error_code?: string | null;
  error_params?: ErrorParams | null;
}

export interface TasksListResponse {
  tasks: TaskRecord[];
  ingestion_runs: IngestionRun[];
}

export interface TrendSeriesPoint {
  bucket: string;
  total: number;
  counts: Record<string, number>;
}

export interface TrendKeywordItem {
  keyword: string;
  count: number;
  recent_count: number;
  prev_count: number;
  delta: number;
  trend: number[];
}

export interface TrendCompactPaper {
  id: number;
  title: string;
  published_date: string | null;
  category: string | null;
  venue: string | null;
  score: number | null;
  citation_count: number;
  hf_upvotes: number;
  arxiv_id: string | null;
  summary_status: SummaryStatus;
  source: string;
  tags: string[];
}

export interface TrendMetricsResponse {
  window: {
    granularity: 'week' | 'month';
    days: number;
    start_date: string;
    end_date: string;
    total_papers: number;
  };
  topic_labels: Record<string, string>;
  topic_totals: Record<string, number>;
  series: TrendSeriesPoint[];
  top_keywords: TrendKeywordItem[];
  source_distribution: { source: string; count: number }[];
  venue_distribution: { venue: string; count: number }[];
  top_papers: {
    by_score: TrendCompactPaper[];
    by_upvotes: TrendCompactPaper[];
    by_citations: TrendCompactPaper[];
  };
}

export interface TrendReportResponse {
  title: string;
  granularity: 'week' | 'month';
  period_start: string;
  period_end: string;
  paper_count: number;
  markdown: string;
  report_path: string | null;
  exported: boolean;
  model: string;
  metrics: TrendMetricsResponse;
}

export interface PathStatus {
  path: string;
  exists: boolean;
  writable: boolean;
  size_bytes?: number | null;
}

export interface ProviderCredentialStatus {
  name: string;
  protocol: string;
  api_key_env: string | null;
  configured: boolean;
}

export interface MaskedConfigResponse {
  paths: {
    obsidian_dir: PathStatus;
    gdrive_dir: PathStatus;
    sqlite_path: PathStatus;
    topics_file: PathStatus | null;
  };
  credentials_status: {
    deepseek_api_key: boolean;
    gemini_api_key: boolean;
    openalex_email: boolean;
    openalex_api_key: boolean;
    s2_api_key: boolean;
  };
  provider_credentials_status?: ProviderCredentialStatus[];
  screening: ScreeningSettings;
  budget: BudgetSettings;
  integrations: IntegrationsSettings;
  edition: Edition;
  default_language: LanguageCode | null;
  available_providers: string[];
  dedup: DedupSettings;
  backfill: BackfillSettings;
  model_routes: ModelRoutes;
  topics: Record<string, TopicConfig>;
  embedding_model: string;
  embedding_device?: string;
}
