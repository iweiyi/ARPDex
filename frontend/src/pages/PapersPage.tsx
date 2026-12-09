import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import {
  BookOpen,
  FileText,
  FolderCheck,
  RotateCcw,
  Search,
  ThumbsUp,
} from 'lucide-react';
import {
  DEFAULT_VENUE_SOURCES,
  READ_STATUS_BADGE,
  SUMMARY_STATUS_BADGE,
  apiGet,
  getSourceMeta,
} from '../api/client';
import { EmptyState, PageHeader } from '../components/Layout';
import { PaginationBar } from '../components/PaginationBar';
import { PaperDetailDrawer } from '../components/PaperDetailDrawer';
import { useI18n } from '../i18n';
import type { CapabilitiesResponse, PaperListResponse, ReadStatus, SummaryStatus, TopicConfig } from '../types/api';

interface PapersPageProps {
  topics: Record<string, TopicConfig>;
  initialQuery?: string;
  onConsumeInitialQuery?: () => void;
  capabilities?: CapabilitiesResponse | null;
}

export function PapersPage({ topics, initialQuery, onConsumeInitialQuery, capabilities }: PapersPageProps) {
  const {
    m,
    t,
    formatDate,
    formatNumber,
    summaryStatusLabel,
    readStatusLabel,
    topicLabel,
    sourceLabel,
    translateError,
  } = useI18n();

  const canShowObsidian = !capabilities?.read_only && (capabilities?.features.obsidian_export ?? true);
  const [searchInput, setSearchInput] = useState(initialQuery ?? '');
  const [activeQuery, setActiveQuery] = useState(initialQuery ?? '');
  const [category, setCategory] = useState('');
  const [summaryStatus, setSummaryStatus] = useState<SummaryStatus | ''>('');
  const [readStatus, setReadStatus] = useState<ReadStatus | ''>('');
  const [year, setYear] = useState('');
  const [source, setSource] = useState('');
  const [minScore, setMinScore] = useState('');
  const [sortBy, setSortBy] = useState(initialQuery ? 'relevance' : 'score');
  const [sortOrder, setSortOrder] = useState<'desc' | 'asc'>('desc');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const resultsTopRef = useRef<HTMLDivElement | null>(null);

  const [data, setData] = useState<PaperListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedPaperId, setSelectedPaperId] = useState<number | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  const sourceOptions = useMemo(() => {
    const venueDefaults = capabilities?.supported_venue_sources?.length
      ? capabilities.supported_venue_sources
      : [...DEFAULT_VENUE_SOURCES];
    const combined = [
      ...(data?.available_sources ?? []),
      ...venueDefaults,
      ...(source ? [source] : []),
    ];
    return Array.from(new Set(combined.map((item) => item.trim()).filter(Boolean)));
  }, [data?.available_sources, capabilities?.supported_venue_sources, source]);

  useEffect(() => {
    if (initialQuery !== undefined && initialQuery !== '') {
      setSearchInput(initialQuery);
      setActiveQuery(initialQuery);
      setSortBy('relevance');
      setPage(1);
      onConsumeInitialQuery?.();
    }
  }, [initialQuery, onConsumeInitialQuery]);

  const loadPapers = useCallback(
    (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      apiGet<PaperListResponse>(
        '/api/papers',
        {
          q: activeQuery || undefined,
          category: category || undefined,
          summary_status: summaryStatus || undefined,
          read_status: readStatus || undefined,
          year: year ? Number(year) : undefined,
          source: source || undefined,
          min_score: minScore !== '' ? Number(minScore) : undefined,
          sort_by: sortBy,
          sort_order: sortOrder,
          page,
          page_size: pageSize,
        },
        signal,
      )
        .then((res) => {
          if (res.total_pages > 0 && page > res.total_pages) {
            setPage(res.total_pages);
            return;
          }
          setData(res);
        })
        .catch((err) => {
          if (!signal?.aborted) {
            setError(translateError(err, m.papers.loadError));
          }
        })
        .finally(() => {
          if (!signal?.aborted) setLoading(false);
        });
    },
    [
      activeQuery,
      category,
      summaryStatus,
      readStatus,
      year,
      source,
      minScore,
      sortBy,
      sortOrder,
      page,
      pageSize,
      m.papers.loadError,
      translateError,
    ],
  );

  useEffect(() => {
    const controller = new AbortController();
    loadPapers(controller.signal);
    return () => controller.abort();
  }, [loadPapers, reloadNonce]);

  const handleSearchSubmit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = searchInput.trim();
    setActiveQuery(trimmed);
    setSortBy(trimmed ? 'relevance' : 'score');
    setPage(1);
  };

  const handleResetFilters = () => {
    setSearchInput('');
    setActiveQuery('');
    setCategory('');
    setSummaryStatus('');
    setReadStatus('');
    setYear('');
    setSource('');
    setMinScore('');
    setSortBy('score');
    setSortOrder('desc');
    setPage(1);
  };

  const applyKeywordSearch = (keyword: string) => {
    setSearchInput(keyword);
    setActiveQuery(keyword);
    setSortBy('relevance');
    setPage(1);
  };

  return (
    <div>
      <PageHeader
        title={m.papers.title}
        subtitle={m.papers.subtitle}
        actions={
          data && (
            <span className="rounded-full border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 px-3 py-1 text-xs font-medium text-slate-600 dark:text-slate-300 tabular-nums">
              {t(m.papers.matchedCount, { count: formatNumber(data.total) })}
            </span>
          )
        }
      />

      {/* Search & Filter Panel */}
      <div className="mb-5 pc-card p-4 space-y-3">
        <form onSubmit={handleSearchSubmit} className="flex flex-col sm:flex-row gap-2">
          <div className="relative flex-1">
            <Search className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder={m.papers.searchPlaceholder}
              className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50/90 dark:bg-slate-950/60 pl-9 pr-3 py-2 text-sm text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 focus:border-indigo-500"
            />
          </div>
          <button
            type="submit"
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 px-4 py-2 text-xs font-medium text-white shadow-xs shrink-0 transition-all"
          >
            <Search className="h-3.5 w-3.5" />
            {m.papers.searchButton}
          </button>
          <button
            type="button"
            onClick={handleResetFilters}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-slate-200 dark:border-slate-700 px-3 py-2 text-xs text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 shrink-0"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {m.common.reset}
          </button>
        </form>

        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-7 gap-2.5 pt-1">
          <select
            aria-label={m.papers.filterCategory}
            value={category}
            onChange={(e) => {
              setCategory(e.target.value);
              setPage(1);
            }}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200"
          >
            <option value="">{m.papers.allCategories}</option>
            {Object.keys(topics).map((key) => (
              <option key={key} value={key}>
                {topicLabel(key, topics)}
              </option>
            ))}
          </select>

          <select
            aria-label={m.papers.filterSummary}
            value={summaryStatus}
            onChange={(e) => {
              setSummaryStatus(e.target.value as SummaryStatus | '');
              setPage(1);
            }}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200"
          >
            <option value="">{m.papers.allSummaryStatuses}</option>
            <option value="summarized">{summaryStatusLabel('summarized')}</option>
            <option value="screened">{summaryStatusLabel('screened')}</option>
            <option value="pending">{summaryStatusLabel('pending')}</option>
            <option value="failed">{summaryStatusLabel('failed')}</option>
          </select>

          <select
            aria-label={m.papers.filterRead}
            value={readStatus}
            onChange={(e) => {
              setReadStatus(e.target.value as ReadStatus | '');
              setPage(1);
            }}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200"
          >
            <option value="">{m.papers.allReadStatuses}</option>
            <option value="unread">{readStatusLabel('unread')}</option>
            <option value="reading">{readStatusLabel('reading')}</option>
            <option value="read">{readStatusLabel('read')}</option>
            <option value="archived">{readStatusLabel('archived')}</option>
          </select>

          <select
            aria-label={m.papers.filterYear}
            value={year}
            onChange={(e) => {
              setYear(e.target.value);
              setPage(1);
            }}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums text-slate-700 dark:text-slate-200"
          >
            <option value="">{m.papers.allYears}</option>
            {(data?.available_years ?? []).map((y) => (
              <option key={y} value={String(y)}>
                {t(m.common.yearUnit, { year: y })}
              </option>
            ))}
          </select>

          <select
            aria-label={m.papers.filterSource}
            value={source}
            onChange={(e) => {
              setSource(e.target.value);
              setPage(1);
            }}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200"
          >
            <option value="">{m.papers.allSources}</option>
            {sourceOptions.map((src) => (
              <option key={src} value={src}>
                {sourceLabel(src)}
              </option>
            ))}
          </select>

          <input
            type="number"
            min={0}
            max={100}
            placeholder={m.papers.minScorePlaceholder}
            value={minScore}
            onChange={(e) => {
              setMinScore(e.target.value);
              setPage(1);
            }}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs tabular-nums text-slate-700 dark:text-slate-200 placeholder:text-slate-400"
          />

          <div className="flex gap-1">
            <select
              aria-label={m.papers.sortByLabel}
              value={sortBy}
              onChange={(e) => {
                setSortBy(e.target.value);
                setPage(1);
              }}
              className="flex-1 min-w-0 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1.5 text-xs text-slate-700 dark:text-slate-200"
            >
              {activeQuery && <option value="relevance">{m.papers.sortRelevance}</option>}
              <option value="score">{m.papers.sortScore}</option>
              <option value="published_date">{m.papers.sortPublished}</option>
              <option value="citation_count">{m.papers.sortCitations}</option>
              <option value="hf_upvotes">{m.papers.sortUpvotes}</option>
              <option value="created_at">{m.papers.sortCreated}</option>
            </select>
            <button
              type="button"
              onClick={() => setSortOrder((prev) => (prev === 'desc' ? 'asc' : 'desc'))}
              title={sortOrder === 'desc' ? m.papers.sortOrderDescTitle : m.papers.sortOrderAscTitle}
              className="rounded-xl border border-slate-200 dark:border-slate-700 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              {sortOrder === 'desc' ? m.papers.sortDesc : m.papers.sortAsc}
            </button>
          </div>
        </div>
      </div>

      {error && (
        <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-800 dark:bg-rose-950/40 px-4 py-3 text-xs text-rose-700 dark:text-rose-300">
          {error}
        </div>
      )}

      {/* Results List */}
      {loading && !data ? (
        <div className="space-y-3" aria-label={m.papers.loadingText}>
          {[1, 2, 3, 4].map((item) => (
            <div
              key={item}
              className="h-28 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 animate-pulse"
            />
          ))}
        </div>
      ) : data && data.items.length === 0 ? (
        <EmptyState
          icon={BookOpen}
          title={m.papers.emptyTitle}
          description={m.papers.emptyDesc}
          action={
            <button
              type="button"
              onClick={handleResetFilters}
              className="rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500"
            >
              {m.papers.clearFilters}
            </button>
          }
        />
      ) : data ? (
        <div ref={resultsTopRef} className="space-y-3 scroll-mt-20">
          <div className="divide-y divide-slate-200/80 dark:divide-slate-800/80 rounded-2xl border border-slate-200/90 dark:border-slate-800/90 bg-white/95 dark:bg-slate-900/90 shadow-2xs overflow-hidden">
            {data.items.map((paper) => {
              const sourceMeta = getSourceMeta(paper.source, m.common.unknownSource);
              const scoreBadgeColor =
                paper.score === null || paper.score === undefined
                  ? 'bg-slate-100 text-slate-500 border-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:border-slate-700'
                  : paper.score >= 85
                    ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800'
                    : paper.score >= 70
                      ? 'bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-800'
                      : paper.score >= 60
                        ? 'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800'
                        : 'bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700';

              return (
                <div
                  key={paper.id}
                  onClick={() => setSelectedPaperId(paper.id)}
                  className="p-4 sm:p-5 hover:bg-indigo-50/35 dark:hover:bg-slate-800/45 cursor-pointer transition-colors"
                >
                  <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2 mb-2">
                        <span
                          className={`inline-flex items-center px-2 py-0.5 rounded-md text-xs font-semibold border tabular-nums ${scoreBadgeColor}`}
                        >
                          {paper.score !== null && paper.score !== undefined
                            ? t(m.papers.scoreValue, { score: paper.score.toFixed(0) })
                            : m.papers.unscored}
                        </span>
                        <span
                          className={`inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-medium border ${sourceMeta.badgeClass}`}
                        >
                          {sourceMeta.label}
                        </span>
                        <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[11px] bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                          {topicLabel(paper.category, topics)}
                        </span>
                        <span
                          className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] border ${
                            SUMMARY_STATUS_BADGE[paper.summary_status]
                          }`}
                        >
                          {summaryStatusLabel(paper.summary_status)}
                        </span>
                        <span
                          className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] border ${
                            READ_STATUS_BADGE[paper.read_status]
                          }`}
                        >
                          {readStatusLabel(paper.read_status)}
                        </span>
                        {paper.venue && (
                          <span className="text-[11px] font-medium text-amber-700 dark:text-amber-300">
                            {paper.venue}
                          </span>
                        )}
                      </div>

                      <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100 leading-snug">
                        {paper.title}
                      </h3>

                      {paper.one_sentence && (
                        <p className="mt-1.5 text-xs text-slate-600 dark:text-slate-300 line-clamp-2 leading-relaxed">
                          {paper.one_sentence}
                        </p>
                      )}

                      <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500 dark:text-slate-400">
                        <span>{formatDate(paper.published_date)}</span>
                        {paper.authors.length > 0 && (
                          <span className="truncate max-w-xs">
                            {paper.authors.slice(0, 3).join(', ')}
                            {paper.authors.length > 3 ? ` ${m.common.etAl}` : ''}
                          </span>
                        )}
                        <span className="tabular-nums">
                          {t(m.papers.citationsCount, { count: formatNumber(paper.citation_count) })}
                        </span>
                        {paper.hf_upvotes > 0 && (
                          <span className="inline-flex items-center gap-0.5 tabular-nums text-rose-600 dark:text-rose-400">
                            <ThumbsUp className="h-3 w-3" />
                            {formatNumber(paper.hf_upvotes)}
                          </span>
                        )}
                        {paper.tags.slice(0, 4).map((tag) => (
                          <span
                            key={tag}
                            className="rounded-md bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-600 dark:text-slate-300"
                          >
                            {tag}
                          </span>
                        ))}
                      </div>
                    </div>

                    <div className="flex sm:flex-col items-center sm:items-end gap-2 shrink-0 text-[11px] text-slate-400">
                      {paper.pdf_exists && (
                        <span className="inline-flex items-center gap-1 text-indigo-600 dark:text-cyan-400 font-medium">
                          <FileText className="h-3.5 w-3.5" />
                          PDF
                        </span>
                      )}
                      {canShowObsidian && paper.obsidian_exists && (
                        <span className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400 font-medium">
                          <FolderCheck className="h-3.5 w-3.5" />
                          Obsidian
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Pagination */}
          {data.total > 0 && (
            <PaginationBar
              page={data.page}
              totalPages={data.total_pages}
              total={data.total}
              disabled={loading}
              onPageChange={setPage}
              pageSize={pageSize}
              pageSizeOptions={[20, 50, 100]}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                setPage(1);
              }}
              scrollTargetRef={resultsTopRef}
            />
          )}
        </div>
      ) : null}

      <PaperDetailDrawer
        paperId={selectedPaperId}
        topics={topics}
        capabilities={capabilities}
        onClose={() => setSelectedPaperId(null)}
        onUpdated={() => setReloadNonce((n) => n + 1)}
        onSelectKeyword={applyKeywordSearch}
      />
    </div>
  );
}
