import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  BookMarked,
  Coins,
  Cpu,
  Database,
  Gauge,
  LayoutDashboard,
  RefreshCw,
  ScrollText,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';
import { SUMMARY_STATUS_BADGE, apiGet } from '../api/client';
import { ApiLogsPanel } from '../components/ApiLogsPanel';
import { EmptyState, PageHeader } from '../components/Layout';
import { useI18n } from '../i18n';
import type { BudgetStatus, CapabilitiesResponse, DashboardOverview, NavTab, SummaryStatus } from '../types/api';

interface OverviewPageProps {
  onNavigate: (tab: NavTab) => void;
  capabilities?: CapabilitiesResponse | null;
  capabilitiesLoading?: boolean;
}

type OverviewSubTab = 'core' | 'api_logs';

const FUNNEL_STAGES: {
  key: keyof DashboardOverview['funnel'];
  barClass: string;
}[] = [
  { key: 'total', barClass: 'bg-slate-500 dark:bg-slate-400' },
  { key: 'scored', barClass: 'bg-indigo-500' },
  { key: 'passed_screening', barClass: 'bg-blue-500' },
  { key: 'deep_summary_eligible', barClass: 'bg-cyan-500' },
  { key: 'summarized', barClass: 'bg-emerald-500' },
  { key: 'pdf_archived', barClass: 'bg-violet-500' },
  { key: 'obsidian_exported', barClass: 'bg-amber-500' },
];

const RUN_STATUS_STYLE: Record<string, string> = {
  completed:
    'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800',
  running: 'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800',
  partial: 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800',
  failed: 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800',
};

