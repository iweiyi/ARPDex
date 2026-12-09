import { useEffect, useState, type FormEvent, type RefObject } from 'react';
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from 'lucide-react';
import { useI18n } from '../i18n';

interface PaginationBarProps {
  page: number;
  totalPages: number;
  total: number;
  disabled?: boolean;
  onPageChange: (nextPage: number) => void;
  pageSize?: number;
  pageSizeOptions?: readonly number[];
  onPageSizeChange?: (nextPageSize: number) => void;
  scrollTargetRef?: RefObject<HTMLElement | null>;
}

const BTN_CLASS =
  'inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-40 disabled:pointer-events-none whitespace-nowrap transition-colors';

export function PaginationBar({
  page,
  totalPages,
  total,
  disabled = false,
  onPageChange,
  pageSize,
  pageSizeOptions,
  onPageSizeChange,
  scrollTargetRef,
}: PaginationBarProps) {
  const { m, t, formatNumber } = useI18n();

  const safeTotalPages = Math.max(1, totalPages);
  const safePage = Math.min(Math.max(1, page), safeTotalPages);
  const [jumpInput, setJumpInput] = useState(() => String(safePage));

  useEffect(() => {
    setJumpInput(String(safePage));
  }, [safePage, safeTotalPages]);

  const scrollToListTop = () => {
    const target = scrollTargetRef?.current;
    if (target) {
      target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }
  };

  const goToPage = (rawTarget: number) => {
    if (disabled) return;
    const clamped = Math.min(safeTotalPages, Math.max(1, Math.trunc(rawTarget)));
    setJumpInput(String(clamped));
    if (clamped !== safePage) {
      onPageChange(clamped);
    }
    scrollToListTop();
  };

  const handleJumpSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (disabled) return;
    const trimmed = jumpInput.trim();
    const parsed = trimmed === '' ? NaN : Number(trimmed);
    goToPage(Number.isFinite(parsed) ? parsed : 1);
  };

  const isFirst = safePage <= 1;
  const isLast = safePage >= safeTotalPages;
  const showPageSizeSelector =
    pageSize !== undefined &&
    onPageSizeChange !== undefined &&
    pageSizeOptions !== undefined &&
    pageSizeOptions.length > 0;

  return (
    <div className="flex flex-col gap-3 pt-2 text-xs text-slate-500 dark:text-slate-400 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
      <div className="flex flex-wrap items-center gap-3">
        <span className="tabular-nums">
          {t(m.common.pageOf, {
            page: formatNumber(safePage),
            totalPages: formatNumber(safeTotalPages),
            total: formatNumber(total),
          })}
        </span>

        {showPageSizeSelector && (
          <label className="inline-flex items-center gap-1.5">
            <span>{m.common.perPage}</span>
            <select
              aria-label={m.common.perPage}
              disabled={disabled}
              value={pageSize}
              onChange={(e) => {
                onPageSizeChange(Number(e.target.value));
                scrollToListTop();
              }}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 disabled:opacity-50"
            >
              {pageSizeOptions.map((size) => (
                <option key={size} value={size}>
                  {t(m.common.perPageOption, { size })}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
        <button
          type="button"
          aria-label={m.common.firstPage}
          disabled={disabled || isFirst}
          onClick={() => goToPage(1)}
          className={BTN_CLASS}
        >
          <ChevronsLeft className="h-3.5 w-3.5" />
          <span>{m.common.firstPage}</span>
        </button>
        <button
          type="button"
          aria-label={m.common.prevPage}
          disabled={disabled || isFirst}
          onClick={() => goToPage(safePage - 1)}
          className={BTN_CLASS}
        >
          <ChevronLeft className="h-3.5 w-3.5" />
          <span>{m.common.prevPage}</span>
        </button>

        <span className="inline-flex items-center rounded-xl border border-slate-200/80 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/60 px-2.5 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-200 tabular-nums whitespace-nowrap">
          {formatNumber(safePage)} / {formatNumber(safeTotalPages)}
        </span>

        <button
          type="button"
          aria-label={m.common.nextPage}
          disabled={disabled || isLast}
          onClick={() => goToPage(safePage + 1)}
          className={BTN_CLASS}
        >
          <span>{m.common.nextPage}</span>
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          aria-label={m.common.lastPage}
          disabled={disabled || isLast}
          onClick={() => goToPage(safeTotalPages)}
          className={BTN_CLASS}
        >
          <span>{m.common.lastPage}</span>
          <ChevronsRight className="h-3.5 w-3.5" />
        </button>

        <form onSubmit={handleJumpSubmit} noValidate className="inline-flex items-center gap-1.5 sm:ml-1">
          <label className="inline-flex items-center gap-1.5">
            <span className="whitespace-nowrap">{m.common.jumpToPage}</span>
            <input
              type="text"
              inputMode="numeric"
              aria-label={m.common.jumpToPage}
              disabled={disabled}
              value={jumpInput}
              onChange={(e) => setJumpInput(e.target.value)}
              className="w-14 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1.5 text-center text-xs text-slate-800 dark:text-slate-100 tabular-nums focus:outline-none focus:ring-2 focus:ring-indigo-500/30 disabled:opacity-50"
            />
          </label>
          <button type="submit" disabled={disabled} className={BTN_CLASS}>
            {m.common.jumpBtn}
          </button>
        </form>
      </div>
    </div>
  );
}
