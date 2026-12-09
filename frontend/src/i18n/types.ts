import type { LanguageCode } from '../types/api';
import type { en } from './en';

export type { LanguageCode };

export const SUPPORTED_LANGUAGES: readonly LanguageCode[] = ['en', 'zh-CN', 'zh-TW', 'ja'] as const;

export const LANGUAGE_OPTIONS: readonly { code: LanguageCode; label: string; shortLabel: string }[] = [
  { code: 'en', label: 'English', shortLabel: 'EN' },
  { code: 'zh-CN', label: '简体中文', shortLabel: '简' },
  { code: 'zh-TW', label: '繁體中文', shortLabel: '繁' },
  { code: 'ja', label: '日本語', shortLabel: '日' },
];

type DeepMessages<T> = {
  [K in keyof T]: T[K] extends string ? string : DeepMessages<T[K]>;
};

export type Messages = DeepMessages<typeof en>;

export function isLanguageCode(value: unknown): value is LanguageCode {
  return value === 'en' || value === 'zh-CN' || value === 'zh-TW' || value === 'ja';
}

export function interpolate(template: string, vars?: Record<string, string | number>): string {
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (_match, key: string) =>
    key in vars ? String(vars[key]) : `{${key}}`,
  );
}