export function OverviewPage({
  onNavigate,
  capabilities,
  capabilitiesLoading = false,
}: OverviewPageProps) {
  const {
    m,
    t,
    formatNumber,
    formatCost,
    formatDateTime,
    summaryStatusLabel,
    taskTypeLabel,
    taskStatusLabel,
    formatSources,
    translateError,
  } = useI18n();

  const [subTab, setSubTab] = useState<OverviewSubTab>('core');
  const [data, setData] = useState<DashboardOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [logsLoading, setLogsLoading] = useState(false);
  const [logsRefreshNonce, setLogsRefreshNonce] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [usageWindow, setUsageWindow] = useState<'last_30d' | 'total'>('last_30d');

  const readOnly = Boolean(capabilities?.read_only);
  const canTriggerTasks = capabilities
    ? !capabilities.read_only && capabilities.features.tasks !== false
    : !capabilitiesLoading;
  const canViewApiLogs = capabilities
    ? !capabilities.read_only && capabilities.features.api_logs !== false
    : !capabilitiesLoading;

  useEffect(() => {
    if (!canViewApiLogs && subTab === 'api_logs') {
      setSubTab('core');
    }
  }, [canViewApiLogs, subTab]);

  const fetchOverview = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await apiGet<DashboardOverview>('/api/dashboard/overview', undefined, signal);
        setData(res);
      } catch (err) {
        if (!signal?.aborted) {
          setError(translateError(err, m.overview.loadError));
        }
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [m.overview.loadError, translateError],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchOverview(controller.signal);
    return () => controller.abort();
  }, [fetchOverview]);

  const handleBudgetChange = useCallback((budget: BudgetStatus) => {
    setData((prev) => (prev ? { ...prev, budget } : prev));
  }, []);

  const usageSummary = data ? (usageWindow === 'last_30d' ? data.llm_usage.last_30d : data.llm_usage.total) : null;
  const usageRows = data
    ? usageWindow === 'last_30d'
      ? data.llm_usage.by_provider_task_30d
      : data.llm_usage.by_provider_task_total
    : [];

  const activeSubTab: OverviewSubTab = canViewApiLogs ? subTab : 'core';
  const isRefreshing = activeSubTab === 'core' ? loading : logsLoading;
  const budget = data?.budget ?? null;
  const budgetLimit = budget?.daily_usd_limit ?? null;
  const budgetHasLimit = budgetLimit !== null && budgetLimit > 0;
  const budgetRawPct = budget
    ? budgetHasLimit
      ? (budget.spent_today_usd / budgetLimit) * 100
      : budget.exceeded
        ? 100
        : 0
    : 0;
  const budgetProgressPct = Math.min(100, Math.max(0, budgetRawPct));

  return (
    <div>
      <PageHeader
        title={m.overview.title}
        subtitle={readOnly ? m.overview.showcaseSubtitle : m.overview.subtitle}
        actions={
          <>
            <button
              type="button"
              onClick={() => (activeSubTab === 'core' ? void fetchOverview() : setLogsRefreshNonce((n) => n + 1))}
              disabled={isRefreshing}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3.5 py-2 text-xs font-medium text-slate-700 dark:text-slate-200 shadow-2xs hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-50 transition-colors"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
              {activeSubTab === 'core' ? m.overview.refreshMetrics : m.overview.refreshLogs}
            </button>
            {canTriggerTasks && (
              <button
                type="button"
                onClick={() => onNavigate('tasks')}
                className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 px-3.5 py-2 text-xs font-medium text-white shadow-xs transition-all"
              >
                <Activity className="h-3.5 w-3.5" />
                {m.overview.triggerTask}
              </button>
            )}
          </>
        }
      />

      {/* Secondary Sub-tabs */}
      {canViewApiLogs && (
        <div
          role="tablist"
          aria-label={m.overview.tabAriaLabel}
          className="mb-6 inline-flex rounded-xl border border-slate-200/90 dark:border-slate-800 bg-white/90 dark:bg-slate-900/90 p-1 shadow-2xs"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeSubTab === 'core'}
            onClick={() => setSubTab('core')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium transition-all ${
              activeSubTab === 'core'
                ? 'bg-indigo-600 text-white shadow-2xs'
                : 'text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
            }`}
          >
            <LayoutDashboard className="h-3.5 w-3.5" />
            {m.overview.tabCore}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeSubTab === 'api_logs'}
            onClick={() => setSubTab('api_logs')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium transition-all ${
              activeSubTab === 'api_logs'
                ? 'bg-indigo-600 text-white shadow-2xs'
                : 'text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
            }`}
          >
            <ScrollText className="h-3.5 w-3.5" />
            {m.overview.tabApiLogs}
            {budget?.exceeded && (
              <span
                className={`rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${
                  activeSubTab === 'api_logs'
                    ? 'bg-rose-500 text-white'
                    : 'bg-rose-100 text-rose-700 dark:bg-rose-950/80 dark:text-rose-300'
                }`}
              >
                {m.overview.circuitBrokenPill}
              </span>
            )}
          </button>
        </div>
      )}

      {activeSubTab === 'api_logs' ? (
        <ApiLogsPanel
          refreshNonce={logsRefreshNonce}
          onBudgetChange={handleBudgetChange}
          onLoadingChange={setLogsLoading}
        />
      ) : (
        <>
          {error && (
            <div className="mb-6 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-800 dark:bg-rose-950/40 px-4 py-3 text-xs text-rose-700 dark:text-rose-300">
              {error}
            </div>
          )}

          {!data && loading ? (
            <div className="space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                {[1, 2, 3, 4].map((item) => (
                  <div
                    key={item}
                    className="h-32 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 animate-pulse"
                  />
                ))}
              </div>
              <div className="h-36 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 animate-pulse" />
            </div>
          ) : data ? (
            <div className="space-y-6">
              {/* KPI Cards */}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <div className="pc-card p-5 transition-shadow hover:shadow-md">
                  <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                    <span className="font-medium">{m.overview.kpiTotalPapers}</span>
                    <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-indigo-50 dark:bg-indigo-950/70 text-indigo-600 dark:text-indigo-400">
                      <Database className="h-4 w-4" />
                    </span>
                  </div>
                  <div className="mt-2.5 text-2xl font-bold text-slate-900 dark:text-slate-100 tabular-nums">
                    {formatNumber(data.total_papers)}
                  </div>
                  <div className="mt-2 flex items-center gap-3 text-xs text-slate-500 dark:text-slate-400 tabular-nums">
                    <span>{t(m.overview.kpiLast7d, { count: formatNumber(data.new_papers_7d) })}</span>
                    <span>{t(m.overview.kpiLast30d, { count: formatNumber(data.new_papers_30d) })}</span>
                  </div>
                </div>

                <div className="pc-card p-5 transition-shadow hover:shadow-md">
                  <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                    <span className="font-medium">{m.overview.kpiSummaryTitle}</span>
                    <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-50 dark:bg-emerald-950/70 text-emerald-600 dark:text-emerald-400">
                      <BookMarked className="h-4 w-4" />
                    </span>
                  </div>
                  <div className="mt-2.5 text-2xl font-bold text-slate-900 dark:text-slate-100 tabular-nums">
                    {formatNumber(data.status_counts.summarized)}
                    <span className="ml-1.5 text-xs font-normal text-slate-400">
                      {m.overview.kpiSummarizedSuffix}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {(['pending', 'screened', 'failed'] as SummaryStatus[]).map((key) => (
                      <span
                        key={key}
                        className={`inline-flex items-center px-1.5 py-0.5 rounded-md text-[11px] border tabular-nums ${SUMMARY_STATUS_BADGE[key]}`}
                      >
                        {summaryStatusLabel(key)} {formatNumber(data.status_counts[key])}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="pc-card p-5 transition-shadow hover:shadow-md">
                  <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                    <span className="font-medium">{m.overview.kpiTotalCost}</span>
                    <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-amber-50 dark:bg-amber-950/70 text-amber-600 dark:text-amber-400">
                      <Coins className="h-4 w-4" />
                    </span>
                  </div>
                  <div className="mt-2.5 text-2xl font-bold text-slate-900 dark:text-slate-100 tabular-nums">
                    {formatCost(data.llm_usage.total.estimated_cost_usd)}
                  </div>
                  <div className="mt-2 text-xs text-slate-500 dark:text-slate-400 tabular-nums">
                    {t(m.overview.kpiLast30dCost, {
                      cost: formatCost(data.llm_usage.last_30d.estimated_cost_usd),
                      tokens: formatNumber(data.llm_usage.last_30d.total_tokens),
                    })}
                  </div>
                </div>

                <div className="pc-card p-5 transition-shadow hover:shadow-md">
                  <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                    <span className="font-medium">{m.overview.kpiVectorsTitle}</span>
                    <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-cyan-50 dark:bg-cyan-950/70 text-cyan-600 dark:text-cyan-400">
                      <Cpu className="h-4 w-4" />
                    </span>
                  </div>
                  <div className="mt-2.5 text-2xl font-bold text-slate-900 dark:text-slate-100 tabular-nums">
                    {formatNumber(data.embedding_count)}
                    <span className="ml-1.5 text-xs font-normal text-slate-400">{m.common.vectorsUnit}</span>
                  </div>
                  <div className="mt-2 text-xs text-slate-500 dark:text-slate-400 tabular-nums">
                    {t(m.overview.kpiReadStats, {
                      unread: formatNumber(data.read_status_counts.unread),
                      reading: formatNumber(data.read_status_counts.reading),
                      read: formatNumber(data.read_status_counts.read),
                    })}
                  </div>
                </div>
              </div>

              {/* Today API Budget Card */}
              {budget !== null && (
                <section
                  className={`rounded-2xl border p-5 transition-colors shadow-2xs ${
                    budget.exceeded
                      ? 'border-rose-300 bg-rose-50/75 dark:border-rose-800 dark:bg-rose-950/35'
                      : budgetHasLimit && budgetProgressPct >= 80
                        ? 'border-amber-200 bg-white/95 dark:border-amber-800/80 dark:bg-slate-900/90'
                        : 'border-slate-200/90 bg-white/95 dark:border-slate-800/90 dark:bg-slate-900/90'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2.5">
                      {budget.exceeded ? (
                        <ShieldAlert className="h-5 w-5 text-rose-600 dark:text-rose-400" />
                      ) : (
                        <Gauge className="h-5 w-5 text-indigo-500 dark:text-cyan-400" />
                      )}
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                            {m.overview.budgetTitle}
                          </h3>
                          {budget.exceeded ? (
                            <span className="inline-flex items-center gap-1 rounded-full border border-rose-300 bg-rose-100 px-2 py-0.5 text-[11px] font-medium text-rose-700 dark:border-rose-700 dark:bg-rose-950/80 dark:text-rose-300">
                              {m.overview.budgetExceededBadge}
                            </span>
                          ) : !budgetHasLimit ? (
                            <span className="inline-flex items-center rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                              {m.overview.budgetUnlimitedBadge}
                            </span>
                          ) : budgetProgressPct >= 80 ? (
                            <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-700 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300">
                              {m.overview.budgetWarningBadge}
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300">
                              <ShieldCheck className="h-3 w-3" />
                              {m.overview.budgetNormalBadge}
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-slate-500 dark:text-slate-400">{m.overview.budgetSubtitle}</p>
                      </div>
                    </div>

                    {canViewApiLogs && (
                      <button
                        type="button"
                        onClick={() => setSubTab('api_logs')}
                        className="text-xs font-medium text-indigo-600 dark:text-cyan-400 hover:underline"
                      >
                        {m.overview.budgetViewLogs}
                      </button>
                    )}
                  </div>

                  {budget.exceeded && (
                    <div
                      role="alert"
                      className="mt-4 flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-100/80 px-3.5 py-2.5 text-xs text-rose-800 dark:border-rose-800 dark:bg-rose-950/70 dark:text-rose-200"
                    >
                      <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-600 dark:text-rose-400" />
                      <span>{m.overview.budgetAlertText}</span>
                    </div>
                  )}

                  <div className="mt-4 grid grid-cols-1 sm:grid-cols-3 gap-4">
                    <div className="rounded-xl bg-slate-50/90 dark:bg-slate-950/55 px-3.5 py-2.5">
                      <div className="text-xs text-slate-500 dark:text-slate-400">{m.overview.budgetSpentToday}</div>
                      <div className="mt-1 text-lg font-bold text-slate-900 dark:text-slate-100 tabular-nums">
                        {formatCost(budget.spent_today_usd)}
                      </div>
                    </div>
                    <div className="rounded-xl bg-slate-50/90 dark:bg-slate-950/55 px-3.5 py-2.5">
                      <div className="text-xs text-slate-500 dark:text-slate-400">{m.overview.budgetDailyLimit}</div>
                      <div className="mt-1 text-lg font-bold text-slate-900 dark:text-slate-100 tabular-nums">
                        {budget.daily_usd_limit !== null ? formatCost(budget.daily_usd_limit) : m.overview.budgetLimitOff}
                      </div>
                    </div>
                    <div className="rounded-xl bg-slate-50/90 dark:bg-slate-950/55 px-3.5 py-2.5">
                      <div className="text-xs text-slate-500 dark:text-slate-400">{m.overview.budgetRemaining}</div>
                      <div
                        className={`mt-1 text-lg font-bold tabular-nums ${
                          budget.exceeded
                            ? 'text-rose-600 dark:text-rose-400'
                            : 'text-slate-900 dark:text-slate-100'
                        }`}
                      >
                        {budget.remaining_usd !== null ? formatCost(budget.remaining_usd) : m.overview.budgetUnlimited}
                      </div>
                    </div>
                  </div>

                  {budgetHasLimit || budget.exceeded ? (
                    <div className="mt-4">
                      <div className="flex items-center justify-between text-xs mb-1.5">
                        <span className="text-slate-600 dark:text-slate-300">{m.overview.budgetProgressLabel}</span>
                        <span className="font-semibold text-slate-900 dark:text-slate-100 tabular-nums">
                          {budgetRawPct.toFixed(1)}%
                        </span>
                      </div>
                      <div className="h-2.5 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                        <div
                          className={`h-full rounded-full transition-all duration-300 ${
                            budget.exceeded
                              ? 'bg-rose-500'
                              : budgetProgressPct >= 80
                                ? 'bg-amber-500'
                                : 'bg-gradient-to-r from-indigo-500 to-cyan-500'
                          }`}
                          style={{
                            width: `${Math.max(
                              budgetProgressPct,
                              budget.spent_today_usd > 0 || budget.exceeded ? 3 : 0,
                            )}%`,
                          }}
                        />
                      </div>
                    </div>
                  ) : (
                    <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">{m.overview.budgetDisabledHint}</p>
                  )}
                </section>
              )}

              {/* Funnel & LLM Cost */}
              <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
                {/* Screening Funnel */}
                <section className="lg:col-span-6 pc-card p-5">
                  <div className="flex items-center justify-between mb-4">
                    <div>
                      <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                        {m.overview.funnelTitle}
                      </h3>
                      <p className="text-xs text-slate-500 dark:text-slate-400">{m.overview.funnelSubtitle}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => onNavigate('papers')}
                      className="text-xs font-medium text-indigo-600 dark:text-cyan-400 hover:underline"
                    >
                      {m.overview.funnelViewPapers}
                    </button>
                  </div>

                  <div className="space-y-3">
                    {FUNNEL_STAGES.map((stage) => {
                      const count = data.funnel[stage.key];
                      const base = Math.max(data.funnel.total, 1);
                      const pct = data.funnel.total > 0 ? Math.round((count / base) * 100) : 0;
                      return (
                        <div key={stage.key}>
                          <div className="flex items-center justify-between text-xs mb-1">
                            <span className="text-slate-700 dark:text-slate-300">
                              {m.overview.funnelStages[stage.key]}
                            </span>
                            <span className="font-medium text-slate-900 dark:text-slate-100 tabular-nums">
                              {formatNumber(count)} <span className="text-slate-400">({pct}%)</span>
                            </span>
                          </div>
                          <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                            <div
                              className={`h-full rounded-full transition-all duration-300 ${stage.barClass}`}
                              style={{ width: `${Math.max(pct, count > 0 ? 3 : 0)}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </section>

                {/* LLM Usage Breakdown */}
                <section className="lg:col-span-6 pc-card p-5">
                  <div className="flex items-center justify-between mb-4 gap-2">
                    <div>
                      <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                        {m.overview.llmTitle}
                      </h3>
                      <p className="text-xs text-slate-500 dark:text-slate-400">{m.overview.llmSubtitle}</p>
                    </div>
                    <div className="inline-flex rounded-xl border border-slate-200 dark:border-slate-700 p-0.5 text-xs">
                      <button
                        type="button"
                        onClick={() => setUsageWindow('last_30d')}
                        className={`px-2.5 py-1 rounded-lg transition-colors ${
                          usageWindow === 'last_30d'
                            ? 'bg-indigo-600 text-white'
                            : 'text-slate-600 dark:text-slate-400'
                        }`}
                      >
                        {m.overview.window30d}
                      </button>
                      <button
                        type="button"
                        onClick={() => setUsageWindow('total')}
                        className={`px-2.5 py-1 rounded-lg transition-colors ${
                          usageWindow === 'total'
                            ? 'bg-indigo-600 text-white'
                            : 'text-slate-600 dark:text-slate-400'
                        }`}
                      >
                        {m.overview.windowTotal}
                      </button>
                    </div>
                  </div>

                  {usageSummary && (
                    <div className="grid grid-cols-3 gap-3 mb-4 rounded-xl bg-slate-50/90 dark:bg-slate-950/55 p-3 text-xs">
                      <div>
                        <div className="text-slate-500 dark:text-slate-400">{m.overview.llmCalls}</div>
                        <div className="mt-0.5 font-semibold text-slate-900 dark:text-slate-100 tabular-nums">
                          {formatNumber(usageSummary.calls)}
                          {usageSummary.error_calls > 0 && (
                            <span className="ml-1 text-rose-500">
                              {t(m.overview.llmFailedCount, { count: formatNumber(usageSummary.error_calls) })}
                            </span>
                          )}
                        </div>
                      </div>
                      <div>
                        <div className="text-slate-500 dark:text-slate-400">{m.overview.llmInOutTokens}</div>
                        <div className="mt-0.5 font-semibold text-slate-900 dark:text-slate-100 tabular-nums">
                          {formatNumber(usageSummary.input_tokens)} / {formatNumber(usageSummary.output_tokens)}
                        </div>
                      </div>
                      <div>
                        <div className="text-slate-500 dark:text-slate-400">{m.overview.llmEstimatedCost}</div>
                        <div className="mt-0.5 font-semibold text-slate-900 dark:text-slate-100 tabular-nums">
                          {formatCost(usageSummary.estimated_cost_usd)}
                        </div>
                      </div>
                    </div>
                  )}

                  {usageRows.length === 0 ? (
                    <div className="py-8 text-center text-xs text-slate-400">{m.overview.llmEmpty}</div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs text-left">
                        <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                          <tr>
                            <th className="py-2 font-medium">{m.overview.colProviderTask}</th>
                            <th className="py-2 font-medium text-right">{m.overview.colCalls}</th>
                            <th className="py-2 font-medium text-right">{m.overview.colTokens}</th>
                            <th className="py-2 font-medium text-right">{m.overview.colCost}</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                          {usageRows.map((row) => (
                            <tr key={`${row.provider}-${row.task}`}>
                              <td className="py-2.5">
                                <span className="font-medium text-slate-800 dark:text-slate-200">{row.provider}</span>
                                <span className="ml-1.5 text-slate-400 font-mono">{row.task}</span>
                              </td>
                              <td className="py-2.5 text-right tabular-nums">
                                {formatNumber(row.calls)}
                                {row.error_calls > 0 && (
                                  <span className="ml-1 text-rose-500">
                                    {t(m.overview.llmErrorShort, { count: formatNumber(row.error_calls) })}
                                  </span>
                                )}
                              </td>
                              <td className="py-2.5 text-right tabular-nums text-slate-600 dark:text-slate-300">
                                {formatNumber(row.total_tokens)}
                              </td>
                              <td className="py-2.5 text-right tabular-nums font-medium text-slate-900 dark:text-slate-100">
                                {formatCost(row.estimated_cost_usd)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              </div>

              {/* Recent Ingestion Runs */}
              {(!readOnly || data.recent_runs.length > 0) && (
                <section className="pc-card p-5">
                  <div className="flex items-center justify-between mb-4">
                    <div>
                      <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                        {m.overview.runsTitle}
                      </h3>
                      <p className="text-xs text-slate-500 dark:text-slate-400">{m.overview.runsSubtitle}</p>
                    </div>
                    {canTriggerTasks && (
                      <button
                        type="button"
                        onClick={() => onNavigate('tasks')}
                        className="text-xs font-medium text-indigo-600 dark:text-cyan-400 hover:underline"
                      >
                        {m.overview.runsGoTasks}
                      </button>
                    )}
                  </div>

                  {data.recent_runs.length === 0 ? (
                    <EmptyState
                      title={m.overview.runsEmptyTitle}
                      description={m.overview.runsEmptyDesc}
                      action={
                        canTriggerTasks ? (
                          <button
                            type="button"
                            onClick={() => onNavigate('tasks')}
                            className="rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500"
                          >
                            {m.overview.runsEmptyAction}
                          </button>
                        ) : undefined
                      }
                    />
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs text-left">
                        <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                          <tr>
                            <th className="py-2 pr-3 font-medium">{m.overview.colRunId}</th>
                            <th className="py-2 pr-3 font-medium">{m.overview.colRunTask}</th>
                            <th className="py-2 pr-3 font-medium">{m.overview.colRunSource}</th>
                            <th className="py-2 pr-3 font-medium">{m.overview.colRunStatus}</th>
                            <th className="py-2 pr-3 font-medium text-right">{m.overview.colRunFetched}</th>
                            <th className="py-2 pr-3 font-medium text-right">{m.overview.colRunInserted}</th>
                            <th className="py-2 pr-3 font-medium text-right">{m.overview.colRunMerged}</th>
                            <th className="py-2 pr-3 font-medium text-right">{m.overview.colRunPdf}</th>
                            <th className="py-2 font-medium text-right">{m.overview.colRunStarted}</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                          {data.recent_runs.map((run) => (
                            <tr key={run.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                              <td className="py-2.5 pr-3 font-mono text-slate-400">#{run.id}</td>
                              <td className="py-2.5 pr-3 font-medium text-slate-800 dark:text-slate-200">
                                {taskTypeLabel(run.task)}
                              </td>
                              <td className="py-2.5 pr-3 text-slate-500 dark:text-slate-400">
                                {formatSources(run.source)}
                              </td>
                              <td className="py-2.5 pr-3">
                                <span
                                  className={`inline-flex px-2 py-0.5 rounded-full text-[11px] border ${
                                    RUN_STATUS_STYLE[run.status] ?? RUN_STATUS_STYLE.running
                                  }`}
                                >
                                  {taskStatusLabel(run.status)}
                                </span>
                              </td>
                              <td className="py-2.5 pr-3 text-right tabular-nums">
                                {formatNumber(run.fetched_count)}
                              </td>
                              <td className="py-2.5 pr-3 text-right tabular-nums text-emerald-600 dark:text-emerald-400">
                                {formatNumber(run.inserted_count)}
                              </td>
                              <td className="py-2.5 pr-3 text-right tabular-nums text-slate-500">
                                {formatNumber(run.duplicate_count)}
                              </td>
                              <td className="py-2.5 pr-3 text-right tabular-nums">
                                {formatNumber(run.pdf_download_count)}
                              </td>
                              <td className="py-2.5 text-right tabular-nums text-slate-500">
                                {formatDateTime(run.started_at)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
