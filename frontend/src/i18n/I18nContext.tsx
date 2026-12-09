import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  ApiError,
  formatBytes as formatBytesRaw,
  formatCost as formatCostRaw,
  formatDate as formatDateRaw,
  formatDateTime as formatDateTimeRaw,
  formatFullDateTime as formatFullDateTimeRaw,
  formatNumber as formatNumberRaw,
  formatSourceList as formatSourceListRaw,
  sourceDisplayName as sourceDisplayNameRaw,
  topicDisplayName as topicDisplayNameRaw,
} from '../api/client';
import type { ReadStatus, SummaryStatus } from '../types/api';
import { en } from './en';
import { ja } from './ja';
import { interpolate, isLanguageCode, type LanguageCode, type Messages } from './types';
import { zhCN } from './zh-CN';
import { zhTW } from './zh-TW';

const LANGUAGE_STORAGE_KEY = 'arpdex-language';
const LEGACY_LANGUAGE_STORAGE_KEY = 'papercairn-language';

const MESSAGES_BY_LANG: Record<LanguageCode, Messages> = {
  en,
  'zh-CN': zhCN,
  'zh-TW': zhTW,
  ja,
};

function readStoredLanguage(): LanguageCode | null {
  try {
    const raw =
      window.localStorage.getItem(LANGUAGE_STORAGE_KEY) ??
      window.localStorage.getItem(LEGACY_LANGUAGE_STORAGE_KEY);
    return isLanguageCode(raw) ? raw : null;
  } catch {
    return null;
  }
}

export interface TranslatableErrorLike {
  errorCode?: string | null;
  error_code?: string | null;
  errorParams?: Record<string, unknown> | null;
  error_params?: Record<string, unknown> | null;
  detail?: string | null;
  message?: string | null;
}

interface I18nContextValue {
  language: LanguageCode;
  setLanguage: (language: LanguageCode) => void;
  applyBackendDefaultLanguage: (language: LanguageCode | null | undefined) => void;
  m: Messages;
  t: (template: string, vars?: Record<string, string | number>) => string;
  formatNumber: (value: number | null | undefined) => string;
  formatCost: (value: number | null | undefined) => string;
  formatDate: (value: string | null | undefined) => string;
  formatDateTime: (value: string | null | undefined) => string;
  formatFullDateTime: (value: string | null | undefined) => string;
  formatBytes: (bytes: number | null | undefined) => string;
  formatDuration: (durationMs: number | null | undefined) => string;
  summaryStatusLabel: (status: SummaryStatus) => string;
  readStatusLabel: (status: ReadStatus) => string;
  topicLabel: (
    category: string | null | undefined,
    topics?: Record<string, { name: string }> | Record<string, string>,
  ) => string;
  taskTypeLabel: (taskType: string) => string;
  taskStatusLabel: (status: string) => string;
  sourceLabel: (source: string | null | undefined) => string;
  formatSources: (raw: string | null | undefined) => string;
  translateError: (err: unknown, fallback?: string) => string;
}

