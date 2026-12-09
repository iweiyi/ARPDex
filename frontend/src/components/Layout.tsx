import { useState, type FormEvent, type ReactNode } from 'react';
import {
  Activity,
  BookOpen,
  Globe,
  LayoutDashboard,
  Moon,
  Search,
  Settings,
  SlidersHorizontal,
  Sun,
  TrendingUp,
} from 'lucide-react';
import { LANGUAGE_OPTIONS, useI18n, type LanguageCode } from '../i18n';
import type { CapabilitiesResponse, NavTab } from '../types/api';

interface LayoutProps {
  activeTab: NavTab;
  onTabChange: (tab: NavTab) => void;
  backendStatus: 'checking' | 'online' | 'unavailable';
  capabilities?: CapabilitiesResponse | null;
  capabilitiesLoading?: boolean;
  darkMode: boolean;
  onToggleDark: () => void;
  onQuickSearch: (query: string) => void;
  children: ReactNode;
}

export function Layout({
  activeTab,
  onTabChange,
  backendStatus,
  capabilities,
  capabilitiesLoading = false,
  darkMode,
  onToggleDark,
  onQuickSearch,
  children,
}: LayoutProps) {
  const { m, language, setLanguage } = useI18n();
  const [quickQuery, setQuickQuery] = useState('');

  const readOnly = Boolean(capabilities?.read_only);
  const brandName = capabilities?.brand_name || m.brand.name;

  const navItems: { id: NavTab; label: string; icon: typeof LayoutDashboard; desc: string }[] = [
    { id: 'overview', label: m.nav.overview, icon: LayoutDashboard, desc: m.nav.overviewDesc },
    { id: 'papers', label: m.nav.papers, icon: BookOpen, desc: m.nav.papersDesc },
    { id: 'tasks', label: m.nav.tasks, icon: Activity, desc: m.nav.tasksDesc },
    { id: 'trends', label: m.nav.trends, icon: TrendingUp, desc: m.nav.trendsDesc },
    { id: 'settings', label: m.nav.settings, icon: Settings, desc: m.nav.settingsDesc },
  ];

  const visibleNavItems = navItems.filter((item) => {
    if (item.id === 'tasks') {
      return !(capabilitiesLoading || readOnly || capabilities?.features.tasks === false);
    }
    if (item.id === 'settings') {
      return !(capabilitiesLoading || readOnly || capabilities?.features.settings === false);
    }
    return true;
  });

  const activeNavMeta = visibleNavItems.find((item) => item.id === activeTab) ?? visibleNavItems[0];

  const handleQuickSubmit = (event: FormEvent) => {
    event.preventDefault();
    onQuickSearch(quickQuery.trim());
    setQuickQuery('');
  };

  const statusMeta = {
    checking: { text: m.status.checking, dot: 'bg-amber-400 animate-pulse' },
    online: { text: readOnly ? m.status.showcaseOnline : m.status.online, dot: 'bg-emerald-500' },
    unavailable: { text: m.status.unavailable, dot: 'bg-rose-500' },
  }[backendStatus];

  return (
    <div className="min-h-screen flex flex-col lg:flex-row">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:flex lg:w-68 lg:flex-col lg:fixed lg:inset-y-0 border-r border-slate-200/80 dark:border-slate-800/80 bg-white/88 dark:bg-slate-900/88 backdrop-blur-xl z-30">
        <div className="px-5 py-5 border-b border-slate-200/80 dark:border-slate-800/80">
          <div className="flex items-center gap-3">
            <img
              src="/arpdex-logo.png"
              alt={brandName}
              className="h-9 w-9 rounded-xl bg-white p-0.5 object-contain shadow-xs ring-1 ring-slate-200/90 dark:ring-white/15 shrink-0"
            />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <h1 className="text-base font-bold tracking-tight bg-gradient-to-r from-indigo-600 via-blue-600 to-cyan-600 dark:from-indigo-300 dark:via-sky-300 dark:to-cyan-300 bg-clip-text text-transparent">
                  {brandName}
                </h1>
                {readOnly && (
                  <span className="rounded-full border border-sky-200 bg-sky-50 px-1.5 py-0.5 text-[10px] font-medium text-sky-700 dark:border-sky-800 dark:bg-sky-950/60 dark:text-sky-300">
                    {m.nav.showcaseBadge}
                  </span>
                )}
              </div>
              <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400 truncate">
                {readOnly ? m.brand.showcaseSubtitle : m.brand.subtitle}
              </p>
            </div>
          </div>
        </div>

        <nav className="flex-1 px-3 py-4 space-y-1 overflow-y-auto">
          {visibleNavItems.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onTabChange(item.id)}
                className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-xl text-left transition-all ${
                  active
                    ? 'bg-gradient-to-r from-indigo-50 via-blue-50/70 to-cyan-50/60 text-indigo-700 ring-1 ring-indigo-200/80 dark:from-indigo-950/70 dark:via-slate-900 dark:to-cyan-950/40 dark:text-indigo-200 dark:ring-indigo-800/70 shadow-2xs'
                    : 'text-slate-600 hover:bg-slate-100/80 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-slate-100'
                }`}
              >
                <span
                  className={`inline-flex h-8 w-8 items-center justify-center rounded-lg shrink-0 transition-colors ${
                    active
                      ? 'bg-indigo-600 text-white shadow-xs dark:bg-indigo-500'
                      : 'bg-slate-100 text-slate-500 dark:bg-slate-800/90 dark:text-slate-400'
                  }`}
                >
                  <Icon className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <div className="text-sm font-medium leading-tight">{item.label}</div>
                  <div className="text-[11px] text-slate-400 dark:text-slate-500 truncate mt-0.5">{item.desc}</div>
                </div>
              </button>
            );
          })}
        </nav>

        <div className="p-4 border-t border-slate-200/80 dark:border-slate-800/80 space-y-3">
          <form onSubmit={handleQuickSubmit}>
            <label htmlFor="sidebar-quick-search" className="sr-only">
              {m.nav.quickSearchLabel}
            </label>
            <div className="relative">
              <Search className="h-3.5 w-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                id="sidebar-quick-search"
                type="search"
                value={quickQuery}
                onChange={(e) => setQuickQuery(e.target.value)}
                placeholder={m.nav.quickSearchPlaceholder}
                className="w-full rounded-xl border border-slate-200 dark:border-slate-700/80 bg-slate-50/90 dark:bg-slate-800/70 pl-8.5 pr-3 py-2 text-xs text-slate-800 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 focus:border-indigo-500 transition-colors"
              />
            </div>
          </form>

          <div
            role="status"
            className="flex items-center justify-between gap-2 rounded-xl border border-slate-200/80 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-950/60 px-3 py-2 text-xs text-slate-600 dark:text-slate-300"
          >
            <div className="flex items-center gap-2 min-w-0">
              <span className={`h-2 w-2 rounded-full shrink-0 ${statusMeta.dot}`} />
              <span className="truncate">{statusMeta.text}</span>
            </div>
            <span className="text-[10px] font-mono text-slate-400 dark:text-slate-500 shrink-0">
              {capabilities?.edition ?? 'local'}
            </span>
          </div>
        </div>
      </aside>

      {/* Mobile Header */}
      <header className="lg:hidden sticky top-0 z-30 border-b border-slate-200/80 dark:border-slate-800/80 bg-white/90 dark:bg-slate-900/90 backdrop-blur-lg px-4 py-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <img
              src="/arpdex-logo.png"
              alt={brandName}
              className="h-7 w-7 rounded-lg bg-white p-0.5 object-contain shadow-xs ring-1 ring-slate-200/80 dark:ring-white/15 shrink-0"
            />
            <span className="font-bold text-sm tracking-tight bg-gradient-to-r from-indigo-600 to-cyan-600 dark:from-indigo-300 dark:to-cyan-300 bg-clip-text text-transparent truncate">
              {brandName}
            </span>
            {readOnly && (
              <span className="rounded-full border border-sky-200 bg-sky-50 px-1.5 py-0.5 text-[10px] font-medium text-sky-700 dark:border-sky-800 dark:bg-sky-950/60 dark:text-sky-300 shrink-0">
                {m.nav.showcaseBadge}
              </span>
            )}
            <span className={`h-2 w-2 rounded-full shrink-0 ${statusMeta.dot}`} title={statusMeta.text} />
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <div className="relative inline-flex items-center">
              <Globe className="h-3.5 w-3.5 text-slate-400 absolute left-2 pointer-events-none" />
              <select
                aria-label={m.nav.languageLabel}
                value={language}
                onChange={(e) => setLanguage(e.target.value as LanguageCode)}
                className="rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 pl-6.5 pr-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
              >
                {LANGUAGE_OPTIONS.map((opt) => (
                  <option key={opt.code} value={opt.code}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              onClick={onToggleDark}
              title={darkMode ? m.nav.switchToLight : m.nav.switchToDark}
              className="p-1.5 rounded-lg border border-slate-200/80 dark:border-slate-700/80 text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
        </div>
        <div className="mt-2.5 flex gap-1.5 overflow-x-auto pb-0.5">
          {visibleNavItems.map((item) => {
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onTabChange(item.id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap transition-colors ${
                  active
                    ? 'bg-indigo-600 text-white shadow-xs'
                    : 'bg-slate-100/90 text-slate-600 dark:bg-slate-800 dark:text-slate-300'
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>
      </header>

      {/* Main Content */}
      <div className="flex-1 lg:pl-68 flex flex-col min-w-0">
        {/* Desktop Top Utility Bar */}
        <div className="hidden lg:flex sticky top-0 z-20 items-center justify-between gap-4 border-b border-slate-200/80 dark:border-slate-800/80 bg-white/78 dark:bg-slate-950/78 backdrop-blur-md px-8 py-3">
          <div className="flex items-center gap-2.5 text-xs text-slate-500 dark:text-slate-400 min-w-0">
            <span className="font-semibold text-slate-800 dark:text-slate-200">{activeNavMeta?.label}</span>
            <span className="text-slate-300 dark:text-slate-700">/</span>
            <span className="truncate">{m.brand.tagline}</span>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            <div className="relative inline-flex items-center">
              <Globe className="h-3.5 w-3.5 text-indigo-500 dark:text-cyan-400 absolute left-2.5 pointer-events-none" />
              <select
                aria-label={m.nav.languageLabel}
                value={language}
                onChange={(e) => setLanguage(e.target.value as LanguageCode)}
                className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 pl-8 pr-3 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-200 shadow-2xs hover:border-indigo-300 dark:hover:border-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
              >
                {LANGUAGE_OPTIONS.map((opt) => (
                  <option key={opt.code} value={opt.code}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <button
              type="button"
              onClick={onToggleDark}
              title={darkMode ? m.nav.switchToLight : m.nav.switchToDark}
              className="inline-flex items-center justify-center rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-1.5 text-slate-500 hover:bg-slate-50 hover:text-slate-800 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-100 shadow-2xs transition-colors"
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
        </div>

        <main className="flex-1">
          <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8">{children}</div>
        </main>
      </div>
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between border-b border-slate-200/80 dark:border-slate-800/80 pb-4">
      <div>
        <h2 className="text-xl font-bold tracking-tight text-slate-900 dark:text-slate-100">{title}</h2>
        {subtitle && <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function EmptyState({
  icon: Icon = SlidersHorizontal,
  title,
  description,
  action,
}: {
  icon?: typeof SlidersHorizontal;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="rounded-2xl border border-dashed border-slate-300 dark:border-slate-700/80 bg-white/80 dark:bg-slate-900/70 px-6 py-12 text-center">
      <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-xl bg-slate-100 dark:bg-slate-800 text-slate-400 dark:text-slate-500">
        <Icon className="h-5 w-5" />
      </div>
      <h3 className="mt-3.5 text-sm font-semibold text-slate-900 dark:text-slate-100">{title}</h3>
      <p className="mt-1 text-xs text-slate-500 dark:text-slate-400 max-w-md mx-auto leading-relaxed">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
