import { useEffect, useState, type FormEvent } from 'react';
import {
  Check,
  Code2,
  Download,
  ExternalLink,
  FileText,
  FolderCheck,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  X,
} from 'lucide-react';
import {
  SUMMARY_STATUS_BADGE,
  apiGet,
  apiPatch,
  apiPost,
  getSourceMeta,
} from '../api/client';
import { useI18n } from '../i18n';
import type {
  CapabilitiesResponse,
  PaperDetailResponse,
  ReadStatus,
  ResummarizeRequest,
  TopicConfig,
} from '../types/api';

interface PaperDetailDrawerProps {
  paperId: number | null;
  topics: Record<string, TopicConfig>;
  capabilities?: CapabilitiesResponse | null;
  onClose: () => void;
  onUpdated: () => void;
  onSelectKeyword: (keyword: string) => void;
}

const READ_OPTIONS: ReadStatus[] = ['unread', 'reading', 'read', 'archived'];

function isHttpsUrl(url: string | null | undefined): url is string {
  return typeof url === 'string' && /^https:\/\//i.test(url);
}

export function PaperDetailDrawer({
  paperId,
  topics,
  capabilities,
  onClose,
  onUpdated,
  onSelectKeyword,
}: PaperDetailDrawerProps) {
  const {
    language,
    m,
    t,
    formatDate,
    formatNumber,
    summaryStatusLabel,
    readStatusLabel,
    topicLabel,
    translateError,
  } = useI18n();

  const readOnly = Boolean(capabilities?.read_only);
  const canEditPaper = !readOnly && (capabilities?.features.edit_paper ?? true);
  const canResummarize = !readOnly && (capabilities?.features.resummarize ?? true);
  const canShowObsidian = !readOnly && (capabilities?.features.obsidian_export ?? true);

  const [detail, setDetail] = useState<PaperDetailResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [resummarizing, setResummarizing] = useState(false);
  const [showPdfPreview, setShowPdfPreview] = useState(false);
  const [message, setMessage] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const [editCategory, setEditCategory] = useState('');
  const [editScore, setEditScore] = useState('');
  const [editTags, setEditTags] = useState<string[]>([]);
  const [tagInput, setTagInput] = useState('');
  const [syncObsidian, setSyncObsidian] = useState(true);

  useEffect(() => {
    setShowPdfPreview(false);
    setMessage(null);
    if (paperId === null) {
      setDetail(null);
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    apiGet<PaperDetailResponse>(`/api/papers/${paperId}`, undefined, controller.signal)
      .then((res) => {
        setDetail(res);
        setEditCategory(res.paper.category ?? '');
        setEditScore(res.paper.score !== null && res.paper.score !== undefined ? String(res.paper.score) : '');
        setEditTags(res.paper.tags);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setMessage({ kind: 'err', text: translateError(err, m.drawer.loadError) });
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [paperId, m.drawer.loadError, translateError]);

  useEffect(() => {
    if (paperId === null) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [paperId, onClose]);

  if (paperId === null) return null;

  const applyDetail = (res: PaperDetailResponse, notice?: string) => {
    setDetail(res);
    setEditCategory(res.paper.category ?? '');
    setEditScore(res.paper.score !== null && res.paper.score !== undefined ? String(res.paper.score) : '');
    setEditTags(res.paper.tags);
    if (notice) setMessage({ kind: 'ok', text: notice });
    onUpdated();
  };

  const handleQuickReadStatus = async (status: ReadStatus) => {
    if (!detail || saving || !canEditPaper) return;
    setSaving(true);
    setMessage(null);
    try {
      const updated = await apiPatch<PaperDetailResponse>(`/api/papers/${detail.paper.id}`, {
        read_status: status,
        sync_obsidian: canShowObsidian && syncObsidian,
      });
      applyDetail(updated, updated.obsidian_synced ? m.drawer.readUpdatedSync : m.drawer.readUpdated);
    } catch (err) {
      setMessage({ kind: 'err', text: translateError(err, m.drawer.readUpdateFailed) });
    } finally {
      setSaving(false);
    }
  };

  const handleAddTag = () => {
    const cleaned = tagInput.trim();
    if (!cleaned) return;
    if (!editTags.some((item) => item.toLowerCase() === cleaned.toLowerCase())) {
      setEditTags([...editTags, cleaned]);
    }
    setTagInput('');
  };

  const handleSaveMeta = async (event: FormEvent) => {
    event.preventDefault();
    if (!detail || saving || !canEditPaper) return;
    const payload: Record<string, unknown> = {
      tags: editTags,
      sync_obsidian: canShowObsidian && syncObsidian,
    };
    if (editCategory.trim()) {
      payload.category = editCategory.trim();
    }
    if (editScore.trim() !== '') {
      const parsed = Number(editScore);
      if (Number.isNaN(parsed) || parsed < 0 || parsed > 100) {
        setMessage({ kind: 'err', text: m.drawer.scoreRangeError });
        return;
      }
      payload.score = parsed;
    }

    setSaving(true);
    setMessage(null);
    try {
      const updated = await apiPatch<PaperDetailResponse>(`/api/papers/${detail.paper.id}`, payload);
      applyDetail(updated, updated.obsidian_synced ? m.drawer.metaSavedSync : m.drawer.metaSaved);
    } catch (err) {
      setMessage({ kind: 'err', text: translateError(err, m.drawer.metaSaveFailed) });
    } finally {
      setSaving(false);
    }
  };

  const handleResummarize = async () => {
    if (!detail || resummarizing || !canResummarize) return;
    setResummarizing(true);
    setMessage(null);
    try {
      const body: ResummarizeRequest = { language };
      const updated = await apiPost<PaperDetailResponse>(`/api/papers/${detail.paper.id}/resummarize`, body);
      const warnText = updated.warning ? ` (${updated.warning})` : '';
      applyDetail(updated, `${m.drawer.resummarizedNotice}${warnText}`);
    } catch (err) {
      setMessage({ kind: 'err', text: translateError(err, m.drawer.resummarizeFailed) });
    } finally {
      setResummarizing(false);
    }
  };

  const paper = detail?.paper;
  const note = detail?.note;

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="fixed inset-0 bg-slate-950/45 backdrop-blur-xs" onClick={onClose} />
      <aside className="relative z-10 w-full max-w-3xl bg-white dark:bg-slate-900 border-l border-slate-200 dark:border-slate-800 shadow-2xl flex flex-col h-full">
        {/* Top bar */}
        <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-4 bg-white/95 dark:bg-slate-900/95">
          <div className="flex items-center gap-2 min-w-0">
            <span className="text-xs font-mono text-slate-400">#{paperId}</span>
            {paper && (
              <span
                className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs border ${
                  SUMMARY_STATUS_BADGE[paper.summary_status]
                }`}
              >
                {summaryStatusLabel(paper.summary_status)}
              </span>
            )}
            {paper?.score !== null && paper?.score !== undefined && (
              <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold bg-indigo-50 text-indigo-700 border border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-800 tabular-nums">
                {t(m.drawer.scoreBadge, { score: paper.score.toFixed(1) })}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 dark:hover:text-slate-200 dark:hover:bg-slate-800"
            aria-label={m.drawer.closeAria}
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-6 py-5 space-y-6">
          {loading ? (
            <div className="flex items-center justify-center py-20 text-slate-500 gap-2 text-sm">
              <Loader2 className="h-4 w-4 animate-spin text-indigo-500" />
              <span>{m.drawer.loading}</span>
            </div>
          ) : !paper ? (
            <div className="text-center py-12 text-sm text-rose-500">{message?.text || m.drawer.notFound}</div>
          ) : (
            <>
              {message && (
                <div
                  className={`rounded-xl border px-3.5 py-2.5 text-xs flex items-center gap-2 ${
                    message.kind === 'ok'
                      ? 'bg-emerald-50 border-emerald-200 text-emerald-800 dark:bg-emerald-950/40 dark:border-emerald-800 dark:text-emerald-200'
                      : 'bg-rose-50 border-rose-200 text-rose-800 dark:bg-rose-950/40 dark:border-rose-800 dark:text-rose-200'
                  }`}
                >
                  {message.kind === 'ok' && <Check className="h-3.5 w-3.5 shrink-0" />}
                  <span>{message.text}</span>
                </div>
              )}

              {/* Title & Meta */}
              <div>
                <h3 className="text-lg font-bold leading-snug text-slate-900 dark:text-slate-100">
                  {paper.title}
                </h3>
                {paper.authors.length > 0 && (
                  <p className="mt-2 text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                    {paper.authors.join(', ')}
                  </p>
                )}
                <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-slate-500 dark:text-slate-400">
                  <span>
                    {m.drawer.publishedLabel} {formatDate(paper.published_date)}
                  </span>
                  <span>
                    {m.drawer.categoryLabel} {topicLabel(paper.category, topics)}
                  </span>
                  {paper.venue && (
                    <span>
                      {m.drawer.venueLabel} {paper.venue}
                    </span>
                  )}
                  {(() => {
                    const sourceMeta = getSourceMeta(paper.source, m.common.unknownSource);
                    return (
                      <span className="inline-flex items-center gap-1">
                        <span>{m.drawer.sourceLabel}</span>
                        <span
                          className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[11px] font-medium ${sourceMeta.badgeClass}`}
                        >
                          {sourceMeta.label}
                        </span>
                      </span>
                    );
                  })()}
                  <span className="tabular-nums">
                    {m.drawer.citationsLabel} {formatNumber(paper.citation_count)}
                  </span>
                  <span className="tabular-nums">
                    {m.drawer.hfUpvotesLabel} {formatNumber(paper.hf_upvotes)}
                  </span>
                </div>

                {/* External Links & Actions */}
                <div className="mt-4 flex flex-wrap items-center gap-2">
                  {paper.arxiv_id && (
                    <a
                      href={`https://arxiv.org/abs/${paper.arxiv_id}`}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      arXiv:{paper.arxiv_id}
                    </a>
                  )}
                  {paper.doi && (
                    <a
                      href={`https://doi.org/${paper.doi}`}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      DOI
                    </a>
                  )}
                  {isHttpsUrl(paper.source_url) &&
                    (!paper.arxiv_id || !paper.source_url.includes('arxiv.org/abs/')) && (
                      <a
                        href={paper.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                        {getSourceMeta(paper.source, m.common.unknownSource).label} {m.drawer.sourcePageSuffix}
                      </a>
                    )}
                  {isHttpsUrl(paper.pdf_url) && (
                    <a
                      href={paper.pdf_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
                    >
                      <FileText className="h-3.5 w-3.5" />
                      {m.drawer.publicPdf}
                      <ExternalLink className="h-3 w-3 opacity-70" />
                    </a>
                  )}
                  {paper.code_url && (
                    <a
                      href={paper.code_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
                    >
                      <Code2 className="h-3.5 w-3.5" />
                      {m.drawer.codeRepo}
                    </a>
                  )}
                  {!readOnly && detail.pdf_exists && (
                    <>
                      <button
                        type="button"
                        onClick={() => setShowPdfPreview((prev) => !prev)}
                        className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                          showPdfPreview
                            ? 'bg-indigo-600 text-white border-indigo-600'
                            : 'border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-300'
                        }`}
                      >
                        <FileText className="h-3.5 w-3.5" />
                        {showPdfPreview ? m.drawer.hidePdf : m.drawer.previewPdf}
                      </button>
                      <a
                        href={`/api/papers/${paper.id}/pdf?download=true`}
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
                      >
                        <Download className="h-3.5 w-3.5" />
                        {m.drawer.downloadPdf}
                      </a>
                    </>
                  )}
                  {canResummarize && (
                    <button
                      type="button"
                      onClick={handleResummarize}
                      disabled={resummarizing}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 px-3 py-1.5 text-xs font-medium text-white shadow-xs disabled:opacity-50"
                    >
                      {resummarizing ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}
                      {m.drawer.resummarizeBtn}
                    </button>
                  )}
                </div>

                {canShowObsidian && detail.obsidian_exists && paper.obsidian_note_path && (
                  <div className="mt-3 flex items-center gap-1.5 text-[11px] text-emerald-700 dark:text-emerald-400">
                    <FolderCheck className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate" title={paper.obsidian_note_path}>
                      {m.drawer.obsidianNoteLabel} {paper.obsidian_note_path}
                    </span>
                  </div>
                )}

                {paper.summary_error && (
                  <div className="mt-2 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
                    {m.drawer.lastErrorLabel} {paper.summary_error}
                  </div>
                )}
              </div>

              {/* PDF Preview Frame */}
              {!readOnly && showPdfPreview && detail.pdf_exists && (
                <div className="rounded-2xl border border-slate-200 dark:border-slate-700 overflow-hidden bg-slate-100 dark:bg-slate-950">
                  <iframe
                    src={`/api/papers/${paper.id}/pdf`}
                    title={paper.title}
                    className="w-full h-[520px]"
                  />
                </div>
              )}

              {/* Quick Read Status & Metadata Editor */}
              {canEditPaper ? (
                <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-950/45 p-4 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <span className="text-xs font-medium text-slate-600 dark:text-slate-300">
                      {m.drawer.readStatusLabel}
                    </span>
                    <div className="inline-flex rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-0.5">
                      {READ_OPTIONS.map((status) => {
                        const active = paper.read_status === status;
                        return (
                          <button
                            key={status}
                            type="button"
                            disabled={saving}
                            onClick={() => handleQuickReadStatus(status)}
                            className={`px-2.5 py-1 rounded-lg text-xs font-medium transition-colors ${
                              active
                                ? 'bg-indigo-600 text-white'
                                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                            }`}
                          >
                            {readStatusLabel(status)}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <form
                    onSubmit={handleSaveMeta}
                    className="space-y-3 pt-3 border-t border-slate-200/80 dark:border-slate-800"
                  >
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div>
                        <label className="block text-[11px] font-medium text-slate-500 mb-1">
                          {m.drawer.categoryLabel}
                        </label>
                        <select
                          value={editCategory}
                          onChange={(e) => setEditCategory(e.target.value)}
                          className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs"
                        >
                          <option value="">{m.common.uncategorized}</option>
                          {Object.keys(topics).map((key) => (
                            <option key={key} value={key}>
                              {topicLabel(key, topics)}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="block text-[11px] font-medium text-slate-500 mb-1">
                          {m.drawer.scoreLabel}
                        </label>
                        <input
                          type="number"
                          step="0.1"
                          min={0}
                          max={100}
                          value={editScore}
                          onChange={(e) => setEditScore(e.target.value)}
                          className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs tabular-nums"
                        />
                      </div>
                    </div>

                    <div>
                      <label className="block text-[11px] font-medium text-slate-500 mb-1">
                        {m.drawer.tagsLabel}
                      </label>
                      <div className="flex flex-wrap gap-1.5 mb-2">
                        {editTags.map((tag) => (
                          <span
                            key={tag}
                            className="inline-flex items-center gap-1 rounded-lg bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 px-2 py-0.5 text-xs text-slate-700 dark:text-slate-300"
                          >
                            {tag}
                            <button
                              type="button"
                              onClick={() => setEditTags(editTags.filter((item) => item !== tag))}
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
                          value={tagInput}
                          onChange={(e) => setTagInput(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                              e.preventDefault();
                              handleAddTag();
                            }
                          }}
                          placeholder={m.drawer.addTagPlaceholder}
                          className="flex-1 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs"
                        />
                        <button
                          type="button"
                          onClick={handleAddTag}
                          className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 text-xs hover:bg-slate-100 dark:hover:bg-slate-800"
                        >
                          <Plus className="h-3.5 w-3.5" />
                          {m.common.add}
                        </button>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                      {canShowObsidian ? (
                        <label className="inline-flex items-center gap-2 text-xs text-slate-600 dark:text-slate-400 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={syncObsidian}
                            onChange={(e) => setSyncObsidian(e.target.checked)}
                            className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                          />
                          {m.drawer.syncObsidianLabel}
                        </label>
                      ) : (
                        <span />
                      )}
                      <button
                        type="submit"
                        disabled={saving}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                      >
                        {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                        {m.drawer.saveMetaBtn}
                      </button>
                    </div>
                  </form>
                </div>
              ) : paper.tags.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-xs text-slate-500 dark:text-slate-400 mr-1">{m.drawer.tagsLabel}:</span>
                  {paper.tags.map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => {
                        onSelectKeyword(tag);
                        onClose();
                      }}
                      className="rounded-lg bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 px-2 py-0.5 text-xs text-slate-700 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700"
                    >
                      {tag}
                    </button>
                  ))}
                </div>
              ) : null}

              {/* Structured 6-section Summary */}
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Sparkles className="h-4 w-4 text-indigo-600 dark:text-cyan-400" />
                    <h4 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                      {m.drawer.summaryHeading}
                    </h4>
                  </div>
                  {note && (
                    <span className="text-[11px] text-slate-400 tabular-nums">
                      {t(m.drawer.summaryVersion, { version: note.source_version })} ·{' '}
                      {t(m.drawer.summaryUpdated, { date: formatDate(detail.note_updated_at) })}
                    </span>
                  )}
                </div>

                {note ? (
                  <div className="space-y-3">
                    {(
                      [
                        ['01', m.drawer.secOneSentence, note.one_sentence],
                        ['02', m.drawer.secResearchQuestion, note.research_question],
                        ['03', m.drawer.secCoreMethod, note.core_method],
                        ['04', m.drawer.secKeyExperiments, note.key_experiments],
                        ['05', m.drawer.secLimitations, note.limitations_and_insights],
                      ] as const
                    ).map(([num, heading, content]) => (
                      <section
                        key={heading}
                        className="rounded-2xl border border-slate-200/90 dark:border-slate-800 bg-slate-50/45 dark:bg-slate-950/35 p-4 border-l-3 border-l-indigo-500/75 dark:border-l-cyan-500/75"
                      >
                        <h5 className="flex items-center gap-2 text-xs font-semibold text-indigo-700 dark:text-cyan-300 mb-1.5">
                          <span className="font-mono text-[10px] rounded bg-indigo-100 dark:bg-indigo-950/80 px-1.5 py-0.5">
                            {num}
                          </span>
                          <span>{heading}</span>
                        </h5>
                        <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300 whitespace-pre-line">
                          {content.trim() || m.drawer.toBeAdded}
                        </p>
                      </section>
                    ))}

                    <section className="rounded-2xl border border-slate-200/90 dark:border-slate-800 bg-slate-50/45 dark:bg-slate-950/35 p-4 border-l-3 border-l-indigo-500/75 dark:border-l-cyan-500/75">
                      <h5 className="flex items-center gap-2 text-xs font-semibold text-indigo-700 dark:text-cyan-300 mb-2">
                        <span className="font-mono text-[10px] rounded bg-indigo-100 dark:bg-indigo-950/80 px-1.5 py-0.5">
                          06
                        </span>
                        <span>{m.drawer.secRelatedTopics}</span>
                      </h5>
                      {note.related_topics.length > 0 ? (
                        <div className="flex flex-wrap gap-2">
                          {note.related_topics.map((topic) => (
                            <button
                              key={topic}
                              type="button"
                              onClick={() => {
                                onSelectKeyword(topic);
                                onClose();
                              }}
                              className="rounded-lg border border-indigo-200 dark:border-indigo-800 bg-indigo-50/70 dark:bg-indigo-950/50 px-2.5 py-1 text-xs text-indigo-700 dark:text-indigo-300 hover:bg-indigo-100 dark:hover:bg-indigo-900"
                            >
                              [[{topic}]]
                            </button>
                          ))}
                        </div>
                      ) : (
                        <p className="text-xs text-slate-400">{m.drawer.toBeAdded}</p>
                      )}
                    </section>
                  </div>
                ) : (
                  <div className="rounded-2xl border border-dashed border-slate-300 dark:border-slate-700 p-6 text-center text-xs text-slate-500">
                    {canResummarize ? m.drawer.noNoteWritable : m.drawer.noNoteReadOnly}
                  </div>
                )}
              </div>

              {/* English Abstract */}
              {paper.abstract && (
                <details className="rounded-2xl border border-slate-200 dark:border-slate-800 p-4">
                  <summary className="cursor-pointer text-xs font-medium text-slate-600 dark:text-slate-400">
                    {m.drawer.abstractSummary}
                  </summary>
                  <p className="mt-3 text-xs leading-relaxed text-slate-600 dark:text-slate-300 whitespace-pre-line">
                    {paper.abstract}
                  </p>
                </details>
              )}
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