const I18nContext = createContext<I18nContextValue | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
  const initialStored = readStoredLanguage();
  const hasManualOverrideRef = useRef<boolean>(initialStored !== null);
  const [language, setLanguageState] = useState<LanguageCode>(initialStored ?? 'en');

  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);

  const setLanguage = useCallback((next: LanguageCode) => {
    hasManualOverrideRef.current = true;
    setLanguageState(next);
    try {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, next);
    } catch {
      // ignore storage failures
    }
  }, []);

  const applyBackendDefaultLanguage = useCallback((next: LanguageCode | null | undefined) => {
    if (!hasManualOverrideRef.current && isLanguageCode(next)) {
      setLanguageState(next);
    }
  }, []);

  const value = useMemo<I18nContextValue>(() => {
    const m = MESSAGES_BY_LANG[language];
    const listSeparator = language === 'zh-CN' || language === 'zh-TW' || language === 'ja' ? '、' : ', ';
    const taskTypeLabelFn = (taskType: string) =>
      taskType in m.tasks.typeLabels
        ? m.tasks.typeLabels[taskType as keyof Messages['tasks']['typeLabels']]
        : taskType;

    const translateError = (err: unknown, fallback?: string): string => {
      let code: string | null = null;
      let params: Record<string, unknown> = {};
      let rawDetail = '';

      if (err instanceof ApiError) {
        code = err.errorCode;
        params = err.errorParams ?? {};
        rawDetail = err.message;
      } else if (typeof err === 'string') {
        rawDetail = err;
      } else if (err && typeof err === 'object') {
        const obj = err as TranslatableErrorLike;
        code = obj.errorCode ?? obj.error_code ?? null;
        const rawParams = obj.errorParams ?? obj.error_params;
        if (rawParams && typeof rawParams === 'object' && !Array.isArray(rawParams)) {
          params = rawParams;
        }
        rawDetail =
          typeof obj.detail === 'string' && obj.detail.trim()
            ? obj.detail
            : typeof obj.message === 'string' && obj.message.trim()
              ? obj.message
              : err instanceof Error
                ? err.message
                : '';
      }

      if (code && code in m.errors) {
        const base = m.errors[code as keyof Messages['errors']];

        if (Array.isArray(params.fields) && params.fields.length > 0) {
          return `${base}: ${params.fields.map((item) => String(item)).join(listSeparator)}`;
        }
        if (Array.isArray(params.missing_env_vars) && params.missing_env_vars.length > 0) {
          return `${base}: ${params.missing_env_vars.map((item) => String(item)).join(listSeparator)}`;
        }
        if (typeof params.topic === 'string' && params.topic.trim()) {
          return `${base}: ${params.topic}`;
        }

        const extras: string[] = [];
        if (typeof params.api_key_env === 'string' && params.api_key_env.trim()) {
          extras.push(params.api_key_env);
        }
        if (typeof params.provider === 'string' && params.provider.trim()) {
          extras.push(params.provider);
        }
        if (typeof params.task_type === 'string' && params.task_type.trim()) {
          extras.push(taskTypeLabelFn(params.task_type));
        }
        if (typeof params.active_task_id === 'string' && params.active_task_id.trim()) {
          extras.push(`#${params.active_task_id}`);
        }
        if (typeof params.max_calls_per_run === 'number' && Number.isFinite(params.max_calls_per_run)) {
          extras.push(formatNumberRaw(params.max_calls_per_run, language));
        }
        if (typeof params.status_code === 'number' && Number.isFinite(params.status_code)) {
          extras.push(`HTTP ${params.status_code}`);
        }
        if (typeof params.reason === 'string' && params.reason.trim()) {
          const reasonCode = params.reason.trim();
          extras.push(
            reasonCode in m.errors ? m.errors[reasonCode as keyof Messages['errors']] : reasonCode,
          );
        }

        return extras.length > 0 ? `${base} (${extras.join(' · ')})` : base;
      }

      return rawDetail.trim() || fallback || m.common.error;
    };

    return {
      language,
      setLanguage,
      applyBackendDefaultLanguage,
      m,
      t: interpolate,
      formatNumber: (v) => formatNumberRaw(v, language),
      formatCost: (v) => formatCostRaw(v, language, m.apiLogs.unknownCost),
      formatDate: (v) => formatDateRaw(v, language, m.common.unknown),
      formatDateTime: (v) => formatDateTimeRaw(v, language),
      formatFullDateTime: (v) => formatFullDateTimeRaw(v, language),
      formatBytes: (bytes) => formatBytesRaw(bytes, m.common.notCreated),
      formatDuration: (durationMs) => {
        if (durationMs === null || durationMs === undefined) return '-';
        if (durationMs < 1000) return `${durationMs} ms`;
        return `${(durationMs / 1000).toFixed(2)} s`;
      },
      summaryStatusLabel: (status) => m.summaryStatus[status],
      readStatusLabel: (status) => m.readStatus[status],
      topicLabel: (category, topics) =>
        topicDisplayNameRaw(category, topics, m.common.uncategorized, m.topics),
      taskTypeLabel: taskTypeLabelFn,
      taskStatusLabel: (status) =>
        status in m.tasks.statusLabels
          ? m.tasks.statusLabels[status as keyof Messages['tasks']['statusLabels']]
          : status,
      sourceLabel: (source) => sourceDisplayNameRaw(source, m.common.unknownSource),
      formatSources: (raw) => formatSourceListRaw(raw, listSeparator, m.common.unknownSource),
      translateError,
    };
  }, [language, setLanguage, applyBackendDefaultLanguage]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  const ctx = useContext(I18nContext);
  if (!ctx) {
    throw new Error('useI18n must be used within I18nProvider');
  }
  return ctx;
}
