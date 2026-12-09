import { useCallback, useEffect, useState, type FormEvent } from 'react';
import {
  Check,
  Cpu,
  FolderOpen,
  Globe,
  KeyRound,
  Layers,
  Loader2,
  Plug,
  Plus,
  RefreshCw,
  Save,
  Sliders,
  X,
} from 'lucide-react';
import { apiGet, apiPatch } from '../api/client';
import { PageHeader } from '../components/Layout';
import { LANGUAGE_OPTIONS, useI18n, type LanguageCode } from '../i18n';
import type {
  Edition,
  MaskedConfigResponse,
  ModelRoutes,
  ProviderName,
  ScreeningSettings,
  TaskKey,
  TopicConfig,
  UnpricedBudgetPolicy,
} from '../types/api';

interface SettingsPageProps {
  onConfigUpdated: (topics: Record<string, TopicConfig>) => void;
  onCapabilitiesRefresh?: () => void;
}

const CRED_LABELS: Record<keyof MaskedConfigResponse['credentials_status'], string> = {
  deepseek_api_key: 'DEEPSEEK_API_KEY',
  gemini_api_key: 'GEMINI_API_KEY',
  openalex_email: 'OPENALEX_EMAIL',
  openalex_api_key: 'OPENALEX_API_KEY',
  s2_api_key: 'S2_API_KEY',
};

const ACADEMIC_CRED_KEYS = ['openalex_email', 'openalex_api_key', 's2_api_key'] as const;

function credBadgeClass(configured: boolean): string {
  return configured
    ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800'
    : 'bg-slate-100 text-slate-500 border-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:border-slate-700';
}

const EDITION_BADGE_CLASSES: Record<Edition, string> = {
  private:
    'bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-800',
  opensource:
    'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800',
  showcase: 'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800',
};

function TagListEditor({
  label,
  values,
  placeholder,
  addLabel,
  onChange,
}: {
  label: string;
  values: string[];
  placeholder: string;
  addLabel: string;
  onChange: (next: string[]) => void;
}) {
  const [draft, setDraft] = useState('');

  const addItem = () => {
    const cleaned = draft.trim();
    if (!cleaned) return;
    if (!values.includes(cleaned)) {
      onChange([...values, cleaned]);
    }
    setDraft('');
  };

  return (
    <div>
      <label className="block text-[11px] font-medium text-slate-500 mb-1.5">{label}</label>
      <div className="flex flex-wrap gap-1.5 mb-2">
        {values.map((item) => (
          <span
            key={item}
            className="inline-flex items-center gap-1 rounded-lg bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 px-2 py-0.5 text-xs text-slate-700 dark:text-slate-300"
          >
            {item}
            <button
              type="button"
              onClick={() => onChange(values.filter((v) => v !== item))}
              className="text-slate-400 hover:text-rose-500"
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
      </div>
      <div className="flex gap-2">
        <input
          type="text"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              addItem();
            }
          }}
          placeholder={placeholder}
          className="flex-1 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs"
        />
        <button
          type="button"
          onClick={addItem}
          className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs hover:bg-slate-50 dark:hover:bg-slate-800"
        >
          <Plus className="h-3.5 w-3.5" />
          {addLabel}
        </button>
      </div>
    </div>
  );
}

