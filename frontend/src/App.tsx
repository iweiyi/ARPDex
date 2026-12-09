import { useCallback, useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { apiGet } from './api/client';
import { Layout } from './components/Layout';
import { useI18n } from './i18n';
import { OverviewPage } from './pages/OverviewPage';
import { PapersPage } from './pages/PapersPage';
import { SettingsPage } from './pages/SettingsPage';
import { TasksPage } from './pages/TasksPage';
import { TrendsPage } from './pages/TrendsPage';
import type { CapabilitiesResponse, NavTab, TopicConfig } from './types/api';

const VALID_TABS: NavTab[] = ['overview', 'papers', 'tasks', 'trends', 'settings'];
const THEME_STORAGE_KEY = 'arpdex-theme';
const LEGACY_THEME_STORAGE_KEY = 'paper-intel-theme';

function parseHashTab(): NavTab {
  const hash = window.location.hash.replace(/^#/, '') as NavTab;
  return VALID_TABS.includes(hash) ? hash : 'overview';
}

function isTabAllowed(tab: NavTab, capabilities: CapabilitiesResponse | null): boolean {
  if (tab === 'tasks') {
    return !(capabilities?.read_only || capabilities?.features.tasks === false);
  }
  if (tab === 'settings') {
    return !(capabilities?.read_only || capabilities?.features.settings === false);
  }
  return true;
}

export function App() {
  const { m, applyBackendDefaultLanguage } = useI18n();
  const [activeTab, setActiveTab] = useState<NavTab>(parseHashTab);
  const [backendStatus, setBackendStatus] = useState<'checking' | 'online' | 'unavailable'>('checking');
  const [capabilities, setCapabilities] = useState<CapabilitiesResponse | null>(null);
  const [capabilitiesLoaded, setCapabilitiesLoaded] = useState(false);
  const [topics, setTopics] = useState<Record<string, TopicConfig>>({});
  const [pendingQuery, setPendingQuery] = useState<string>('');
  const [darkMode, setDarkMode] = useState<boolean>(() => {
    try {
      const stored =
        window.localStorage.getItem(THEME_STORAGE_KEY) ??
        window.localStorage.getItem(LEGACY_THEME_STORAGE_KEY);
      return stored === 'dark';
    } catch {
      return false;
    }
  });

  useEffect(() => {
    document.documentElement.classList.toggle('dark', darkMode);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, darkMode ? 'dark' : 'light');
    } catch {
      // ignore storage errors
    }
  }, [darkMode]);

  useEffect(() => {
    const onHashChange = () => {
      const parsed = parseHashTab();
      if (capabilitiesLoaded && !isTabAllowed(parsed, capabilities)) {
        setActiveTab('overview');
        if (window.location.hash !== '#overview') {
          window.location.hash = 'overview';
        }
        return;
      }
      setActiveTab(parsed);
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, [capabilities, capabilitiesLoaded]);

  useEffect(() => {
    if (capabilitiesLoaded && !isTabAllowed(activeTab, capabilities)) {
      setActiveTab('overview');
      if (window.location.hash !== '#overview') {
        window.location.hash = 'overview';
      }
    }
  }, [capabilities, capabilitiesLoaded, activeTab]);

  const navigate = useCallback(
    (tab: NavTab) => {
      const target = isTabAllowed(tab, capabilities) ? tab : 'overview';
      setActiveTab(target);
      if (window.location.hash !== `#${target}`) {
        window.location.hash = target;
      }
    },
    [capabilities],
  );

  const fetchCapabilities = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const res = await apiGet<CapabilitiesResponse>('/api/capabilities', undefined, signal);
        setCapabilities(res);
        applyBackendDefaultLanguage(res.default_language);
        setCapabilitiesLoaded(true);
      } catch {
        if (!signal?.aborted) {
          setCapabilitiesLoaded(true);
        }
      }
    },
    [applyBackendDefaultLanguage],
  );

  useEffect(() => {
    const controller = new AbortController();

    const checkHealth = () => {
      void fetch('/api/health', { signal: controller.signal })
        .then((res) => setBackendStatus(res.ok ? 'online' : 'unavailable'))
        .catch(() => {
          if (!controller.signal.aborted) setBackendStatus('unavailable');
        });
    };

    checkHealth();
    void fetchCapabilities(controller.signal);

    void apiGet<{ topics: Record<string, TopicConfig> }>('/api/config/topics', undefined, controller.signal)
      .then((res) => setTopics(res.topics))
      .catch(() => {
        // ignore initial topic load errors; health indicator surfaces offline backend
      });

    const interval = window.setInterval(checkHealth, 30000);
    return () => {
      controller.abort();
      window.clearInterval(interval);
    };
  }, [fetchCapabilities]);

  const handleSearchRedirect = useCallback(
    (query: string) => {
      if (query) {
        setPendingQuery(query);
      }
      navigate('papers');
    },
    [navigate],
  );

  const handleConsumeQuery = useCallback(() => {
    setPendingQuery('');
  }, []);

  const waitingRestrictedTab = !capabilitiesLoaded && (activeTab === 'tasks' || activeTab === 'settings');

  return (
    <Layout
      activeTab={activeTab}
      onTabChange={navigate}
      backendStatus={backendStatus}
      capabilities={capabilities}
      capabilitiesLoading={!capabilitiesLoaded}
      darkMode={darkMode}
      onToggleDark={() => setDarkMode((prev) => !prev)}
      onQuickSearch={handleSearchRedirect}
    >
      {waitingRestrictedTab ? (
        <div className="flex items-center justify-center py-24 gap-2 text-sm text-slate-500 dark:text-slate-400">
          <Loader2 className="h-4 w-4 animate-spin text-indigo-500" />
          <span>{m.app.checkingPermissions}</span>
        </div>
      ) : (
        <>
          {activeTab === 'overview' && (
            <OverviewPage
              onNavigate={navigate}
              capabilities={capabilities}
              capabilitiesLoading={!capabilitiesLoaded}
            />
          )}
          {activeTab === 'papers' && (
            <PapersPage
              topics={topics}
              initialQuery={pendingQuery}
              onConsumeInitialQuery={handleConsumeQuery}
              capabilities={capabilities}
            />
          )}
          {activeTab === 'tasks' && capabilitiesLoaded && isTabAllowed('tasks', capabilities) && (
            <TasksPage topics={topics} capabilities={capabilities} />
          )}
          {activeTab === 'trends' && (
            <TrendsPage
              topics={topics}
              onSearchKeyword={handleSearchRedirect}
              capabilities={capabilities}
            />
          )}
          {activeTab === 'settings' && capabilitiesLoaded && isTabAllowed('settings', capabilities) && (
            <SettingsPage
              onConfigUpdated={setTopics}
              onCapabilitiesRefresh={() => void fetchCapabilities()}
            />
          )}
        </>
      )}
    </Layout>
  );
}
