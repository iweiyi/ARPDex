from __future__ import annotations

import re
from pathlib import Path

import yaml

from .config import BRAND_NAME, LanguageCode
from .localization import NOTE_COPY, REPORT_COPY
from .models import Paper, PaperNote
from .storage import StorageAdapter

FRONTMATTER_FIELDS = {
    "title", "authors", "published_date", "venue", "arxiv_id", "score", "category",
    "tags", "code_url", "pdf_path", "read_status", "source", "summary_status",
}


def render_note(paper: Paper, note: PaperNote, *, target_language: LanguageCode | None = None) -> str:
    copy = NOTE_COPY[target_language or note.language or "zh-CN"]
    metadata = paper.model_dump(mode="json", include=FRONTMATTER_FIELDS)
    if note.source_version in {"deep-pdf", "deep-abstract"}:
        metadata["summary_basis"] = note.source_version.removeprefix("deep-")
    header = yaml.safe_dump(
        metadata,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )
    topics = dict.fromkeys(
        re.sub(r"[\[\]|#^\x00-\x1f]", " ", topic).strip() for topic in note.related_topics
    )
    sections = (
        note.one_sentence,
        note.research_question,
        note.core_method,
        note.key_experiments,
        note.limitations_and_insights,
        "\n".join(f"- [[{topic}]]" for topic in topics if topic),
    )
    body = "\n\n".join(
        f"## {heading}\n\n{text.strip() or copy.placeholder}"
        for heading, text in zip(copy.headings, sections, strict=True)
    )
    if paper.abstract.strip():
        body += f"\n\n## {copy.abstract}\n\n{paper.abstract.strip()}"
    return f"---\n{header}---\n\n{body}\n"


def export_note(
    storage: StorageAdapter, paper: Paper, note: PaperNote, *, enabled: bool = True,
    target_language: LanguageCode | None = None,
) -> Path | str | None:
    return storage.write_obsidian_note(paper, render_note(paper, note, target_language=target_language)) if enabled else None


def render_trend_report(
    *,
    title: str,
    granularity: str,
    period_start: str,
    period_end: str,
    generated_at: str,
    paper_count: int,
    model: str | None,
    executive_summary: str,
    topic_highlights: list[dict],
    hot_keywords_analysis: str,
    featured_papers: list[dict],
    outlook_and_actions: str,
    metrics_summary: dict | None = None,
    target_language: LanguageCode = "zh-CN",
) -> str:
    is_weekly = granularity == "week"
    copy = REPORT_COPY[target_language]
    placeholder = NOTE_COPY[target_language].placeholder
    summary, topics, keywords, featured, outlook, statistics = copy.headings
    metadata = {
        "title": title,
        "report_type": "weekly" if is_weekly else "monthly",
        "period_start": period_start,
        "period_end": period_end,
        "generated_at": generated_at,
        "paper_count": paper_count,
        "model": model,
        "tags": [BRAND_NAME, copy.weekly_tag if is_weekly else copy.monthly_tag],
    }
    header = yaml.safe_dump(
        metadata,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )

    lines = [
        f"# {title}",
        "",
        "> " + copy.metadata_line.format(start=period_start, end=period_end, count=paper_count, generated=generated_at),
        "",
        f"## {summary}",
        "",
        executive_summary.strip() or placeholder,
        "",
        f"## {topics}",
        "",
    ]

    if topic_highlights:
        for item in topic_highlights:
            topic_name = str(item.get("topic_name") or item.get("topic_key") or copy.unnamed_topic).strip()
            trend = str(item.get("trend") or "").strip()
            takeaways = [str(t).strip() for t in (item.get("key_takeaways") or []) if str(t).strip()]
            lines.append(f"### {topic_name}")
            lines.append("")
            if trend:
                lines.append(trend)
                lines.append("")
            for point in takeaways:
                lines.append(f"- {point}")
            if takeaways:
                lines.append("")
    else:
        lines.extend([copy.no_topics, ""])

    lines.extend([
        f"## {keywords}",
        "",
        hot_keywords_analysis.strip() or copy.no_keywords,
        "",
        f"## {featured}",
        "",
    ])

    if featured_papers:
        for paper in featured_papers:
            p_title = str(paper.get("title") or copy.unnamed_paper).strip()
            reason = str(paper.get("reason") or "").strip()
            arxiv_id = str(paper.get("arxiv_id") or "").strip()
            suffix = f" (`arXiv:{arxiv_id}`)" if arxiv_id else ""
            lines.append(f"- **{p_title}**{suffix}{copy.list_separator}{reason or copy.default_reason}")
        lines.append("")
    else:
        lines.extend([copy.no_papers, ""])

    lines.extend([
        f"## {outlook}",
        "",
        outlook_and_actions.strip() or placeholder,
    ])

    if metrics_summary:
        topic_counts = metrics_summary.get("topic_counts") or {}
        top_keywords = metrics_summary.get("top_keywords") or []
        if topic_counts or top_keywords:
            lines.extend(["", f"## {statistics}", ""])
            if topic_counts:
                lines.extend([f"| {copy.topic_column} | {copy.count_column} |", "| --- | ---: |"])
                for name, count in topic_counts.items():
                    lines.append(f"| {name} | {count} |")
                lines.append("")
            if top_keywords:
                kw_text = copy.keyword_separator.join(f"{kw.get('keyword')} ({kw.get('count')})" for kw in top_keywords[:10])
                lines.append(f"{copy.keyword_label}{copy.list_separator}{kw_text}")

    body = "\n".join(lines).rstrip()
    return f"---\n{header}---\n\n{body}\n"
