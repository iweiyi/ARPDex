import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Cloud,
  Coins,
  HardDrive,
  Loader2,
  RotateCcw,
  ScrollText,
  X,
  XCircle,
} from 'lucide-react';
import { apiGet } from '../api/client';
import { useI18n } from '../i18n';
import type {
  ApiLogGranularity,
  ApiLogKind,
  ApiLogKindFilter,
  ApiLogRecord,
  ApiLogsResponse,
  ApiLogStatus,
  BudgetStatus,
} from '../types/api';
import { EmptyState } from './Layout';
import { PaginationBar } from './PaginationBar';

interface ApiLogsPanelProps {
  refreshNonce?: number;
  onBudgetChange?: (budget: BudgetStatus) => void;
  onLoadingChange?: (loading: boolean) => void;
}

const KNOWN_LLM_PROVIDERS = ['deepseek', 'gemini', 'openai', 'anthropic', 'ollama'] as const;
const KNOWN_ACADEMIC_PROVIDERS = [
  'arXiv',
  'arXiv OAI-PMH',
  'arXiv RSS',
  'Hugging Face',
  'OpenAlex',
  'Semantic Scholar',
  'OpenReview',
  'ACL Anthology',
  'PMLR',
  'CVF OpenAccess',
] as const;

const KNOWN_STORAGE_PROVIDERS = ['Google Drive', 'PDF Fetch'] as const;

const KNOWN_LLM_SET = new Set(KNOWN_LLM_PROVIDERS.map((item) => item.toLowerCase()));
const KNOWN_ACADEMIC_SET = new Set(KNOWN_ACADEMIC_PROVIDERS.map((item) => item.toLowerCase()));
const KNOWN_STORAGE_SET = new Set(KNOWN_STORAGE_PROVIDERS.map((item) => item.toLowerCase()));

function inferKnownKind(name: string): ApiLogKind | null {
  const lower = name.toLowerCase();
  if (KNOWN_LLM_SET.has(lower)) return 'llm';
  if (KNOWN_ACADEMIC_SET.has(lower)) return 'academic';
  if (KNOWN_STORAGE_SET.has(lower)) return 'storage';
  return null;
}

function mergeProvidersCaseInsensitive(candidates: string[]): string[] {
  const seen = new Map<string, string>();
  for (const raw of candidates) {
    const cleaned = raw.trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (!seen.has(key)) {
      seen.set(key, cleaned);
    }
  }
  return Array.from(seen.values()).sort((a, b) => a.localeCompare(b, 'en', { sensitivity: 'base' }));
}

