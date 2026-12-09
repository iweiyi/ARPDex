import type { ReadStatus, SummaryStatus } from '../types/api';

export class ApiError extends Error {
  status: number;
  errorCode: string | null;
  errorParams: Record<string, unknown>;

  constructor(
    message: string,
    status: number,
    errorCode: string | null = null,
    errorParams: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.errorCode = errorCode;
    this.errorParams = errorParams;
  }
}

interface ParsedApiError {
  detail: string;
  errorCode: string | null;
  errorParams: Record<string, unknown>;
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

async function parseErrorResponse(response: Response): Promise<ParsedApiError> {
  let detail = `Request failed (HTTP ${response.status})`;
  let errorCode: string | null = null;
  let errorParams: Record<string, unknown> = {};
  try {
    const data = (await response.json()) as {
      detail?: unknown;
      error_code?: unknown;
      error_params?: unknown;
    };
    if (typeof data.detail === 'string' && data.detail.trim()) {
      detail = data.detail;
    } else if (Array.isArray(data.detail)) {
      const joined = data.detail
        .map((item) => (typeof item === 'object' && item && 'msg' in item ? String(item.msg) : JSON.stringify(item)))
        .join('; ');
      if (joined) detail = joined;
    }
    if (typeof data.error_code === 'string' && data.error_code.trim()) {
      errorCode = data.error_code.trim();
    }
    if (isPlainRecord(data.error_params)) {
      errorParams = data.error_params;
    }
  } catch {
    // ignore JSON decode failures
  }
  return { detail, errorCode, errorParams };
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    const parsed = await parseErrorResponse(response);
    throw new ApiError(parsed.detail, response.status, parsed.errorCode, parsed.errorParams);
  }
  return (await response.json()) as T;
}

export function apiGet<T>(
  path: string,
  params?: Record<string, string | number | boolean | null | undefined>,
  signal?: AbortSignal,
): Promise<T> {
  let url = path;
  if (params) {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== null && value !== '') {
        search.set(key, String(value));
      }
    }
    const qs = search.toString();
    if (qs) url += `?${qs}`;
  }
  return request<T>(url, { method: 'GET', signal });
}

export function apiPost<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
}

export function apiPatch<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return request<T>(path, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  });
}

export function formatNumber(value: number | null | undefined, locale = 'en'): string {
  if (value === null || value === undefined) return '-';
  return new Intl.NumberFormat(locale).format(value);
}

export function formatCost(
  value: number | null | undefined,
  locale = 'en',
  unknownLabel = 'Unknown',
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return unknownLabel;
  return new Intl.NumberFormat(locale, {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 4,
    maximumFractionDigits: 4,
  }).format(value);
}

export function formatDate(value: string | null | undefined, locale = 'en', unknownLabel = '-'): string {
  if (!value) return unknownLabel;
  const isoDate = value.slice(0, 10);
  const parts = isoDate.split('-').map(Number);
  if (parts.length === 3 && parts.every((n) => Number.isFinite(n))) {
    const [year, month, day] = parts;
    const utcDate = new Date(Date.UTC(year, month - 1, day));
    if (!Number.isNaN(utcDate.getTime())) {
      return new Intl.DateTimeFormat(locale, {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        timeZone: 'UTC',
      }).format(utcDate);
    }
  }
  return isoDate;
}

