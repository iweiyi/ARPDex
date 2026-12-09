import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  CloudDownload,
  Cpu,
  GraduationCap,
  History,
  Loader2,
  Play,
  RefreshCw,
  Sparkles,
  Zap,
} from 'lucide-react';
import {
  DEFAULT_VENUE_SOURCES,
  apiGet,
  apiPost,
  getSourceMeta,
} from '../api/client';
import { EmptyState, PageHeader } from '../components/Layout';
import { useI18n, type Messages } from '../i18n';
import type {
  CapabilitiesResponse,
  TaskRecord,
  TasksListResponse,
  TopicConfig,
  VenueSyncTaskRequest,
} from '../types/api';

interface TasksPageProps {
  topics: Record<string, TopicConfig>;
  capabilities?: CapabilitiesResponse | null;
}

const TASK_STATUS_BADGE: Record<string, string> = {
  queued: 'bg-slate-100 text-slate-700 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700',
  running: 'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800',
  completed:
    'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800',
  partial: 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800',
  failed: 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800',
};

const HIDDEN_RESULT_KEYS = new Set([
  'preview',
  'errors',
  'warnings',
  'year_targets',
  'topic_targets',
  'source_counts',
  'failed_sources',
]);

export function TasksPage({ topics, capabilities }: TasksPageProps) {
  const {
    language,
    m,
    t,
    formatNumber,
    formatDate,
    formatDateTime,
    topicLabel,
    taskTypeLabel,
    taskStatusLabel,
    sourceLabel,
    formatSources,
    translateError,
  } = useI18n();

  const [data, setData] = useState<TasksListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  // Backfill form
  const [bfYears, setBfYears] = useState(3);
  const [bfTarget, setBfTarget] = useState(30);
  const [bfTopic, setBfTopic] = useState('');
  const [bfDryRun, setBfDryRun] = useState(true);
  const [bfSkipS2, setBfSkipS2] = useState(true);

  // Daily form
  const [dailyDays, setDailyDays] = useState(1);
  const [dailyDryRun, setDailyDryRun] = useState(true);

  // Summarize form
  const [sumLimit, setSumLimit] = useState(20);
  const [sumRetryFailed, setSumRetryFailed] = useState(false);

  // Embedding form
  const [embLimit, setEmbLimit] = useState(200);

  // Venue sync form
  const availableVenueSources = useMemo(
    () =>
      capabilities?.supported_venue_sources?.length
        ? capabilities.supported_venue_sources
        : [...DEFAULT_VENUE_SOURCES],
    [capabilities?.supported_venue_sources],
  );
  const hasEditedVenueSourcesRef = useRef(false);
  const [venueSources, setVenueSources] = useState<string[]>(availableVenueSources);
  const [venueYear, setVenueYear] = useState<number>(() => new Date().getFullYear());
  const [venueLimit, setVenueLimit] = useState<number>(30);
  const [venueDryRun, setVenueDryRun] = useState<boolean>(true);

  useEffect(() => {
    if (!hasEditedVenueSourcesRef.current) {
      setVenueSources(availableVenueSources);
    }
  }, [availableVenueSources]);

  const loadTasks = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const res = await apiGet<TasksListResponse>('/api/tasks', undefined, signal);
        setData(res);
      } catch (err) {
        if (!signal?.aborted) {
          setBanner({ kind: 'err', text: translateError(err, m.tasks.loadError) });
        }
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [m.tasks.loadError, translateError],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadTasks(controller.signal);
    return () => controller.abort();
  }, [loadTasks]);

  const hasActive = Boolean(data?.tasks.some((item) => item.status === 'queued' || item.status === 'running'));
  const syncingCloud =
    submitting === 'sync_cloud' ||
    Boolean(
      data?.tasks.some(
        (task) => task.task_type === 'sync_cloud' && (task.status === 'queued' || task.status === 'running'),
      ),
    );

  useEffect(() => {
    if (!hasActive) return;
    const timer = window.setInterval(() => {
      void loadTasks();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [hasActive, loadTasks]);

  const triggerTask = async (kind: string, path: string, payload: unknown) => {
    setSubmitting(kind);
    setBanner(null);
    try {
      const created = await apiPost<TaskRecord>(path, payload);
      setBanner({
        kind: 'ok',
        text: t(m.tasks.submittedNotice, {
          label: taskTypeLabel(created.task_type),
          id: created.task_id,
        }),
      });
      await loadTasks();
    } catch (err) {
      setBanner({ kind: 'err', text: translateError(err, m.tasks.triggerFailed) });
    } finally {
      setSubmitting(null);
    }
  };

  const handleBackfill = (e: FormEvent) => {
    e.preventDefault();
    void triggerTask('backfill', '/api/tasks/backfill', {
      years: bfYears,
      target: bfTarget,
      topic: bfTopic || null,
      dry_run: bfDryRun,
      skip_s2: bfSkipS2,
    });
  };

  const handleDaily = (e: FormEvent) => {
    e.preventDefault();
    void triggerTask('daily', '/api/tasks/daily', {
      days: dailyDays,
      dry_run: dailyDryRun,
    });
  };

  const handleSummarize = (e: FormEvent) => {
    e.preventDefault();
    void triggerTask('summarize', '/api/tasks/summarize', {
      limit: sumLimit,
      retry_failed: sumRetryFailed,
    });
  };

  const handleIndexEmbeddings = (e: FormEvent) => {
    e.preventDefault();
    void triggerTask('index_embeddings', '/api/tasks/index-embeddings', {
      limit: embLimit,
    });
  };

  const toggleVenueSource = (source: string) => {
    hasEditedVenueSourcesRef.current = true;
    setVenueSources((prev) => {
      const nextSet = new Set(prev);
      if (nextSet.has(source)) {
        nextSet.delete(source);
      } else {
        nextSet.add(source);
      }
      return availableVenueSources.filter((item) => nextSet.has(item));
    });
  };

  const toggleAllVenueSources = () => {
    hasEditedVenueSourcesRef.current = true;
    setVenueSources((prev) => (prev.length === availableVenueSources.length ? [] : [...availableVenueSources]));
  };

  const handleVenueSync = (e: FormEvent) => {
    e.preventDefault();
    if (venueSources.length === 0) {
      setBanner({ kind: 'err', text: m.tasks.venueErrNoSource });
      return;
    }
    if (!Number.isInteger(venueYear) || venueYear < 1900 || venueYear > 2100) {
      setBanner({ kind: 'err', text: m.tasks.venueErrYear });
      return;
    }
    if (!Number.isInteger(venueLimit) || venueLimit < 1 || venueLimit > 200) {
      setBanner({ kind: 'err', text: m.tasks.venueErrLimit });
      return;
    }
    const payload: VenueSyncTaskRequest = {
      sources: venueSources,
      year: venueYear,
      limit_per_source: venueLimit,
      dry_run: venueDryRun,
    };
    void triggerTask('venue_sync', '/api/tasks/sync-venues', payload);
  };

  const resultLabel = (key: string): string =>
    key in m.tasks.resultLabels
      ? m.tasks.resultLabels[key as keyof Messages['tasks']['resultLabels']]
      : key;

  const listSeparator = language === 'zh-CN' || language === 'zh-TW' || language === 'ja' ? '、' : ', ';

  return (
    <div>
      <PageHeader
        title={m.tasks.title}
        subtitle={m.tasks.subtitle}
        actions={
          <button
            type="button"
            onClick={() => void loadTasks()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3.5 py-2 text-xs font-medium text-slate-700 dark:text-slate-200 shadow-2xs hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${hasActive ? 'animate-spin text-indigo-500' : ''}`} />
            {m.tasks.refreshQueue}
          </button>
        }
      />

      {banner && (
        <div
          className={`mb-5 rounded-xl border px-4 py-3 text-xs flex items-center gap-2 ${
            banner.kind === 'ok'
              ? 'bg-emerald-50 border-emerald-200 text-emerald-800 dark:bg-emerald-950/40 dark:border-emerald-800 dark:text-emerald-200'
              : 'bg-rose-50 border-rose-200 text-rose-800 dark:bg-rose-950/40 dark:border-rose-800 dark:text-rose-200'
          }`}
        >
          {banner.kind === 'ok' ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <AlertTriangle className="h-4 w-4 shrink-0" />
          )}
          <span>{banner.text}</span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-6">
        {/* Backfill */}
        <form onSubmit={handleBackfill} className="pc-card p-5 flex flex-col justify-between space-y-4">
          <div>
            <div className="flex items-center gap-2.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-50 dark:bg-indigo-950/70 text-indigo-600 dark:text-indigo-400">
                <History className="h-4 w-4" />
              </span>
              {m.tasks.backfillTitle}
            </div>
            <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">{m.tasks.backfillDesc}</p>
            <div className="mt-4 grid grid-cols-2 sm:grid-cols-3 gap-3">
              <div>
                <label className="block text-[11px] text-slate-500 mb-1">{m.tasks.backfillYears}</label>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={bfYears}
                  onChange={(e) => setBfYears(Number(e.target.value))}
                  className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-500 mb-1">{m.tasks.backfillTarget}</label>
                <input
                  type="number"
                  min={1}
                  max={2000}
                  value={bfTarget}
                  onChange={(e) => setBfTarget(Number(e.target.value))}
                  className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums"
                />
              </div>
              <div className="col-span-2 sm:col-span-1">
                <label className="block text-[11px] text-slate-500 mb-1">{m.tasks.backfillTopic}</label>
                <select
                  value={bfTopic}
                  onChange={(e) => setBfTopic(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2 py-1.5 text-xs"
                >
                  <option value="">{m.tasks.backfillAllTopics}</option>
                  {Object.keys(topics).map((key) => (
                    <option key={key} value={key}>
                      {topicLabel(key, topics)}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap gap-4 text-xs text-slate-600 dark:text-slate-300">
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={bfDryRun}
                  onChange={(e) => setBfDryRun(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600"
                />
                {m.tasks.backfillDryRun}
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={bfSkipS2}
                  onChange={(e) => setBfSkipS2(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600"
                />
                {m.tasks.backfillSkipS2}
              </label>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting === 'backfill'}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {submitting === 'backfill' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            {bfDryRun ? m.tasks.backfillBtnDry : m.tasks.backfillBtnRun}
          </button>
        </form>

        {/* Daily */}
        <form onSubmit={handleDaily} className="pc-card p-5 flex flex-col justify-between space-y-4">
          <div>
            <div className="flex items-center gap-2.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-amber-50 dark:bg-amber-950/70 text-amber-600 dark:text-amber-400">
                <Zap className="h-4 w-4" />
              </span>
              {m.tasks.dailyTitle}
            </div>
            <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">{m.tasks.dailyDesc}</p>
            <div className="mt-4 flex flex-wrap items-end gap-4">
              <div className="w-32">
                <label className="block text-[11px] text-slate-500 mb-1">{m.tasks.dailyDays}</label>
                <input
                  type="number"
                  min={1}
                  max={30}
                  value={dailyDays}
                  onChange={(e) => setDailyDays(Number(e.target.value))}
                  className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums"
                />
              </div>
              <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300 pb-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={dailyDryRun}
                  onChange={(e) => setDailyDryRun(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600"
                />
                {m.tasks.dailyDryRun}
              </label>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting === 'daily'}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-amber-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-amber-500 disabled:opacity-50"
          >
            {submitting === 'daily' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            {dailyDryRun ? m.tasks.dailyBtnDry : m.tasks.dailyBtnRun}
          </button>
        </form>

        {/* Venue Sync */}
        <form onSubmit={handleVenueSync} className="pc-card p-5 flex flex-col justify-between space-y-4">
          <div>
            <div className="flex items-center gap-2.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-violet-50 dark:bg-violet-950/70 text-violet-600 dark:text-violet-400">
                <GraduationCap className="h-4 w-4" />
              </span>
              {m.tasks.venueTitle}
            </div>
            <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">{m.tasks.venueDesc}</p>

            <div className="mt-4 space-y-3">
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-[11px] text-slate-500">{m.tasks.venueSourcesLabel}</span>
                  <button
                    type="button"
                    onClick={toggleAllVenueSources}
                    className="text-[11px] text-indigo-600 dark:text-cyan-400 hover:underline"
                  >
                    {venueSources.length === availableVenueSources.length ? m.tasks.venueClearAll : m.tasks.venueSelectAll}
                  </button>
                </div>
                <div className="grid grid-cols-2 gap-2 text-xs text-slate-700 dark:text-slate-200">
                  {availableVenueSources.map((src) => (
                    <label key={src} className="inline-flex items-center gap-1.5 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={venueSources.includes(src)}
                        onChange={() => toggleVenueSource(src)}
                        className="rounded border-slate-300 text-violet-600"
                      />
                      <span>{sourceLabel(src)}</span>
                    </label>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] text-slate-500 mb-1">{m.tasks.venueYear}</label>
                  <input
                    type="number"
                    min={1900}
                    max={2100}
                    step={1}
                    value={venueYear}
                    onChange={(e) => setVenueYear(Number(e.target.value))}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-slate-500 mb-1">{m.tasks.venueLimit}</label>
                  <input
                    type="number"
                    min={1}
                    max={200}
                    step={1}
                    value={venueLimit}
                    onChange={(e) => setVenueLimit(Number(e.target.value))}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums"
                  />
                </div>
              </div>

              <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={venueDryRun}
                  onChange={(e) => setVenueDryRun(e.target.checked)}
                  className="rounded border-slate-300 text-violet-600"
                />
                {m.tasks.venueDryRun}
              </label>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting === 'venue_sync' || venueSources.length === 0}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-violet-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-violet-500 disabled:opacity-50"
          >
            {submitting === 'venue_sync' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            {venueDryRun ? m.tasks.venueBtnDry : m.tasks.venueBtnRun}
          </button>
        </form>

        {/* Summarize */}
        <form onSubmit={handleSummarize} className="pc-card p-5 flex flex-col justify-between space-y-4">
          <div>
            <div className="flex items-center gap-2.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-emerald-50 dark:bg-emerald-950/70 text-emerald-600 dark:text-emerald-400">
                <Sparkles className="h-4 w-4" />
              </span>
              {m.tasks.summarizeTitle}
            </div>
            <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">{m.tasks.summarizeDesc}</p>
            <div className="mt-4 flex flex-wrap items-end gap-4">
              <div className="w-32">
                <label className="block text-[11px] text-slate-500 mb-1">{m.tasks.summarizeLimit}</label>
                <input
                  type="number"
                  min={1}
                  max={500}
                  value={sumLimit}
                  onChange={(e) => setSumLimit(Number(e.target.value))}
                  className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums"
                />
              </div>
              <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300 pb-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={sumRetryFailed}
                  onChange={(e) => setSumRetryFailed(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600"
                />
                {m.tasks.summarizeRetryFailed}
              </label>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting === 'summarize'}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            {submitting === 'summarize' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            {m.tasks.summarizeBtn}
          </button>
        </form>

        {/* Embeddings */}
        <form onSubmit={handleIndexEmbeddings} className="pc-card p-5 flex flex-col justify-between space-y-4">
          <div>
            <div className="flex items-center gap-2.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-cyan-50 dark:bg-cyan-950/70 text-cyan-600 dark:text-cyan-400">
                <Cpu className="h-4 w-4" />
              </span>
              {m.tasks.embedTitle}
            </div>
            <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">{m.tasks.embedDesc}</p>
            <div className="mt-4 w-36">
              <label className="block text-[11px] text-slate-500 mb-1">{m.tasks.embedLimit}</label>
              <input
                type="number"
                min={1}
                max={5000}
                value={embLimit}
                onChange={(e) => setEmbLimit(Number(e.target.value))}
                className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums"
              />
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting === 'index_embeddings'}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-cyan-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            {submitting === 'index_embeddings' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
            {m.tasks.embedBtn}
          </button>
        </form>

        {/* Cloud Sync */}
        <section className="pc-card p-5 flex flex-col justify-between space-y-4">
          <div>
            <h2 className="flex items-center gap-2.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-sky-50 dark:bg-sky-950/70 text-sky-600 dark:text-sky-400">
                <CloudDownload className="h-4 w-4" aria-hidden="true" />
              </span>
              {m.tasks.syncCloudTitle}
            </h2>
            <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">{m.tasks.syncCloudDesc}</p>
          </div>
          <button
            type="button"
            disabled={syncingCloud}
            onClick={() => void triggerTask('sync_cloud', '/api/tasks/sync-cloud', {})}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
          >
            {syncingCloud && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
            {syncingCloud ? m.tasks.syncCloudRunning : m.tasks.syncCloudBtn}
          </button>
        </section>
      </div>

      {/* Live Queue */}
      <section className="mb-6 pc-card p-5">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <Clock className="h-4 w-4 text-indigo-500 dark:text-cyan-400" />
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{m.tasks.queueTitle}</h3>
            {hasActive && (
              <span className="inline-flex items-center gap-1 text-[11px] text-sky-600 dark:text-sky-400">
                <Loader2 className="h-3 w-3 animate-spin" />
                {m.tasks.pollingBadge}
              </span>
            )}
          </div>
        </div>

        {loading && !data ? (
          <div className="py-8 text-center text-xs text-slate-400">{m.tasks.loadingQueue}</div>
        ) : !data || data.tasks.length === 0 ? (
          <EmptyState icon={Clock} title={m.tasks.emptyQueueTitle} description={m.tasks.emptyQueueDesc} />
        ) : (
          <div className="space-y-3">
            {data.tasks.map((task) => {
              const preview = Array.isArray(task.result?.preview)
                ? (task.result?.preview as Array<Record<string, unknown>>)
                : [];
              const sourceCounts =
                task.result?.source_counts &&
                typeof task.result.source_counts === 'object' &&
                !Array.isArray(task.result.source_counts)
                  ? (task.result.source_counts as Record<string, unknown>)
                  : null;
              const failedSources = Array.isArray(task.result?.failed_sources)
                ? task.result.failed_sources.map((item) => String(item))
                : [];
              return (
                <div
                  key={task.task_id}
                  className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-slate-50/75 dark:bg-slate-950/45 p-4 space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-mono text-slate-400">{task.task_id}</span>
                      <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                        {taskTypeLabel(task.task_type)}
                      </span>
                      {task.dry_run && (
                        <span className="rounded bg-amber-100 dark:bg-amber-950/60 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 dark:text-amber-300">
                          {m.tasks.dryRunBadge}
                        </span>
                      )}
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] ${
                          TASK_STATUS_BADGE[task.status] ?? TASK_STATUS_BADGE.queued
                        }`}
                      >
                        {(task.status === 'queued' || task.status === 'running') && (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        )}
                        {taskStatusLabel(task.status)}
                      </span>
                    </div>
                    <span className="text-[11px] text-slate-500 tabular-nums">
                      {t(m.tasks.createdAtLabel, { time: formatDateTime(task.created_at) })}
                    </span>
                  </div>

                  {(task.error_code || task.error) && (
                    <div
                      className={`rounded-xl border px-3 py-2 text-xs ${
                        task.status === 'partial'
                          ? 'bg-amber-50 dark:bg-amber-950/50 border-amber-200 dark:border-amber-800 text-amber-800 dark:text-amber-200'
                          : 'bg-rose-50 dark:bg-rose-950/50 border-rose-200 dark:border-rose-800 text-rose-700 dark:text-rose-300'
                      }`}
                    >
                      {translateError({
                        error_code: task.error_code,
                        error_params: task.error_params,
                        detail: task.error,
                      })}
                    </div>
                  )}

                  <div className="rounded-xl bg-slate-900 text-slate-200 p-3 font-mono text-[11px] leading-relaxed max-h-36 overflow-y-auto">
                    {task.logs.map((line, index) => (
                      <div key={index}>{line}</div>
                    ))}
                  </div>

                  {task.result && (
                    <div className="flex flex-wrap gap-2 text-xs text-slate-600 dark:text-slate-300 pt-1">
                      {Object.entries(task.result)
                        .filter(
                          ([key, value]) =>
                            !HIDDEN_RESULT_KEYS.has(key) &&
                            value !== null &&
                            value !== undefined &&
                            typeof value !== 'object',
                        )
                        .map(([key, value]) => (
                          <span
                            key={key}
                            className="rounded-lg bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 px-2 py-0.5 tabular-nums"
                          >
                            {resultLabel(key)}: {typeof value === 'number' ? formatNumber(value) : String(value)}
                          </span>
                        ))}
                      {sourceCounts &&
                        Object.entries(sourceCounts).map(([src, count]) => {
                          const meta = getSourceMeta(src, m.common.unknownSource);
                          return (
                            <span
                              key={`source-${src}`}
                              className={`inline-flex items-center rounded-lg border px-2 py-0.5 tabular-nums ${meta.badgeClass}`}
                            >
                              {meta.label}: {t(m.tasks.sourceCountUnit, { count: formatNumber(Number(count)) })}
                            </span>
                          );
                        })}
                      {failedSources.length > 0 && (
                        <span className="rounded-lg border border-rose-200 bg-rose-50 px-2 py-0.5 text-rose-700 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-300">
                          {m.tasks.failedSourcesLabel} {failedSources.map((src) => sourceLabel(src)).join(listSeparator)}
                        </span>
                      )}
                    </div>
                  )}

                  {preview.length > 0 && (
                    <details className="pt-1">
                      <summary className="cursor-pointer text-xs font-medium text-indigo-600 dark:text-cyan-400">
                        {t(m.tasks.previewToggle, { count: formatNumber(preview.length) })}
                      </summary>
                      <div className="mt-2 overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
                        <table className="w-full text-xs text-left">
                          <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-500">
                            <tr>
                              <th className="px-3 py-1.5 font-medium">{m.tasks.colTitle}</th>
                              <th className="px-3 py-1.5 font-medium">{m.tasks.colTopic}</th>
                              <th className="px-3 py-1.5 font-medium text-right">{m.tasks.colScore}</th>
                              <th className="px-3 py-1.5 font-medium text-right">{m.tasks.colDate}</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                            {preview.map((item, idx) => (
                              <tr key={idx}>
                                <td className="px-3 py-1.5 text-slate-800 dark:text-slate-200">
                                  <span>{String(item.title ?? '')}</span>
                                  {Boolean(item.venue) && (
                                    <span className="ml-2 inline-flex rounded bg-amber-50 dark:bg-amber-950/60 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-300">
                                      {String(item.venue)}
                                    </span>
                                  )}
                                </td>
                                <td className="px-3 py-1.5 text-slate-500">
                                  {topicLabel(item.category ? String(item.category) : null, topics)}
                                </td>
                                <td className="px-3 py-1.5 text-right tabular-nums">
                                  {item.score !== null && item.score !== undefined ? Number(item.score).toFixed(1) : '-'}
                                </td>
                                <td className="px-3 py-1.5 text-right tabular-nums text-slate-500">
                                  {item.published_date ? formatDate(String(item.published_date)) : '-'}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </details>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Historical Ingestion Runs */}
      <section className="pc-card p-5">
        <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100 mb-3">{m.tasks.historyTitle}</h3>
        {!data || data.ingestion_runs.length === 0 ? (
          <p className="text-xs text-slate-400 py-4">{m.tasks.historyEmpty}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400">
                <tr>
                  <th className="py-2 pr-3 font-medium">{m.tasks.colId}</th>
                  <th className="py-2 pr-3 font-medium">{m.tasks.colTask}</th>
                  <th className="py-2 pr-3 font-medium">{m.tasks.colStatus}</th>
                  <th className="py-2 pr-3 font-medium">{m.tasks.colWindow}</th>
                  <th className="py-2 pr-3 font-medium text-right">{m.tasks.colMetrics}</th>
                  <th className="py-2 font-medium text-right">{m.tasks.colFinishedAt}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {data.ingestion_runs.map((run) => (
                  <tr key={run.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
                    <td className="py-2 pr-3 font-mono text-slate-400">#{run.id}</td>
                    <td className="py-2 pr-3 font-medium text-slate-800 dark:text-slate-200">
                      {taskTypeLabel(run.task)}{' '}
                      <span className="text-slate-400 font-normal">({formatSources(run.source)})</span>
                    </td>
                    <td className="py-2 pr-3">
                      <span
                        className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] ${
                          TASK_STATUS_BADGE[run.status] ?? TASK_STATUS_BADGE.queued
                        }`}
                      >
                        {taskStatusLabel(run.status)}
                      </span>
                    </td>
                    <td className="py-2 pr-3 tabular-nums text-slate-500">
                      {run.window_start || '-'} ~ {run.window_end || '-'}
                    </td>
                    <td className="py-2 pr-3 text-right tabular-nums">
                      {formatNumber(run.fetched_count)} / {formatNumber(run.inserted_count)} /{' '}
                      {formatNumber(run.duplicate_count)} / {formatNumber(run.pdf_download_count)}
                    </td>
                    <td className="py-2 text-right tabular-nums text-slate-500">
                      {formatDateTime(run.finished_at ?? run.started_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