export function ApiLogsPanel({
  refreshNonce = 0,
  onBudgetChange,
  onLoadingChange,
}: ApiLogsPanelProps) {
  const { m, t, formatNumber, formatCost, formatFullDateTime, formatDuration, translateError } = useI18n();

  const [granularity, setGranularity] = useState<ApiLogGranularity>('day');
  const [selectedPeriod, setSelectedPeriod] = useState<string | null>(null);
  const [kind, setKind] = useState<ApiLogKindFilter>('all');
  const [provider, setProvider] = useState('');
  const [status, setStatus] = useState<ApiLogStatus | ''>('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);

  const [data, setData] = useState<ApiLogsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [localReloadNonce, setLocalReloadNonce] = useState(0);
  const [discoveredProviders, setDiscoveredProviders] = useState<string[]>([]);
  const discoveredKindsRef = useRef<Map<string, ApiLogKind>>(new Map());
  const detailsTopRef = useRef<HTMLElement | null>(null);

  const onBudgetChangeRef = useRef(onBudgetChange);
  onBudgetChangeRef.current = onBudgetChange;

  const onLoadingChangeRef = useRef(onLoadingChange);
  onLoadingChangeRef.current = onLoadingChange;

  const loadErrorRef = useRef(m.apiLogs.loadError);
  loadErrorRef.current = m.apiLogs.loadError;

  const translateErrorRef = useRef(translateError);
  translateErrorRef.current = translateError;

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    onLoadingChangeRef.current?.(true);
    setError(null);

    apiGet<ApiLogsResponse>(
      '/api/dashboard/api-logs',
      {
        granularity,
        period: selectedPeriod ?? undefined,
        kind,
        provider: provider || undefined,
        status: status || undefined,
        page,
        page_size: pageSize,
      },
      controller.signal,
    )
      .then((res) => {
        const resolvedTotalPages = res.total_pages ?? Math.ceil(res.total / res.page_size);
        onBudgetChangeRef.current?.(res.budget);

        for (const item of res.items) {
          discoveredKindsRef.current.set(item.provider.toLowerCase(), item.kind);
        }
        if (kind !== 'all') {
          for (const row of res.timeline) {
            for (const apiName of row.apis) {
              discoveredKindsRef.current.set(apiName.toLowerCase(), kind);
            }
          }
        }

        const newlySeen = [
          ...res.timeline.flatMap((row) => row.apis),
          ...res.items.map((item) => item.provider),
        ];
        if (newlySeen.length > 0) {
          setDiscoveredProviders((prev) => mergeProvidersCaseInsensitive([...prev, ...newlySeen]));
        }

        if (resolvedTotalPages > 0 && page > resolvedTotalPages) {
          setPage(resolvedTotalPages);
          return;
        }
        setData(res);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(translateErrorRef.current(err, loadErrorRef.current));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
          onLoadingChangeRef.current?.(false);
        }
      });

    return () => controller.abort();
  }, [granularity, selectedPeriod, kind, provider, status, page, pageSize, refreshNonce, localReloadNonce]);

  const classifyApiKind = (name: string): ApiLogKind | null =>
    discoveredKindsRef.current.get(name.toLowerCase()) ?? inferKnownKind(name);

  const providerOptions = useMemo(() => {
    const matchingDiscovered = discoveredProviders.filter((item) => {
      if (kind === 'all') return true;
      const inferredKind = discoveredKindsRef.current.get(item.toLowerCase()) ?? inferKnownKind(item);
      return inferredKind === kind;
    });

    const base =
      kind === 'llm'
        ? [...KNOWN_LLM_PROVIDERS]
        : kind === 'academic'
          ? [...KNOWN_ACADEMIC_PROVIDERS]
          : kind === 'storage'
            ? [...KNOWN_STORAGE_PROVIDERS]
            : [...KNOWN_LLM_PROVIDERS, ...KNOWN_ACADEMIC_PROVIDERS, ...KNOWN_STORAGE_PROVIDERS];

    return mergeProvidersCaseInsensitive([
      ...base,
      ...matchingDiscovered,
      ...(provider ? [provider] : []),
    ]);
  }, [discoveredProviders, kind, provider]);

  const handleGranularityChange = (next: ApiLogGranularity) => {
    if (next === granularity) return;
    setGranularity(next);
    setSelectedPeriod(null);
    setPage(1);
  };

  const handleKindChange = (next: ApiLogKindFilter) => {
    if (next === kind) return;
    setKind(next);
    setPage(1);
    if (provider && next !== 'all') {
      const currentProviderKind = classifyApiKind(provider);
      if (currentProviderKind !== null && currentProviderKind !== next) {
        setProvider('');
      }
    }
  };

  const handleResetFilters = () => {
    setKind('all');
    setProvider('');
    setStatus('');
    setSelectedPeriod(null);
    setPage(1);
  };

  const hasActiveFilters = kind !== 'all' || provider !== '' || status !== '' || selectedPeriod !== null;

  const budget = data?.budget;
  const budgetHasLimit = budget !== undefined && budget.daily_usd_limit !== null && budget.daily_usd_limit > 0;
  const budgetRawPct =
    budget && budgetHasLimit && budget.daily_usd_limit
      ? (budget.spent_today_usd / budget.daily_usd_limit) * 100
      : 0;
  const budgetProgressPct = Math.min(100, Math.max(0, budgetRawPct));

  const totalPages = data ? Math.max(1, data.total_pages ?? Math.ceil(data.total / data.page_size)) : 1;
  const timelineHeading =
    granularity === 'day'
      ? m.apiLogs.timelineTitleDay
      : granularity === 'month'
        ? m.apiLogs.timelineTitleMonth
        : m.apiLogs.timelineTitleYear;

  const granularityOptions: { value: ApiLogGranularity; label: string }[] = [
    { value: 'day', label: m.apiLogs.granularityDay },
    { value: 'month', label: m.apiLogs.granularityMonth },
    { value: 'year', label: m.apiLogs.granularityYear },
  ];

  const kindOptions: { value: ApiLogKindFilter; label: string }[] = [
    { value: 'all', label: m.apiLogs.kindAll },
    { value: 'llm', label: m.apiLogs.kindLlm },
    { value: 'academic', label: m.apiLogs.kindAcademic },
    { value: 'storage', label: m.apiLogs.kindStorage },
  ];

  return (
    <div className="space-y-5">
      {/* Compact Today Budget Strip */}
      {budget && (
        <section
          className={`rounded-2xl border p-4 transition-colors shadow-2xs ${
            budget.exceeded
              ? 'border-rose-300 bg-rose-50/75 dark:border-rose-800 dark:bg-rose-950/35'
              : 'border-slate-200/90 bg-white/95 dark:border-slate-800/90 dark:bg-slate-900/90'
          }`}
        >
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex items-start gap-2.5">
              {budget.exceeded ? (
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600 dark:text-rose-400" />
              ) : (
                <Coins className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
              )}
              <div>
                <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-slate-900 dark:text-slate-100">
                  <span>{m.apiLogs.budgetTitle}</span>
                  {budget.exceeded ? (
                    <span className="inline-flex items-center rounded-full border border-rose-300 bg-rose-100 px-2 py-0.5 text-[11px] font-medium text-rose-700 dark:border-rose-700 dark:bg-rose-950/80 dark:text-rose-300">
                      {m.apiLogs.budgetExceeded}
                    </span>
                  ) : !budgetHasLimit ? (
                    <span className="inline-flex items-center rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                      {m.apiLogs.budgetUnlimited}
                    </span>
                  ) : (
                    <span className="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300">
                      {m.apiLogs.budgetNormal}
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-xs text-slate-600 dark:text-slate-300 tabular-nums">
                  {t(m.apiLogs.budgetSummaryLine, {
                    spent: formatCost(budget.spent_today_usd),
                    limit: budget.daily_usd_limit !== null ? formatCost(budget.daily_usd_limit) : m.common.unlimited,
                    remaining: budget.remaining_usd !== null ? formatCost(budget.remaining_usd) : m.common.unlimited,
                  })}
                  {budgetHasLimit ? ` (${budgetRawPct.toFixed(1)}%)` : ''}
                </p>
              </div>
            </div>

            {budgetHasLimit && (
              <div className="w-full lg:w-64">
                <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all duration-300 ${
                      budget.exceeded
                        ? 'bg-rose-500'
                        : budgetProgressPct >= 80
                          ? 'bg-amber-500'
                          : 'bg-gradient-to-r from-indigo-500 to-cyan-500'
                    }`}
                    style={{ width: `${Math.max(budgetProgressPct, budget.spent_today_usd > 0 ? 3 : 0)}%` }}
                  />
                </div>
              </div>
            )}
          </div>
        </section>
      )}

      {/* Controls & Filter Bar */}
      <section className="pc-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            {/* Granularity Toggle */}
            <div className="inline-flex rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950/60 p-0.5 text-xs">
              {granularityOptions.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => handleGranularityChange(opt.value)}
                  className={`px-3 py-1.5 rounded-lg font-medium transition-colors ${
                    granularity === opt.value
                      ? 'bg-indigo-600 text-white'
                      : 'text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-slate-100'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {/* Kind Toggle */}
            <div className="inline-flex rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950/60 p-0.5 text-xs">
              {kindOptions.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => handleKindChange(opt.value)}
                  className={`px-3 py-1.5 rounded-lg font-medium transition-colors ${
                    kind === opt.value
                      ? 'bg-indigo-600 text-white'
                      : 'text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-slate-100'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label={m.apiLogs.filterProviderLabel}
              value={provider}
              onChange={(e) => {
                setProvider(e.target.value);
                setPage(1);
              }}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
            >
              <option value="">{m.apiLogs.filterAllProviders}</option>
              {providerOptions.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>

            <select
              aria-label={m.apiLogs.filterStatusLabel}
              value={status}
              onChange={(e) => {
                setStatus(e.target.value as ApiLogStatus | '');
                setPage(1);
              }}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
            >
              <option value="">{m.apiLogs.filterAllStatuses}</option>
              <option value="ok">{m.apiLogs.statusOkOption}</option>
              <option value="error">{m.apiLogs.statusErrorOption}</option>
            </select>

            <button
              type="button"
              onClick={handleResetFilters}
              disabled={!hasActiveFilters}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-xs text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-40"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              {m.apiLogs.resetFilters}
            </button>
          </div>
        </div>

        {selectedPeriod && (
          <div className="flex flex-wrap items-center gap-2 pt-1 text-xs">
            <span className="text-slate-500 dark:text-slate-400">{m.apiLogs.linkedPeriodLabel}</span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 font-mono text-indigo-700 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-300">
              {t(m.apiLogs.linkedPeriodValue, { period: selectedPeriod })}
              <button
                type="button"
                aria-label={m.apiLogs.clearPeriodAria}
                onClick={() => {
                  setSelectedPeriod(null);
                  setPage(1);
                }}
                className="rounded-full p-0.5 hover:bg-indigo-100 dark:hover:bg-indigo-900"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          </div>
        )}
      </section>

      {/* Error Banner */}
      {error && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-800 dark:bg-rose-950/40 px-4 py-3 text-xs text-rose-700 dark:text-rose-300">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => setLocalReloadNonce((n) => n + 1)}
            className="rounded-lg border border-rose-300 dark:border-rose-700 bg-white dark:bg-rose-950/60 px-2.5 py-1 font-medium text-rose-700 dark:text-rose-200 hover:bg-rose-50 dark:hover:bg-rose-900/60"
          >
            {m.common.retry}
          </button>
        </div>
      )}

      {/* Initial Loading Skeleton */}
      {!data && loading ? (
        <div className="space-y-4">
          <div className="h-52 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 animate-pulse" />
          <div className="h-72 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 animate-pulse" />
        </div>
      ) : data ? (
        <>
          {/* Historical Period Summary Section */}
          <section className="pc-card p-5">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{timelineHeading}</h3>
                  {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-500" />}
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400">{m.apiLogs.timelineSubtitle}</p>
              </div>
              <div className="flex items-center gap-3 text-xs text-slate-500 dark:text-slate-400">
                <span className="tabular-nums">
                  {t(m.apiLogs.timelineCount, { count: formatNumber(data.timeline.length) })}
                </span>
                {selectedPeriod && (
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedPeriod(null);
                      setPage(1);
                    }}
                    className="text-indigo-600 dark:text-cyan-400 hover:underline"
                  >
                    {m.apiLogs.clearPeriodBtn}
                  </button>
                )}
              </div>
            </div>

            {data.timeline.length === 0 ? (
              <EmptyState
                icon={ScrollText}
                title={m.apiLogs.timelineEmptyTitle}
                description={m.apiLogs.timelineEmptyDesc}
                action={
                  hasActiveFilters ? (
                    <button
                      type="button"
                      onClick={handleResetFilters}
                      className="rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500"
                    >
                      {m.apiLogs.timelineEmptyAction}
                    </button>
                  ) : undefined
                }
              />
            ) : (
              <div className="overflow-x-auto max-h-96 overflow-y-auto">
                <table className="w-full text-xs text-left">
                  <thead className="sticky top-0 z-10 bg-white/95 dark:bg-slate-900/95 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                    <tr>
                      <th className="py-2 pr-3 font-medium">{m.apiLogs.colPeriod}</th>
                      <th className="py-2 pr-3 font-medium">{m.apiLogs.colApis}</th>
                      <th className="py-2 pr-3 font-medium text-right">{m.apiLogs.colTotalCalls}</th>
                      <th className="py-2 pr-3 font-medium text-right">{m.apiLogs.colSuccessFail}</th>
                      <th className="py-2 pr-3 font-medium text-right">{m.apiLogs.colTokensInOut}</th>
                      <th className="py-2 font-medium text-right">{m.apiLogs.colTotalCost}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {data.timeline.map((row) => {
                      const isSelected = selectedPeriod === row.period;
                      return (
                        <tr
                          key={row.period}
                          tabIndex={0}
                          aria-selected={isSelected}
                          onClick={() => {
                            setSelectedPeriod((prev) => (prev === row.period ? null : row.period));
                            setPage(1);
                          }}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              setSelectedPeriod((prev) => (prev === row.period ? null : row.period));
                              setPage(1);
                            }
                          }}
                          className={`cursor-pointer transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${
                            isSelected
                              ? 'bg-indigo-50/90 dark:bg-indigo-950/50 ring-1 ring-inset ring-indigo-300 dark:ring-indigo-700'
                              : 'hover:bg-slate-50/80 dark:hover:bg-slate-800/40'
                          }`}
                        >
                          <td className="py-2.5 pr-3 font-mono font-medium text-slate-900 dark:text-slate-100 whitespace-nowrap">
                            {row.period}
                          </td>
                          <td className="py-2.5 pr-3">
                            <div className="flex flex-wrap gap-1">
                              {row.apis.map((apiName) => {
                                const apiKind = classifyApiKind(apiName);
                                const badgeClass =
                                  apiKind === 'llm'
                                    ? 'border-indigo-200 bg-indigo-50 text-indigo-700 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-300'
                                    : apiKind === 'academic'
                                      ? 'border-teal-200 bg-teal-50 text-teal-700 dark:border-teal-800 dark:bg-teal-950/60 dark:text-teal-300'
                                      : apiKind === 'storage'
                                        ? 'border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300'
                                        : 'border-slate-200 bg-slate-100 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300';
                                return (
                                  <span
                                    key={apiName}
                                    className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[11px] font-medium ${badgeClass}`}
                                  >
                                    {apiName}
                                  </span>
                                );
                              })}
                            </div>
                          </td>
                          <td className="py-2.5 pr-3 text-right tabular-nums whitespace-nowrap">
                            <span className="font-semibold text-slate-900 dark:text-slate-100">
                              {formatNumber(row.total_calls)}
                            </span>
                            <span className="ml-1.5 text-[11px] text-slate-400">
                              {t(m.apiLogs.colCallsBreakdown, {
                                llm: formatNumber(row.llm_calls),
                                academic: formatNumber(row.academic_calls),
                                storage: formatNumber(row.storage_calls ?? 0),
                              })}
                            </span>
                          </td>
                          <td className="py-2.5 pr-3 text-right tabular-nums whitespace-nowrap">
                            <span className="text-emerald-600 dark:text-emerald-400">
                              {formatNumber(row.ok_calls)}
                            </span>
                            <span className="mx-1 text-slate-400">/</span>
                            <span
                              className={
                                row.error_calls > 0
                                  ? 'font-medium text-rose-600 dark:text-rose-400'
                                  : 'text-slate-400'
                              }
                            >
                              {formatNumber(row.error_calls)}
                            </span>
                          </td>
                          <td className="py-2.5 pr-3 text-right tabular-nums whitespace-nowrap text-slate-600 dark:text-slate-300">
                            {formatNumber(row.input_tokens)} / {formatNumber(row.output_tokens)}
                          </td>
                          <td className="py-2.5 text-right tabular-nums font-semibold text-slate-900 dark:text-slate-100 whitespace-nowrap">
                            {formatCost(row.estimated_cost_usd)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Single Call Detail Table Section */}
          <section ref={detailsTopRef} className="pc-card p-5 scroll-mt-20">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                    {m.apiLogs.detailsTitle}
                  </h3>
                  {selectedPeriod && (
                    <span className="rounded-full bg-indigo-50 dark:bg-indigo-950/60 border border-indigo-200 dark:border-indigo-800 px-2 py-0.5 font-mono text-[11px] text-indigo-700 dark:text-indigo-300">
                      {selectedPeriod}
                    </span>
                  )}
                  {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-500" />}
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
                  {t(m.apiLogs.detailsSubtitle, { count: formatNumber(data.total) })}
                </p>
              </div>

              <div className="flex items-center gap-2 text-xs">
                <label className="flex items-center gap-1.5 text-slate-500 dark:text-slate-400">
                  <span>{m.apiLogs.detailsPageSizeLabel}</span>
                  <select
                    aria-label={m.apiLogs.detailsPageSizeLabel}
                    value={pageSize}
                    onChange={(e) => {
                      setPageSize(Number(e.target.value));
                      setPage(1);
                    }}
                    className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1 text-xs text-slate-700 dark:text-slate-200"
                  >
                    {[20, 50, 100].map((size) => (
                      <option key={size} value={size}>
                        {t(m.apiLogs.detailsPageSizeOption, { size })}
                      </option>
                    ))}
                  </select>
                </label>
                {hasActiveFilters && (
                  <button
                    type="button"
                    onClick={handleResetFilters}
                    className="rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-xs text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
                  >
                    {m.common.resetAll}
                  </button>
                )}
              </div>
            </div>

            {data.items.length === 0 ? (
              <EmptyState
                icon={ScrollText}
                title={m.apiLogs.detailsEmptyTitle}
                description={
                  selectedPeriod
                    ? t(m.apiLogs.detailsEmptyDescPeriod, { period: selectedPeriod })
                    : m.apiLogs.detailsEmptyDescAll
                }
                action={
                  hasActiveFilters ? (
                    <div className="flex flex-wrap items-center justify-center gap-2">
                      {selectedPeriod && (
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedPeriod(null);
                            setPage(1);
                          }}
                          className="rounded-xl border border-slate-200 dark:border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800"
                        >
                          {m.apiLogs.clearPeriodBtn}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={handleResetFilters}
                        className="rounded-xl bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
                      >
                        {m.common.resetAll}
                      </button>
                    </div>
                  ) : undefined
                }
              />
            ) : (
              <>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs text-left">
                    <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                      <tr>
                        <th className="py-2 pr-3 font-medium">{m.apiLogs.colTime}</th>
                        <th className="py-2 pr-3 font-medium">{m.apiLogs.colOrigin}</th>
                        <th className="py-2 pr-3 font-medium">{m.apiLogs.colKind}</th>
                        <th className="py-2 pr-3 font-medium">{m.apiLogs.colProvider}</th>
                        <th className="py-2 pr-3 font-medium">{m.apiLogs.colModelOrOp}</th>
                        <th className="py-2 pr-3 font-medium">{m.apiLogs.colTask}</th>
                        <th className="py-2 pr-3 font-medium text-right">{m.apiLogs.colTokenUsage}</th>
                        <th className="py-2 pr-3 font-medium text-right">{m.apiLogs.colSingleCost}</th>
                        <th className="py-2 pr-3 font-medium text-right">{m.apiLogs.colDuration}</th>
                        <th className="py-2 font-medium">{m.apiLogs.colStatusError}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {data.items.map((item: ApiLogRecord) => {
                        const mappedTask =
                          item.task && item.task in m.apiLogs.taskLabels
                            ? m.apiLogs.taskLabels[item.task as keyof typeof m.apiLogs.taskLabels]
                            : null;
                        const taskLabel = mappedTask ?? item.task;
                        const hasTokens = item.input_tokens !== null || item.output_tokens !== null;
                        return (
                          <tr
                            key={`${item.kind}-${item.id}`}
                            className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40"
                          >
                            <td
                              className="py-2.5 pr-3 tabular-nums text-slate-600 dark:text-slate-300 whitespace-nowrap"
                              title={`UTC: ${item.created_at}`}
                            >
                              {formatFullDateTime(item.created_at)}
                            </td>
                            <td className="py-2.5 pr-3 whitespace-nowrap">
                              {item.origin === 'cloud' ? (
                                <span className="inline-flex items-center gap-1 rounded-full border border-sky-200 bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700 dark:border-sky-800 dark:bg-sky-950/60 dark:text-sky-300">
                                  <Cloud className="h-3 w-3" />
                                  {m.apiLogs.originCloud}
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                                  <HardDrive className="h-3 w-3" />
                                  {m.apiLogs.originLocal}
                                </span>
                              )}
                            </td>
                            <td className="py-2.5 pr-3 whitespace-nowrap">
                              {item.kind === 'llm' ? (
                                <span className="inline-flex items-center rounded-md border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 text-[11px] font-medium text-indigo-700 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-300">
                                  {m.apiLogs.kindLlmBadge}
                                </span>
                              ) : item.kind === 'academic' ? (
                                <span className="inline-flex items-center rounded-md border border-teal-200 bg-teal-50 px-1.5 py-0.5 text-[11px] font-medium text-teal-700 dark:border-teal-800 dark:bg-teal-950/60 dark:text-teal-300">
                                  {m.apiLogs.kindAcademicBadge}
                                </span>
                              ) : (
                                <span className="inline-flex items-center rounded-md border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-700 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300">
                                  {m.apiLogs.kindStorageBadge}
                                </span>
                              )}
                            </td>
                            <td className="py-2.5 pr-3 font-medium text-slate-800 dark:text-slate-200 whitespace-nowrap">
                              {item.provider}
                            </td>
                            <td className="py-2.5 pr-3 font-mono text-[11px] text-slate-700 dark:text-slate-300 whitespace-nowrap">
                              {item.model_or_operation}
                            </td>
                            <td className="py-2.5 pr-3 whitespace-nowrap">
                              {taskLabel ? (
                                <div>
                                  <span className="text-slate-700 dark:text-slate-200">{taskLabel}</span>
                                  {mappedTask && (
                                    <span className="block font-mono text-[10px] text-slate-400 dark:text-slate-500">
                                      {item.task}
                                    </span>
                                  )}
                                </div>
                              ) : (
                                <span className="text-slate-400">-</span>
                              )}
                            </td>
                            <td className="py-2.5 pr-3 text-right tabular-nums text-slate-600 dark:text-slate-300 whitespace-nowrap">
                              {item.kind !== 'llm' || !hasTokens ? (
                                <span className="text-slate-400">-</span>
                              ) : (
                                <span>
                                  {m.apiLogs.tokenIn} {formatNumber(item.input_tokens ?? 0)} / {m.apiLogs.tokenOut}{' '}
                                  {formatNumber(item.output_tokens ?? 0)}
                                </span>
                              )}
                            </td>
                            <td className="py-2.5 pr-3 text-right tabular-nums whitespace-nowrap">
                              {item.kind === 'academic' || item.kind === 'storage' ? (
                                <span
                                  title="$0.0000"
                                  className="inline-flex items-center rounded bg-emerald-50 dark:bg-emerald-950/60 px-1.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300"
                                >
                                  {m.apiLogs.freeZero}
                                </span>
                              ) : typeof item.estimated_cost_usd === 'number' &&
                                Number.isFinite(item.estimated_cost_usd) ? (
                                <span className="font-medium text-slate-900 dark:text-slate-100">
                                  {formatCost(item.estimated_cost_usd)}
                                </span>
                              ) : (
                                <span
                                  title={m.apiLogs.unknownCostTooltip}
                                  className="inline-flex items-center rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-700 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300"
                                >
                                  {m.apiLogs.unknownCost}
                                </span>
                              )}
                            </td>
                            <td className="py-2.5 pr-3 text-right tabular-nums text-slate-600 dark:text-slate-300 whitespace-nowrap">
                              {formatDuration(item.duration_ms)}
                            </td>
                            <td className="py-2.5 whitespace-nowrap">
                              <div className="flex flex-wrap items-center gap-1.5">
                                {item.status === 'ok' ? (
                                  <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300">
                                    <CheckCircle2 className="h-3 w-3" />
                                    {m.apiLogs.statusOk}
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700 dark:border-rose-800 dark:bg-rose-950/60 dark:text-rose-300">
                                    <XCircle className="h-3 w-3" />
                                    {m.apiLogs.statusError}
                                  </span>
                                )}
                                {item.status_code !== null && (
                                  <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                                    HTTP {item.status_code}
                                  </span>
                                )}
                                {item.error_type && (
                                  <span className="font-mono text-[11px] text-rose-600 dark:text-rose-400">
                                    {item.error_type}
                                  </span>
                                )}
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                {/* Pagination */}
                <div className="mt-4 border-t border-slate-100 dark:border-slate-800 pt-2">
                  <PaginationBar
                    page={data.page}
                    totalPages={totalPages}
                    total={data.total}
                    disabled={loading}
                    onPageChange={setPage}
                    scrollTargetRef={detailsTopRef}
                  />
                </div>
              </>
            )}
          </section>
        </>
      ) : null}
    </div>
  );
}