function parseTimestamp(value: string): Date | null {
  const normalized = value.includes('T') || value.endsWith('Z') ? value : `${value.replace(' ', 'T')}Z`;
  const parsed = new Date(normalized);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function formatDateTime(value: string | null | undefined, locale = 'en'): string {
  if (!value) return '-';
  const parsed = parseTimestamp(value);
  if (!parsed) return value;
  return new Intl.DateTimeFormat(locale, {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(parsed);
}

export function formatFullDateTime(value: string | null | undefined, locale = 'en'): string {
  if (!value) return '-';
  const parsed = parseTimestamp(value);
  if (!parsed) return value;
  return new Intl.DateTimeFormat(locale, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(parsed);
}

export function formatBytes(bytes: number | null | undefined, notCreatedLabel = 'Not created'): string {
  if (bytes === null || bytes === undefined) return notCreatedLabel;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export const SUMMARY_STATUS_BADGE: Record<SummaryStatus, string> = {
  pending:
    'bg-slate-100 text-slate-700 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700',
  screened: 'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800',
  summarized:
    'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800',
  failed: 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800',
};

export const READ_STATUS_BADGE: Record<ReadStatus, string> = {
  unread:
    'bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700',
  reading:
    'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800',
  read: 'bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-800',
  archived:
    'bg-zinc-100 text-zinc-600 border-zinc-200 dark:bg-zinc-800 dark:text-zinc-400 dark:border-zinc-700',
};

export const CATEGORY_COLORS: Record<string, string> = {
  llm_agents: '#4f46e5',
  nlp_reasoning_alignment: '#0891b2',
  ai_engineering_systems: '#059669',
  ai_general_top_venues: '#d97706',
  machine_learning: '#4f46e5',
  language_and_reasoning: '#0891b2',
  computer_vision: '#059669',
  uncategorized: '#64748b',
};

const BUILTIN_TOPIC_DEFAULT_NAMES: Record<string, Set<string>> = {
  llm_agents: new Set(['llm & ai agents', 'llm 与 ai agents', 'llm 與 ai agents', 'llm と ai エージェント']),
  nlp_reasoning_alignment: new Set([
    'nlp, reasoning & alignment',
    'nlp、推理能力与对齐微调',
    'nlp、推理能力與對齊微調',
    'nlp・推論・アライメント',
  ]),
  ai_engineering_systems: new Set([
    'ai engineering & systems',
    'ai 工程与系统',
    'ai 工程與系統',
    'ai エンジニアリング・システム',
  ]),
  ai_general_top_venues: new Set([
    'top ai venues & trending arxiv',
    'ai 主流顶会与 arxiv 热门',
    'ai 主流頂會與 arxiv 熱門',
    'トップ会議・arxiv トレンド',
  ]),
  machine_learning: new Set(['machine learning', '机器学习', '機器學習', '機械学習']),
  language_and_reasoning: new Set(['language and reasoning', '语言与推理', '語言與推理', '言語・推論']),
  computer_vision: new Set(['computer vision', '计算机视觉', '電腦視覺', 'コンピュータビジョン']),
};

export const DEFAULT_VENUE_SOURCES = ['openreview', 'acl_anthology', 'pmlr', 'cvf'] as const;

export const PAPER_SOURCE_META: Record<string, { label: string; badgeClass: string }> = {
  openreview: {
    label: 'OpenReview',
    badgeClass:
      'bg-violet-50 text-violet-700 border-violet-200 dark:bg-violet-950/60 dark:text-violet-300 dark:border-violet-800',
  },
  acl_anthology: {
    label: 'ACL Anthology',
    badgeClass:
      'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800',
  },
  pmlr: {
    label: 'PMLR',
    badgeClass:
      'bg-teal-50 text-teal-700 border-teal-200 dark:bg-teal-950/60 dark:text-teal-300 dark:border-teal-800',
  },
  cvf: {
    label: 'CVF OpenAccess',
    badgeClass:
      'bg-orange-50 text-orange-700 border-orange-200 dark:bg-orange-950/60 dark:text-orange-300 dark:border-orange-800',
  },
  arxiv: {
    label: 'arXiv',
    badgeClass:
      'bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-800',
  },
  huggingface: {
    label: 'Hugging Face',
    badgeClass:
      'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800',
  },
  openalex: {
    label: 'OpenAlex',
    badgeClass:
      'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800',
  },
  semantic_scholar: {
    label: 'Semantic Scholar',
    badgeClass:
      'bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-950/60 dark:text-blue-300 dark:border-blue-800',
  },
};

export function getSourceMeta(
  source: string | null | undefined,
  unknownLabel = 'Unknown',
): { label: string; badgeClass: string } {
  const cleaned = source?.trim() ?? '';
  if (!cleaned) {
    return {
      label: unknownLabel,
      badgeClass:
        'bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700',
    };
  }
  const matched = PAPER_SOURCE_META[cleaned.toLowerCase()];
  if (matched) return matched;
  return {
    label: cleaned,
    badgeClass:
      'bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700',
  };
}

export function sourceDisplayName(source: string | null | undefined, unknownLabel = 'Unknown'): string {
  return getSourceMeta(source, unknownLabel).label;
}

export function formatSourceList(
  raw: string | null | undefined,
  separator = ', ',
  unknownLabel = 'Unknown',
): string {
  const cleaned = raw?.trim() ?? '';
  if (!cleaned) return '-';
  return cleaned
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => sourceDisplayName(item, unknownLabel))
    .join(separator);
}

export function topicDisplayName(
  category: string | null | undefined,
  topics?: Record<string, { name: string }> | Record<string, string>,
  uncategorizedLabel = 'Uncategorized',
  builtinNames?: Record<string, string>,
): string {
  if (!category) return uncategorizedLabel;
  const entry = topics?.[category];
  const configuredName = (
    typeof entry === 'string' ? entry : entry && typeof entry === 'object' && 'name' in entry ? entry.name : ''
  ).trim();
  const localizedBuiltin = builtinNames && category in builtinNames ? builtinNames[category] : null;
  if (configuredName) {
    const defaults = BUILTIN_TOPIC_DEFAULT_NAMES[category];
    if (defaults && defaults.has(configuredName.toLowerCase()) && localizedBuiltin) {
      return localizedBuiltin;
    }
    return configuredName;
  }
  return localizedBuiltin ?? category;
}
