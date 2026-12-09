import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  Check,
  Copy,
  FileText,
  Flame,
  FolderCheck,
  Loader2,
  Sparkles,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { CATEGORY_COLORS, apiGet, apiPost } from '../api/client';
import { EmptyState, PageHeader } from '../components/Layout';
import { MarkdownPreview } from '../components/MarkdownPreview';
import { LANGUAGE_OPTIONS, SUPPORTED_LANGUAGES, useI18n, type LanguageCode } from '../i18n';
import type { CapabilitiesResponse, TopicConfig, TrendMetricsResponse, TrendReportResponse } from '../types/api';

interface TrendsPageProps {
  topics: Record<string, TopicConfig>;
  onSearchKeyword: (keyword: string) => void;
  capabilities?: CapabilitiesResponse | null;
}

const TOOLTIP_STYLE = {
  backgroundColor: 'var(--pc-tooltip-bg)',
  borderColor: 'var(--pc-tooltip-border)',
  color: 'var(--pc-tooltip-text)',
  borderRadius: '0.75rem',
  fontSize: '12px',
};

export function TrendsPage({ topics, onSearchKeyword, capabilities }: TrendsPageProps) {
  const { language, m, t, formatDate, formatNumber, topicLabel, sourceLabel, translateError } = useI18n();

  const canGenerateReport = !capabilities?.read_only && (capabilities?.features.generate_report ?? true);
  const canExportObsidian = !capabilities?.read_only && (capabilities?.features.obsidian_export ?? true);
  const supportedLanguages = capabilities?.supported_languages?.length
    ? capabilities.supported_languages
    : SUPPORTED_LANGUAGES;

  const [granularity, setGranularity] = useState<'week' | 'month'>('week');
  const [days, setDays] = useState(90);
  const [chartType, setChartType] = useState<'line' | 'bar'>('line');
  const [paperTab, setPaperTab] = useState<'by_score' | 'by_upvotes' | 'by_citations'>('by_score');

  const [metrics, setMetrics] = useState<TrendMetricsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Report generation
  const [reportGranularity, setReportGranularity] = useState<'week' | 'month'>('week');
  const [reportDays, setReportDays] = useState(7);
  const [reportTopN, setReportTopN] = useState(15);
  const [reportTitle, setReportTitle] = useState('');
  const [reportLanguage, setReportLanguage] = useState<LanguageCode>(language);
  const hasEditedReportLanguageRef = useRef(false);
  const [exportObsidian, setExportObsidian] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [reportError, setReportError] = useState<string | null>(null);
  const [report, setReport] = useState<TrendReportResponse | null>(null);
  const [rawView, setRawView] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!hasEditedReportLanguageRef.current) {
      setReportLanguage(language);
    }
  }, [language]);

  const loadMetrics = useCallback(
    (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      apiGet<TrendMetricsResponse>('/api/trends/metrics', { granularity, days }, signal)
        .then((res) => setMetrics(res))
        .catch((err) => {
          if (!signal?.aborted) {
            setError(translateError(err, m.trends.loadError));
          }
        })
        .finally(() => {
          if (!signal?.aborted) setLoading(false);
        });
    },
    [granularity, days, m.trends.loadError, translateError],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadMetrics(controller.signal);
    return () => controller.abort();
  }, [loadMetrics]);

  const handleGenerateReport = async (event: FormEvent) => {
    event.preventDefault();
    if (!canGenerateReport) return;
    setGenerating(true);
    setReportError(null);
    try {
      const res = await apiPost<TrendReportResponse>('/api/trends/report', {
        granularity: reportGranularity,
        days: reportDays,
        top_n: reportTopN,
        export_obsidian: canExportObsidian && exportObsidian,
        title: reportTitle.trim() || null,
        language: reportLanguage,
      });
      setReport(res);
    } catch (err) {
      setReportError(translateError(err, m.trends.reportFailed));
    } finally {
      setGenerating(false);
    }
  };

  const handleCopyMarkdown = async () => {
    if (!report) return;
    await navigator.clipboard.writeText(report.markdown);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  const topicKeys = metrics ? Object.keys(metrics.topic_totals) : Object.keys(topics);
  const chartData = metrics
    ? metrics.series.map((point) => ({
        bucket: point.bucket,
        total: point.total,
        ...point.counts,
      }))
    : [];

  return (
    <div>
      <PageHeader
        title={m.trends.title}
        subtitle={canGenerateReport ? m.trends.subtitle : m.trends.subtitleReadOnly}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setGranularity('week')}
                className={`px-3 py-1 rounded-lg font-medium ${
                  granularity === 'week' ? 'bg-indigo-600 text-white' : 'text-slate-600 dark:text-slate-300'
                }`}
              >
                {m.trends.granularityWeek}
              </button>
              <button
                type="button"
                onClick={() => setGranularity('month')}
                className={`px-3 py-1 rounded-lg font-medium ${
                  granularity === 'month' ? 'bg-indigo-600 text-white' : 'text-slate-600 dark:text-slate-300'
                }`}
              >
                {m.trends.granularityMonth}
              </button>
            </div>

            <select
              aria-label={m.trends.windowLabel}
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-xs text-slate-700 dark:text-slate-200"
            >
              <option value={30}>{m.trends.days30}</option>
              <option value={90}>{m.trends.days90}</option>
              <option value={180}>{m.trends.days180}</option>
              <option value={365}>{m.trends.days365}</option>
            </select>
          </div>
        }
      />

      {error && (
        <div className="mb-5 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-800 dark:bg-rose-950/40 px-4 py-3 text-xs text-rose-700 dark:text-rose-300">
          {error}
        </div>
      )}

      {loading && !metrics ? (
        <div className="flex items-center justify-center py-20 gap-2 text-sm text-slate-500">
          <Loader2 className="h-4 w-4 animate-spin text-indigo-500" />
          <span>{m.trends.loading}</span>
        </div>
      ) : metrics ? (
        <div className="space-y-6">
          {/* Topic Series Chart + Top Keywords */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            <section className="lg:col-span-8 pc-card p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{m.trends.chartTitle}</h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    {t(m.trends.chartSubtitle, {
                      start: formatDate(metrics.window.start_date),
                      end: formatDate(metrics.window.end_date),
                      count: formatNumber(metrics.window.total_papers),
                    })}
                  </p>
                </div>
                <div className="inline-flex rounded-xl border border-slate-200 dark:border-slate-700 p-0.5 text-xs">
                  <button
                    type="button"
                    onClick={() => setChartType('line')}
                    className={`px-2.5 py-1 rounded-lg ${
                      chartType === 'line' ? 'bg-indigo-600 text-white' : 'text-slate-600 dark:text-slate-400'
                    }`}
                  >
                    {m.trends.chartLine}
                  </button>
                  <button
                    type="button"
                    onClick={() => setChartType('bar')}
                    className={`px-2.5 py-1 rounded-lg ${
                      chartType === 'bar' ? 'bg-indigo-600 text-white' : 'text-slate-600 dark:text-slate-400'
                    }`}
                  >
                    {m.trends.chartBar}
                  </button>
                </div>
              </div>

              {chartData.length === 0 ? (
                <EmptyState title={m.trends.chartEmptyTitle} description={m.trends.chartEmptyDesc} />
              ) : (
                <div className="h-72 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    {chartType === 'line' ? (
                      <LineChart data={chartData} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" opacity={0.25} />
                        <XAxis dataKey="bucket" tick={{ fontSize: 11, fill: '#94a3b8' }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#94a3b8' }} />
                        <Tooltip contentStyle={TOOLTIP_STYLE} />
                        <Legend wrapperStyle={{ fontSize: 11 }} />
                        {topicKeys.map((key) => (
                          <Line
                            key={key}
                            type="monotone"
                            dataKey={key}
                            name={topicLabel(key, topics[key] ? topics : metrics.topic_labels)}
                            stroke={CATEGORY_COLORS[key] ?? '#6366f1'}
                            strokeWidth={2}
                            dot={{ r: 2.5 }}
                          />
                        ))}
                      </LineChart>
                    ) : (
                      <BarChart data={chartData} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" opacity={0.25} />
                        <XAxis dataKey="bucket" tick={{ fontSize: 11, fill: '#94a3b8' }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#94a3b8' }} />
                        <Tooltip contentStyle={TOOLTIP_STYLE} />
                        <Legend wrapperStyle={{ fontSize: 11 }} />
                        {topicKeys.map((key) => (
                          <Bar
                            key={key}
                            dataKey={key}
                            stackId="topics"
                            name={topicLabel(key, topics[key] ? topics : metrics.topic_labels)}
                            fill={CATEGORY_COLORS[key] ?? '#6366f1'}
                          />
                        ))}
                      </BarChart>
                    )}
                  </ResponsiveContainer>
                </div>
              )}
            </section>

            {/* Top 20 Keywords */}
            <section className="lg:col-span-4 pc-card p-5 flex flex-col">
              <div className="flex items-center gap-2 mb-3">
                <Flame className="h-4 w-4 text-rose-500" />
                <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{m.trends.keywordsTitle}</h3>
              </div>
              <p className="text-[11px] text-slate-500 dark:text-slate-400 mb-3">{m.trends.keywordsSubtitle}</p>

              {metrics.top_keywords.length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-400">{m.trends.keywordsEmpty}</div>
              ) : (
                <div className="flex-1 overflow-y-auto max-h-72 pr-1 space-y-2">
                  {metrics.top_keywords.map((item, idx) => (
                    <button
                      key={item.keyword}
                      type="button"
                      onClick={() => onSearchKeyword(item.keyword)}
                      className="w-full flex items-center justify-between gap-2 rounded-xl border border-slate-100 dark:border-slate-800 px-3 py-2 text-left hover:bg-indigo-50/60 dark:hover:bg-indigo-950/35 transition-colors"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="text-[11px] font-mono text-slate-400 w-4">{idx + 1}</span>
                        <span className="text-xs font-medium text-slate-800 dark:text-slate-200 truncate">
                          {item.keyword}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 shrink-0 tabular-nums">
                        {item.delta > 0 ? (
                          <span className="inline-flex items-center gap-0.5 text-[11px] text-emerald-600 dark:text-emerald-400">
                            <TrendingUp className="h-3 w-3" />+{formatNumber(item.delta)}
                          </span>
                        ) : item.delta < 0 ? (
                          <span className="inline-flex items-center gap-0.5 text-[11px] text-rose-500">
                            <TrendingDown className="h-3 w-3" />
                            {formatNumber(item.delta)}
                          </span>
                        ) : (
                          <span className="text-[11px] text-slate-400">0</span>
                        )}
                        <span className="rounded-md bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[11px] font-semibold text-slate-700 dark:text-slate-300">
                          {formatNumber(item.count)}
                        </span>
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </section>
          </div>

          {/* Venues + Representative Papers */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            <section className="lg:col-span-5 pc-card p-5">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100 mb-1">{m.trends.venuesTitle}</h3>
              <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">{m.trends.venuesSubtitle}</p>

              {metrics.venue_distribution.length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-400">{m.trends.venuesEmpty}</div>
              ) : (
                <div className="h-56 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={metrics.venue_distribution}
                      layout="vertical"
                      margin={{ top: 0, right: 16, left: 10, bottom: 0 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" opacity={0.25} />
                      <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11, fill: '#94a3b8' }} />
                      <YAxis type="category" dataKey="venue" width={92} tick={{ fontSize: 11, fill: '#94a3b8' }} />
                      <Tooltip contentStyle={TOOLTIP_STYLE} />
                      <Bar dataKey="count" name={m.trends.chartCountSeries} fill="#4f46e5" radius={[0, 6, 6, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}

              {metrics.source_distribution.length > 0 && (
                <div className="mt-4 pt-3 border-t border-slate-200 dark:border-slate-800 flex flex-wrap gap-2">
                  {metrics.source_distribution.map((src) => (
                    <span
                      key={src.source}
                      className="rounded-lg bg-slate-100 dark:bg-slate-800 px-2.5 py-1 text-xs text-slate-700 dark:text-slate-300 tabular-nums"
                    >
                      {sourceLabel(src.source)}: {formatNumber(src.count)}
                    </span>
                  ))}
                </div>
              )}
            </section>

            {/* Top Papers */}
            <section className="lg:col-span-7 pc-card p-5">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                    {m.trends.topPapersTitle}
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">{m.trends.topPapersSubtitle}</p>
                </div>
                <div className="inline-flex rounded-xl border border-slate-200 dark:border-slate-700 p-0.5 text-xs">
                  {(
                    [
                      ['by_score', m.trends.tabScore],
                      ['by_upvotes', m.trends.tabUpvotes],
                      ['by_citations', m.trends.tabCitations],
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setPaperTab(key)}
                      className={`px-2.5 py-1 rounded-lg ${
                        paperTab === key ? 'bg-indigo-600 text-white' : 'text-slate-600 dark:text-slate-400'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              {metrics.top_papers[paperTab].length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-400">{m.trends.topPapersEmpty}</div>
              ) : (
                <div className="divide-y divide-slate-100 dark:divide-slate-800 max-h-68 overflow-y-auto pr-1">
                  {metrics.top_papers[paperTab].map((paper, idx) => (
                    <div key={paper.id} className="py-2.5 flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-[11px] font-mono text-slate-400">#{idx + 1}</span>
                          <button
                            type="button"
                            onClick={() => onSearchKeyword(paper.title)}
                            className="text-xs font-medium text-slate-900 dark:text-slate-100 hover:text-indigo-600 dark:hover:text-cyan-400 text-left truncate"
                          >
                            {paper.title}
                          </button>
                        </div>
                        <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-slate-500">
                          <span>{topicLabel(paper.category, topics)}</span>
                          <span>{formatDate(paper.published_date)}</span>
                          {paper.venue && <span>{paper.venue}</span>}
                        </div>
                      </div>
                      <div className="text-right shrink-0 text-xs tabular-nums">
                        <div className="font-semibold text-indigo-600 dark:text-cyan-400">
                          {paper.score !== null && paper.score !== undefined
                            ? t(m.trends.scoreSuffix, { score: paper.score.toFixed(1) })
                            : '-'}
                        </div>
                        <div className="text-[11px] text-slate-400">
                          {t(m.trends.citationsShort, { count: formatNumber(paper.citation_count) })} ·{' '}
                          {t(m.trends.upvotesShort, { count: formatNumber(paper.hf_upvotes) })}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>

          {/* Trend Report Generator */}
          {canGenerateReport && (
            <section className="pc-card p-5 space-y-5">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-200 dark:border-slate-800 pb-4">
                <div>
                  <div className="flex items-center gap-2">
                    <Sparkles className="h-4 w-4 text-indigo-600 dark:text-cyan-400" />
                    <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{m.trends.reportTitle}</h3>
                  </div>
                  <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                    {canExportObsidian ? m.trends.reportDescObsidian : m.trends.reportDescNoObsidian}
                  </p>
                </div>
              </div>

              <form onSubmit={handleGenerateReport} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-12 gap-3 items-end">
                <div className="lg:col-span-2">
                  <label className="block text-[11px] text-slate-500 mb-1">{m.trends.reportPeriod}</label>
                  <select
                    value={reportGranularity}
                    onChange={(e) => {
                      const g = e.target.value as 'week' | 'month';
                      setReportGranularity(g);
                      setReportDays(g === 'week' ? 7 : 30);
                    }}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-2 text-xs"
                  >
                    <option value="week">{m.trends.reportWeekly}</option>
                    <option value="month">{m.trends.reportMonthly}</option>
                  </select>
                </div>
                <div className="lg:col-span-1">
                  <label className="block text-[11px] text-slate-500 mb-1">{m.trends.reportDays}</label>
                  <input
                    type="number"
                    min={1}
                    max={365}
                    value={reportDays}
                    onChange={(e) => setReportDays(Number(e.target.value))}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-2 text-xs tabular-nums"
                  />
                </div>
                <div className="lg:col-span-1">
                  <label className="block text-[11px] text-slate-500 mb-1">{m.trends.reportTopN}</label>
                  <input
                    type="number"
                    min={3}
                    max={50}
                    value={reportTopN}
                    onChange={(e) => setReportTopN(Number(e.target.value))}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-2 text-xs tabular-nums"
                  />
                </div>
                <div className="lg:col-span-2">
                  <label className="block text-[11px] text-slate-500 mb-1">{m.trends.reportLanguageLabel}</label>
                  <select
                    aria-label={m.trends.reportLanguageLabel}
                    value={reportLanguage}
                    onChange={(e) => {
                      hasEditedReportLanguageRef.current = true;
                      setReportLanguage(e.target.value as LanguageCode);
                    }}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-2 text-xs"
                  >
                    {supportedLanguages.map((code) => {
                      const opt = LANGUAGE_OPTIONS.find((item) => item.code === code);
                      return (
                        <option key={code} value={code}>
                          {opt?.label ?? code}
                        </option>
                      );
                    })}
                  </select>
                </div>
                <div className="lg:col-span-3">
                  <label className="block text-[11px] text-slate-500 mb-1">{m.trends.reportCustomTitle}</label>
                  <input
                    type="text"
                    value={reportTitle}
                    onChange={(e) => setReportTitle(e.target.value)}
                    placeholder={m.trends.reportCustomTitlePlaceholder}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-2 text-xs"
                  />
                </div>
                <div className="lg:col-span-3 flex flex-col gap-2">
                  {canExportObsidian && (
                    <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={exportObsidian}
                        onChange={(e) => setExportObsidian(e.target.checked)}
                        className="rounded border-slate-300 text-indigo-600"
                      />
                      {m.trends.reportExportObsidian}
                    </label>
                  )}
                  <button
                    type="submit"
                    disabled={generating}
                    className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 px-3.5 py-2 text-xs font-medium text-white shadow-xs disabled:opacity-50"
                  >
                    {generating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileText className="h-3.5 w-3.5" />}
                    {m.trends.reportGenerateBtn}
                  </button>
                </div>
              </form>

              {reportError && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-800 dark:bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-700 dark:text-rose-300">
                  {reportError}
                </div>
              )}

              {report && (
                <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-slate-50/75 dark:bg-slate-950/45 p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 dark:border-slate-800 pb-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">{report.title}</span>
                        <span className="rounded-md bg-indigo-50 dark:bg-indigo-950/60 px-2 py-0.5 text-[11px] font-mono text-indigo-700 dark:text-indigo-300">
                          {report.model}
                        </span>
                      </div>
                      {report.exported && report.report_path && (
                        <div className="flex items-center gap-1.5 text-[11px] text-emerald-700 dark:text-emerald-400">
                          <FolderCheck className="h-3.5 w-3.5" />
                          <span>{t(m.trends.reportExportedTo, { path: report.report_path })}</span>
                        </div>
                      )}
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setRawView((prev) => !prev)}
                        className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs hover:bg-slate-50 dark:hover:bg-slate-800"
                      >
                        {rawView ? m.trends.reportRenderPreview : m.trends.reportRawMarkdown}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleCopyMarkdown()}
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs hover:bg-slate-50 dark:hover:bg-slate-800"
                      >
                        {copied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
                        {copied ? m.common.copied : m.common.copy}
                      </button>
                    </div>
                  </div>

                  {rawView ? (
                    <pre className="whitespace-pre-wrap font-mono text-xs text-slate-700 dark:text-slate-300 leading-relaxed max-h-[540px] overflow-y-auto">
                      {report.markdown}
                    </pre>
                  ) : (
                    <div className="rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-5">
                      <MarkdownPreview markdown={report.markdown} />
                    </div>
                  )}
                </div>
              )}
            </section>
          )}
        </div>
      ) : null}
    </div>
  );
}