export function SettingsPage({ onConfigUpdated, onCapabilitiesRefresh }: SettingsPageProps) {
  const { m, t, formatNumber, formatBytes, topicLabel, translateError } = useI18n();

  const [config, setConfig] = useState<MaskedConfigResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const [screening, setScreening] = useState<ScreeningSettings>({
    min_score: 60,
    deep_summary_min_score: 70,
    daily_max_summaries: 25,
  });
  const [dailyMaxSummariesInput, setDailyMaxSummariesInput] = useState('25');
  const [dailyBudgetInput, setDailyBudgetInput] = useState('2');
  const [maxCallsPerRunInput, setMaxCallsPerRunInput] = useState('');
  const [unpricedPolicyInput, setUnpricedPolicyInput] = useState<UnpricedBudgetPolicy>('allow_untracked');
  const [defaultLanguageInput, setDefaultLanguageInput] = useState<LanguageCode | ''>('');
  const [routes, setRoutes] = useState<ModelRoutes | null>(null);
  const [topicsDraft, setTopicsDraft] = useState<Record<string, TopicConfig>>({});
  const [activeTopicKey, setActiveTopicKey] = useState<string>('');

  const applyConfig = useCallback(
    (res: MaskedConfigResponse) => {
      setConfig(res);
      setScreening(res.screening);
      setDailyMaxSummariesInput(
        res.screening.daily_max_summaries === null || res.screening.daily_max_summaries === undefined
          ? ''
          : String(res.screening.daily_max_summaries),
      );
      setDailyBudgetInput(
        res.budget?.daily_usd_limit === null || res.budget?.daily_usd_limit === undefined
          ? ''
          : String(res.budget.daily_usd_limit),
      );
      setMaxCallsPerRunInput(
        res.budget?.max_calls_per_run === null || res.budget?.max_calls_per_run === undefined
          ? ''
          : String(res.budget.max_calls_per_run),
      );
      setUnpricedPolicyInput(res.budget?.unpriced_policy ?? 'allow_untracked');
      setDefaultLanguageInput(res.default_language ?? '');
      setRoutes(res.model_routes);
      setTopicsDraft(res.topics);
      setActiveTopicKey((prev) => (prev && res.topics[prev] ? prev : Object.keys(res.topics)[0] ?? ''));
      onConfigUpdated(res.topics);
    },
    [onConfigUpdated],
  );

  const loadConfig = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setMessage(null);
      try {
        const res = await apiGet<MaskedConfigResponse>('/api/config', undefined, signal);
        applyConfig(res);
      } catch (err) {
        if (!signal?.aborted) {
          setMessage({ kind: 'err', text: translateError(err, m.settings.loadError) });
        }
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [applyConfig, m.settings.loadError, translateError],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadConfig(controller.signal);
    return () => controller.abort();
  }, [loadConfig]);

  const handleSaveConfig = async (event: FormEvent) => {
    event.preventDefault();
    if (!routes || saving) return;

    if (
      !Number.isFinite(screening.min_score) ||
      !Number.isFinite(screening.deep_summary_min_score) ||
      screening.min_score < 0 ||
      screening.min_score > 100 ||
      screening.deep_summary_min_score < 0 ||
      screening.deep_summary_min_score > 100
    ) {
      setMessage({ kind: 'err', text: m.settings.errScoreRange });
      return;
    }

    if (screening.deep_summary_min_score < screening.min_score) {
      setMessage({ kind: 'err', text: m.settings.errScoreOrder });
      return;
    }

    const trimmedMaxSummaries = dailyMaxSummariesInput.trim();
    let parsedDailyMaxSummaries: number | null = null;
    if (trimmedMaxSummaries !== '') {
      const numeric = Number(trimmedMaxSummaries);
      if (!Number.isInteger(numeric) || numeric < 0) {
        setMessage({ kind: 'err', text: m.settings.errMaxSummaries });
        return;
      }
      parsedDailyMaxSummaries = numeric;
    }

    const trimmedBudget = dailyBudgetInput.trim();
    let parsedDailyBudgetLimit: number | null = null;
    if (trimmedBudget !== '') {
      const numeric = Number(trimmedBudget);
      if (!Number.isFinite(numeric) || numeric <= 0) {
        setMessage({ kind: 'err', text: m.settings.errDailyBudget });
        return;
      }
      parsedDailyBudgetLimit = numeric;
    }

    const trimmedMaxCalls = maxCallsPerRunInput.trim();
    let parsedMaxCallsPerRun: number | null = null;
    if (trimmedMaxCalls !== '') {
      const numeric = Number(trimmedMaxCalls);
      if (!Number.isInteger(numeric) || numeric < 0) {
        setMessage({ kind: 'err', text: m.settings.errMaxCallsPerRun });
        return;
      }
      parsedMaxCallsPerRun = numeric;
    }

    for (const taskKey of ['screen', 'deep_summary', 'trend_report'] as TaskKey[]) {
      if (!routes[taskKey].provider.trim() || !routes[taskKey].model.trim()) {
        setMessage({ kind: 'err', text: t(m.settings.errRouteEmpty, { task: m.settings.taskLabels[taskKey] }) });
        return;
      }
    }

    setSaving(true);
    setMessage(null);
    try {
      const updated = await apiPatch<MaskedConfigResponse>('/api/config/topics', {
        screening: {
          min_score: screening.min_score,
          deep_summary_min_score: screening.deep_summary_min_score,
          daily_max_summaries: parsedDailyMaxSummaries,
        },
        budget: {
          daily_usd_limit: parsedDailyBudgetLimit,
          max_calls_per_run: parsedMaxCallsPerRun,
          unpriced_policy: unpricedPolicyInput,
        },
        default_language: defaultLanguageInput || null,
        model_routes: {
          screen: {
            provider: routes.screen.provider.trim(),
            model: routes.screen.model.trim(),
          },
          deep_summary: {
            provider: routes.deep_summary.provider.trim(),
            model: routes.deep_summary.model.trim(),
          },
          trend_report: {
            provider: routes.trend_report.provider.trim(),
            model: routes.trend_report.model.trim(),
          },
        },
        topics: topicsDraft,
      });
      applyConfig(updated);
      onCapabilitiesRefresh?.();
      setMessage({ kind: 'ok', text: m.settings.saveSuccess });
    } catch (err) {
      setMessage({ kind: 'err', text: translateError(err, m.settings.saveFailed) });
    } finally {
      setSaving(false);
    }
  };

  const activeTopic = activeTopicKey ? topicsDraft[activeTopicKey] : undefined;

  const updateActiveTopic = (patch: Partial<TopicConfig>) => {
    if (!activeTopicKey || !activeTopic) return;
    setTopicsDraft({
      ...topicsDraft,
      [activeTopicKey]: { ...activeTopic, ...patch },
    });
  };

  const configuredLanguageLabel = config?.default_language
    ? (LANGUAGE_OPTIONS.find((item) => item.code === config.default_language)?.label ?? config.default_language)
    : m.settings.defaultLanguageAuto;

  return (
    <div>
      <PageHeader
        title={m.settings.title}
        subtitle={m.settings.subtitle}
        actions={
          <button
            type="button"
            onClick={() => void loadConfig()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3.5 py-2 text-xs font-medium text-slate-700 dark:text-slate-200 shadow-2xs hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            {m.settings.reloadBtn}
          </button>
        }
      />

      {message && (
        <div
          className={`mb-5 rounded-xl border px-4 py-3 text-xs flex items-center gap-2 ${
            message.kind === 'ok'
              ? 'bg-emerald-50 border-emerald-200 text-emerald-800 dark:bg-emerald-950/40 dark:border-emerald-800 dark:text-emerald-200'
              : 'bg-rose-50 border-rose-200 text-rose-800 dark:bg-rose-950/40 dark:border-rose-800 dark:text-rose-200'
          }`}
        >
          {message.kind === 'ok' && <Check className="h-4 w-4 shrink-0" />}
          <span>{message.text}</span>
        </div>
      )}

      {loading && !config ? (
        <div className="flex items-center justify-center py-20 gap-2 text-sm text-slate-500">
          <Loader2 className="h-4 w-4 animate-spin text-indigo-500" />
          <span>{m.settings.loading}</span>
        </div>
      ) : config && routes ? (
        <div className="space-y-6">
          {/* Runtime Edition & Integrations */}
          <section className="pc-card p-5">
            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <Layers className="h-4 w-4 text-indigo-500 dark:text-cyan-400" />
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                    {m.settings.editionSectionTitle}
                  </h3>
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                      EDITION_BADGE_CLASSES[config.edition]
                    }`}
                  >
                    {m.settings.editionLabels[config.edition]}
                  </span>
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400">{m.settings.editionDescs[config.edition]}</p>
              </div>

              <div className="flex flex-wrap items-center gap-2.5 text-xs">
                <div className="inline-flex items-center gap-2 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/50 px-3 py-1.5">
                  <Plug className="h-3.5 w-3.5 text-slate-400" />
                  <span className="text-slate-600 dark:text-slate-300">{m.settings.obsidianIntegration}</span>
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                      config.integrations.obsidian_enabled
                        ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800'
                        : 'bg-slate-100 text-slate-500 border-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:border-slate-700'
                    }`}
                  >
                    {config.integrations.obsidian_enabled ? m.common.enabled : m.common.disabled}
                  </span>
                </div>

                <div className="inline-flex items-center gap-2 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/50 px-3 py-1.5">
                  <Plug className="h-3.5 w-3.5 text-slate-400" />
                  <span className="text-slate-600 dark:text-slate-300">{m.settings.driveIntegration}</span>
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                      config.integrations.drive_enabled
                        ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800'
                        : 'bg-slate-100 text-slate-500 border-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:border-slate-700'
                    }`}
                  >
                    {config.integrations.drive_enabled ? m.common.enabled : m.common.disabled}
                  </span>
                </div>
              </div>
            </div>

            <div className="mt-3 pt-3 border-t border-slate-100 dark:border-slate-800 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-slate-500 dark:text-slate-400">{m.settings.availableProvidersLabel}</span>
                {config.available_providers.length > 0 ? (
                  config.available_providers.map((item) => (
                    <span
                      key={item}
                      className="rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 font-mono text-[11px] text-indigo-700 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-300"
                    >
                      {item}
                    </span>
                  ))
                ) : (
                  <span className="text-slate-400">{m.settings.noAvailableProviders}</span>
                )}
              </div>
              <div className="flex items-center gap-1.5 text-slate-500 dark:text-slate-400">
                <Globe className="h-3.5 w-3.5 text-indigo-500 dark:text-cyan-400" />
                <span>{m.settings.effectiveDefaultLanguageLabel}</span>
                <span className="font-medium text-slate-800 dark:text-slate-200">{configuredLanguageLabel}</span>
              </div>
            </div>
          </section>

          {/* Paths & Credentials */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            <section className="lg:col-span-7 pc-card p-5">
              <div className="flex items-center gap-2 mb-4">
                <FolderOpen className="h-4 w-4 text-indigo-500 dark:text-cyan-400" />
                <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{m.settings.storageTitle}</h3>
              </div>
              <div className="space-y-3">
                {(
                  [
                    [m.settings.pathObsidian, config.paths.obsidian_dir],
                    [m.settings.pathGdrive, config.paths.gdrive_dir],
                    [m.settings.pathSqlite, config.paths.sqlite_path],
                    ...(config.paths.topics_file ? [[m.settings.pathTopics, config.paths.topics_file] as const] : []),
                  ] as const
                ).map(([label, status]) => (
                  <div
                    key={label}
                    className="rounded-xl border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/45 px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-slate-800 dark:text-slate-200">{label}</div>
                      <div className="text-[11px] font-mono text-slate-500 truncate" title={status.path}>
                        {status.path}
                      </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0 text-[11px]">
                      {status.size_bytes !== undefined && status.size_bytes !== null && (
                        <span className="text-slate-500 tabular-nums">{formatBytes(status.size_bytes)}</span>
                      )}
                      <span
                        className={`rounded-full px-2 py-0.5 border ${
                          status.exists
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800'
                            : 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800'
                        }`}
                      >
                        {status.exists ? m.common.ready : m.common.createdOnFirstExport}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 border ${
                          status.writable
                            ? 'bg-slate-100 text-slate-700 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700'
                            : 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800'
                        }`}
                      >
                        {status.writable ? m.common.writable : m.common.readOnly}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
              <div className="mt-3 text-[11px] text-slate-500">
                {m.settings.embeddingModelLabel} <span className="font-mono">{config.embedding_model}</span>
                {config.embedding_device && (
                  <span className="ml-2">
                    {m.settings.embeddingDeviceLabel} <span className="font-mono">{config.embedding_device}</span>
                  </span>
                )}
              </div>
            </section>

            <section className="lg:col-span-5 pc-card p-5">
              <div className="flex items-center gap-2 mb-4">
                <KeyRound className="h-4 w-4 text-amber-500" />
                <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{m.settings.credsTitle}</h3>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">{m.settings.credsDesc}</p>
              {config.provider_credentials_status !== undefined ? (
                <div className="space-y-4">
                  <div>
                    <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400 mb-2">
                      {m.settings.providerCredsHeading}
                    </div>
                    {config.provider_credentials_status.length === 0 ? (
                      <div className="rounded-xl border border-dashed border-slate-200 dark:border-slate-800 px-3 py-2.5 text-xs text-slate-400">
                        {m.settings.providerCredsEmpty}
                      </div>
                    ) : (
                      <div className="space-y-2">
                        {config.provider_credentials_status.map((item) => (
                          <div
                            key={item.name}
                            className="flex items-center justify-between gap-2 rounded-xl border border-slate-200/80 dark:border-slate-800 px-3 py-2"
                          >
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-xs font-medium text-slate-800 dark:text-slate-200">
                                  {item.name}
                                </span>
                                <span className="rounded bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-600 dark:text-slate-400">
                                  {item.protocol}
                                </span>
                              </div>
                              <div className="mt-0.5 truncate text-[11px]">
                                {item.api_key_env ? (
                                  <span className="font-mono text-slate-500 dark:text-slate-400">
                                    {item.api_key_env}
                                  </span>
                                ) : (
                                  <span className="text-slate-400 dark:text-slate-500">{m.settings.noKeyRequired}</span>
                                )}
                              </div>
                            </div>
                            <span
                              className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] border ${credBadgeClass(
                                item.configured,
                              )}`}
                            >
                              {item.configured ? m.common.configured : m.common.notConfigured}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div>
                    <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400 mb-2">
                      {m.settings.academicCredsHeading}
                    </div>
                    <div className="space-y-2">
                      {ACADEMIC_CRED_KEYS.map((key) => {
                        const configured = config.credentials_status[key];
                        return (
                          <div
                            key={key}
                            className="flex items-center justify-between rounded-xl border border-slate-200/80 dark:border-slate-800 px-3 py-2"
                          >
                            <span className="text-xs font-mono text-slate-700 dark:text-slate-300">
                              {CRED_LABELS[key]}
                            </span>
                            <span
                              className={`rounded-full px-2.5 py-0.5 text-[11px] border ${credBadgeClass(configured)}`}
                            >
                              {configured ? m.common.configured : m.common.notConfigured}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="space-y-2.5">
                  {(
                    Object.entries(config.credentials_status) as [
                      keyof MaskedConfigResponse['credentials_status'],
                      boolean,
                    ][]
                  ).map(([key, configured]) => (
                    <div
                      key={key}
                      className="flex items-center justify-between rounded-xl border border-slate-200/80 dark:border-slate-800 px-3 py-2"
                    >
                      <span className="text-xs font-mono text-slate-700 dark:text-slate-300">{CRED_LABELS[key]}</span>
                      <span className={`rounded-full px-2.5 py-0.5 text-[11px] border ${credBadgeClass(configured)}`}>
                        {configured ? m.common.configured : m.common.notConfigured}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>

          {/* Editable Thresholds, Budget, Language, Model Routes & Topics */}
          <form onSubmit={handleSaveConfig} className="space-y-6">
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
              <section className="lg:col-span-5 pc-card p-5 space-y-4">
                <div className="flex items-center gap-2">
                  <Sliders className="h-4 w-4 text-indigo-500 dark:text-cyan-400" />
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                    {m.settings.thresholdsTitle}
                  </h3>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                      {m.settings.minScoreLabel}
                    </label>
                    <input
                      type="number"
                      min={0}
                      max={100}
                      step={1}
                      value={screening.min_score}
                      onChange={(e) => setScreening({ ...screening, min_score: Number(e.target.value) })}
                      className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm tabular-nums"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                      {m.settings.deepSummaryMinScoreLabel}
                    </label>
                    <input
                      type="number"
                      min={0}
                      max={100}
                      step={1}
                      value={screening.deep_summary_min_score}
                      onChange={(e) =>
                        setScreening({ ...screening, deep_summary_min_score: Number(e.target.value) })
                      }
                      className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm tabular-nums"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                      {m.settings.dailyMaxSummariesLabel}
                    </label>
                    <input
                      type="number"
                      min={0}
                      step={1}
                      value={dailyMaxSummariesInput}
                      onChange={(e) => setDailyMaxSummariesInput(e.target.value)}
                      placeholder={m.settings.dailyMaxSummariesPlaceholder}
                      className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm tabular-nums placeholder:text-slate-400"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                      {m.settings.maxCallsPerRunLabel}
                    </label>
                    <input
                      type="number"
                      min={0}
                      step={1}
                      value={maxCallsPerRunInput}
                      onChange={(e) => setMaxCallsPerRunInput(e.target.value)}
                      placeholder={m.settings.maxCallsPerRunPlaceholder}
                      className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm tabular-nums placeholder:text-slate-400"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                    {m.settings.dailyBudgetLabel}
                  </label>
                  <input
                    type="number"
                    min={0}
                    step="any"
                    value={dailyBudgetInput}
                    onChange={(e) => setDailyBudgetInput(e.target.value)}
                    placeholder={m.settings.dailyBudgetPlaceholder}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-sm tabular-nums placeholder:text-slate-400"
                  />
                  <p className="mt-1 text-[11px] text-slate-500">{m.settings.dailyBudgetHint}</p>
                </div>

                <div>
                  <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                    {m.settings.unpricedPolicyLabel}
                  </label>
                  <select
                    aria-label={m.settings.unpricedPolicyLabel}
                    value={unpricedPolicyInput}
                    onChange={(e) => setUnpricedPolicyInput(e.target.value as UnpricedBudgetPolicy)}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs text-slate-700 dark:text-slate-200"
                  >
                    <option value="allow_untracked">{m.settings.unpricedPolicyOptions.allow_untracked}</option>
                    <option value="block_when_budget_enabled">
                      {m.settings.unpricedPolicyOptions.block_when_budget_enabled}
                    </option>
                  </select>
                  <p className="mt-1 text-[11px] text-slate-500">{m.settings.unpricedPolicyHint}</p>
                </div>

                <div>
                  <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                    {m.settings.defaultLanguageLabel}
                  </label>
                  <select
                    aria-label={m.settings.defaultLanguageLabel}
                    value={defaultLanguageInput}
                    onChange={(e) => setDefaultLanguageInput(e.target.value as LanguageCode | '')}
                    className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-3 py-2 text-xs text-slate-700 dark:text-slate-200"
                  >
                    <option value="">{m.settings.defaultLanguageAuto}</option>
                    {LANGUAGE_OPTIONS.map((opt) => (
                      <option key={opt.code} value={opt.code}>
                        {opt.label} ({opt.code})
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1 text-[11px] text-slate-500">
                  <p>
                    {t(m.settings.dedupInfo, {
                      threshold: config.dedup.title_similarity_threshold,
                      minLength: formatNumber(config.dedup.fuzzy_title_min_length),
                    })}
                  </p>
                </div>
              </section>

              <section className="lg:col-span-7 pc-card p-5 space-y-4">
                <div>
                  <div className="flex items-center gap-2">
                    <Cpu className="h-4 w-4 text-indigo-500 dark:text-cyan-400" />
                    <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                      {m.settings.routesTitle}
                    </h3>
                  </div>
                  <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{m.settings.routesDesc}</p>
                </div>
                <div className="space-y-3">
                  {(['screen', 'deep_summary', 'trend_report'] as TaskKey[]).map((taskKey) => {
                    const currentProvider = routes[taskKey].provider;
                    const providerMissingFromAvailable =
                      currentProvider.trim() !== '' && !config.available_providers.includes(currentProvider);
                    return (
                      <div key={taskKey} className="grid grid-cols-1 sm:grid-cols-12 gap-2.5 items-center">
                        <span className="sm:col-span-5 text-xs font-medium text-slate-700 dark:text-slate-300">
                          {m.settings.taskLabels[taskKey]}
                        </span>
                        <select
                          aria-label={`${m.settings.taskLabels[taskKey]} provider`}
                          value={currentProvider}
                          onChange={(e) =>
                            setRoutes({
                              ...routes,
                              [taskKey]: { ...routes[taskKey], provider: e.target.value as ProviderName },
                            })
                          }
                          className="sm:col-span-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200"
                        >
                          {config.available_providers.length === 0 && !providerMissingFromAvailable && (
                            <option value="" disabled>
                              {m.settings.noProvidersOption}
                            </option>
                          )}
                          {providerMissingFromAvailable && (
                            <option value={currentProvider}>
                              {currentProvider} {m.settings.missingKeySuffix}
                            </option>
                          )}
                          {config.available_providers.map((providerName) => (
                            <option key={providerName} value={providerName}>
                              {providerName}
                            </option>
                          ))}
                        </select>
                        <input
                          type="text"
                          aria-label={`${m.settings.taskLabels[taskKey]} model`}
                          value={routes[taskKey].model}
                          onChange={(e) =>
                            setRoutes({
                              ...routes,
                              [taskKey]: { ...routes[taskKey], model: e.target.value },
                            })
                          }
                          placeholder={m.settings.modelPlaceholder}
                          className="sm:col-span-4 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-2.5 py-1.5 text-xs font-mono"
                        />
                      </div>
                    );
                  })}
                </div>
              </section>
            </div>

            {/* Research Topics Editor */}
            <section className="pc-card p-5 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-200 dark:border-slate-800 pb-3">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{m.settings.topicsTitle}</h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">{m.settings.topicsSubtitle}</p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {Object.keys(topicsDraft).map((key) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setActiveTopicKey(key)}
                      className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-colors ${
                        activeTopicKey === key
                          ? 'bg-indigo-600 text-white'
                          : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700'
                      }`}
                    >
                      {topicLabel(key, topicsDraft)}
                    </button>
                  ))}
                </div>
              </div>

              {activeTopic && (
                <div className="space-y-4">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <div>
                      <label className="block text-[11px] font-medium text-slate-500 mb-1">
                        {m.settings.topicKeyLabel}
                      </label>
                      <input
                        type="text"
                        readOnly
                        value={activeTopicKey}
                        className="w-full rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-slate-950 px-3 py-1.5 text-xs font-mono text-slate-500"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-medium text-slate-500 mb-1">
                        {m.settings.topicNameLabel}
                      </label>
                      <input
                        type="text"
                        value={activeTopic.name}
                        onChange={(e) => updateActiveTopic({ name: e.target.value })}
                        className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-3 py-1.5 text-xs"
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                    <TagListEditor
                      label={m.settings.keywordsLabel}
                      values={activeTopic.keywords}
                      placeholder={m.settings.keywordsPlaceholder}
                      addLabel={m.common.add}
                      onChange={(keywords) => updateActiveTopic({ keywords })}
                    />
                    <TagListEditor
                      label={m.settings.searchTermsLabel}
                      values={activeTopic.search_terms}
                      placeholder={m.settings.searchTermsPlaceholder}
                      addLabel={m.common.add}
                      onChange={(search_terms) => updateActiveTopic({ search_terms })}
                    />
                    <TagListEditor
                      label={m.settings.arxivCatsLabel}
                      values={activeTopic.arxiv_categories}
                      placeholder={m.settings.arxivCatsPlaceholder}
                      addLabel={m.common.add}
                      onChange={(arxiv_categories) => updateActiveTopic({ arxiv_categories })}
                    />
                    <TagListEditor
                      label={m.settings.venuesLabel}
                      values={activeTopic.venues}
                      placeholder={m.settings.venuesPlaceholder}
                      addLabel={m.common.add}
                      onChange={(venues) => updateActiveTopic({ venues })}
                    />
                  </div>
                </div>
              )}

              <div className="pt-3 border-t border-slate-200 dark:border-slate-800 flex justify-end">
                <button
                  type="submit"
                  disabled={saving}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 px-4 py-2 text-xs font-medium text-white shadow-xs disabled:opacity-50"
                >
                  {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                  {m.settings.saveBtn}
                </button>
              </div>
            </section>
          </form>
        </div>
      ) : null}
    </div>
  );
}
