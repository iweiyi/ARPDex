from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field

from ..config import LanguageCode, NonBlank, Settings
from ..db import get_latest_note
from ..dedup import normalize_title
from ..drive_api import DriveAPIError
from ..errors import CodedError
from ..llm.router import LLMRequest, LLMRouter
from ..models import DataModel
from ..obsidian import render_trend_report
from ..storage import StorageAdapter
from .scoring import VENUE_ALIASES, _contains

TREND_REPORT_PROMPTS: dict[LanguageCode, str] = {
    "en": """Write a factual research trends report from the supplied metrics and paper summaries.
Return one JSON object. Write generated prose and topic labels in English while preserving topic keys, arXiv IDs, and original paper titles.
- title: nonempty report title that identifies the period and theme
- executive_summary: a concise overview with the main findings
- topic_highlights: array of objects with topic_key, topic_name, trend, and key_takeaways (1 to 4 points)
- hot_keywords_analysis: analysis of frequent and rising or declining keywords
- featured_papers: select up to 6 supplied papers, each with title, arxiv_id (string or null), and reason
- outlook_and_actions: suggestions for further reading and research to follow
Use only the supplied evidence. Do not invent figures, papers, or findings.""",
    "zh-CN": """你是 AI 学术情报首席研究员。请根据提供的论文趋势指标与代表性论文摘要，
撰写一份客观、信息密度高的中文学术趋势分析报告。
仅输出一个 JSON 对象。分析与主题标签使用简体中文，保留原始方向键、arXiv ID 和论文标题。
- title: 非空字符串，报告标题（体现时间周期与核心主题）
- executive_summary: 非空字符串，150-350 字的全局洞察总结
- topic_highlights: 数组，每项包含 topic_key（方向键）、topic_name（方向名）、trend（一句话趋势判断）、key_takeaways（1-4 条要点数组）
- hot_keywords_analysis: 非空字符串，分析高频关键词与近期上升/下降热点
- featured_papers: 数组，精选 3-6 篇代表论文，每项包含 title、arxiv_id（可选字符串或 null）、reason（推荐理由）
- outlook_and_actions: 非空字符串，给出后续重点精读与研究跟踪建议
所有分析只能依据输入的数据和论文内容，未提及的数字不得编造。""",
    "zh-TW": """根據提供的趨勢指標與論文摘要，撰寫客觀的學術趨勢分析報告。
只輸出一個 JSON 物件。以繁體中文撰寫分析與主題標籤，保留研究領域鍵值、arXiv ID 與論文原文標題。
- title：包含期間與核心主題的報告標題
- executive_summary：概述主要發現
- topic_highlights：陣列，每項包含 topic_key、topic_name、trend、key_takeaways（1 至 4 個要點）
- hot_keywords_analysis：分析高頻詞與上升或下降的主題
- featured_papers：從提供的資料選出最多 6 篇論文，每篇包含 title、arxiv_id（字串或 null）、reason
- outlook_and_actions：建議後續精讀與追蹤的研究議題
只使用提供的證據，不得捏造數據、論文或結論。""",
    "ja": """提示された指標と論文の要旨をもとに、研究動向レポートを作成してください。
JSON オブジェクトを 1 つだけ返し、分析とトピック名は日本語で書いてください。
分野キー、arXiv ID、論文の原題は維持してください。
- title：期間と主題がわかるレポート名
- executive_summary：主な発見の要約
- topic_highlights：topic_key、topic_name、trend、key_takeaways（1〜4 件）を含むオブジェクトの配列
- hot_keywords_analysis：頻出キーワードと増減傾向の分析
- featured_papers：提示された論文から最大 6 件選び、各項目に title、arxiv_id（文字列または null）、reason を記載
- outlook_and_actions：精読や今後の調査に向けた提案
記述は提示資料で裏付けられる範囲に限定し、数値、論文、結論を作り出さないでください。""",
}

TREND_REPORT_INPUT: dict[LanguageCode, str] = {
    "en": "Use the following research metrics and candidate papers to write the report.",
    "zh-CN": "请依据以下研究趋势指标和候选论文撰写报告。",
    "zh-TW": "請根據以下研究趨勢指標與候選論文撰寫報告。",
    "ja": "以下の研究指標と候補論文を用いてレポートを作成してください。",
}


class TopicHighlight(DataModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)

    topic_key: NonBlank
    topic_name: NonBlank
    trend: NonBlank
    key_takeaways: Annotated[list[NonBlank], Field(min_length=1, max_length=6)]


class FeaturedPaper(DataModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)

    title: NonBlank
    reason: NonBlank
    arxiv_id: str | None = None


class TrendReportFields(DataModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)

    title: NonBlank
    executive_summary: NonBlank
    topic_highlights: list[TopicHighlight] = Field(default_factory=list)
    hot_keywords_analysis: NonBlank
    featured_papers: list[FeaturedPaper] = Field(default_factory=list)
    outlook_and_actions: NonBlank


@dataclass(frozen=True)
class TrendReportResult:
    title: str
    granularity: Literal["week", "month"]
    period_start: str
    period_end: str
    paper_count: int
    markdown: str
    report_path: str | None
    exported: bool
    model: str
    metrics: dict[str, Any]
    structured: TrendReportFields


def _bucket_keys(start: date, end: date, granularity: Literal["week", "month"]) -> list[str]:
    keys: list[str] = []
    if granularity == "week":
        cursor = start - timedelta(days=start.weekday())
        while cursor <= end:
            iso_year, iso_week, _ = cursor.isocalendar()
            key = f"{iso_year:04d}-W{iso_week:02d}"
            if not keys or keys[-1] != key:
                keys.append(key)
            cursor += timedelta(days=7)
        return keys

    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        keys.append(f"{year:04d}-{month:02d}")
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
    return keys


def _date_to_bucket(day: date, granularity: Literal["week", "month"]) -> str:
    if granularity == "week":
        iso_year, iso_week, _ = day.isocalendar()
        return f"{iso_year:04d}-W{iso_week:02d}"
    return f"{day.year:04d}-{day.month:02d}"


def _canonical_venue(raw_venue: str, configured_venues: set[str]) -> str:
    cleaned = raw_venue.strip()
    normalized = normalize_title(cleaned)
    for venue in sorted(configured_venues):
        for alias in (venue, *VENUE_ALIASES.get(venue, ())):
            if _contains(normalized, normalize_title(alias)):
                return venue
    return cleaned


def _compact_paper(row: sqlite3.Row, tags: list[str]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "published_date": row["published_date"],
        "category": row["category"],
        "venue": row["venue"],
        "score": row["score"],
        "citation_count": int(row["citation_count"]),
        "hf_upvotes": int(row["hf_upvotes"]),
        "arxiv_id": row["arxiv_id"],
        "summary_status": row["summary_status"],
        "source": row["source"],
        "tags": tags,
    }


def compute_trend_metrics(
    connection: sqlite3.Connection,
    settings: Settings,
    *,
    granularity: Literal["week", "month"] = "week",
    days: int = 90,
    today: date | None = None,
) -> dict[str, Any]:
    if granularity not in {"week", "month"}:
        raise ValueError("granularity must be 'week' or 'month'")
    if not 1 <= days <= 3650:
        raise ValueError("days must be between 1 and 3650")

    end_date = today or date.today()
    start_date = end_date - timedelta(days=days - 1)
    mid_date = start_date + timedelta(days=days // 2)

    rows = connection.execute(
        """
        SELECT *, COALESCE(published_date, substr(created_at, 1, 10)) AS effective_date
        FROM papers
        WHERE COALESCE(published_date, substr(created_at, 1, 10)) BETWEEN ? AND ?
        ORDER BY effective_date ASC, id ASC
        """,
        (start_date.isoformat(), end_date.isoformat()),
    ).fetchall()

    bucket_order = _bucket_keys(start_date, end_date, granularity)
    topic_keys = list(settings.topics.keys())
    topic_labels = {key: topic.name for key, topic in settings.topics.items()}
    configured_venues = {venue for topic in settings.topics.values() for venue in topic.venues}

    bucket_topic_counts: dict[str, Counter[str]] = {bucket: Counter() for bucket in bucket_order}
    topic_totals: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    venue_counts: Counter[str] = Counter()

    tag_total: Counter[str] = Counter()
    tag_prev: Counter[str] = Counter()
    tag_recent: Counter[str] = Counter()
    tag_display: dict[str, Counter[str]] = defaultdict(Counter)
    tag_buckets: dict[str, Counter[str]] = defaultdict(Counter)

    parsed_rows: list[tuple[sqlite3.Row, list[str]]] = []
    has_uncategorized = False

    for row in rows:
        try:
            eff_date = date.fromisoformat(str(row["effective_date"])[:10])
        except ValueError:
            continue
        bucket = _date_to_bucket(eff_date, granularity)
        if bucket not in bucket_topic_counts:
            bucket_topic_counts[bucket] = Counter()
            bucket_order.append(bucket)

        category = row["category"]
        topic_bucket = category if category in settings.topics else "uncategorized"
        if topic_bucket == "uncategorized":
            has_uncategorized = True
        bucket_topic_counts[bucket][topic_bucket] += 1
        topic_totals[topic_bucket] += 1

        if row["source"]:
            source_counts[str(row["source"])] += 1
        if row["venue"] and str(row["venue"]).strip():
            venue_counts[_canonical_venue(str(row["venue"]), configured_venues)] += 1

        tags = json.loads(row["tags"]) if row["tags"] else []
        parsed_rows.append((row, tags))

        seen_tags: set[str] = set()
        for raw_tag in tags:
            cleaned = str(raw_tag).strip()
            if not cleaned:
                continue
            norm = cleaned.casefold()
            if norm in seen_tags:
                continue
            seen_tags.add(norm)
            tag_total[norm] += 1
            tag_display[norm][cleaned] += 1
            tag_buckets[norm][bucket] += 1
            if days == 1 or eff_date >= mid_date:
                tag_recent[norm] += 1
            else:
                tag_prev[norm] += 1

    series_keys = [*topic_keys, "uncategorized"] if has_uncategorized else topic_keys
    if has_uncategorized:
        topic_labels["uncategorized"] = "未归类"

    series = []
    for bucket in bucket_order:
        counts = {key: int(bucket_topic_counts[bucket][key]) for key in series_keys}
        series.append({
            "bucket": bucket,
            "total": sum(counts.values()),
            "counts": counts,
        })

    keyword_items = []
    for norm, total_count in tag_total.items():
        display = sorted(tag_display[norm].items(), key=lambda item: (-item[1], item[0]))[0][0]
        recent = int(tag_recent[norm])
        prev = int(tag_prev[norm])
        keyword_items.append({
            "keyword": display,
            "count": int(total_count),
            "recent_count": recent,
            "prev_count": prev,
            "delta": recent - prev,
            "trend": [int(tag_buckets[norm][bucket]) for bucket in bucket_order],
        })
    keyword_items.sort(key=lambda item: (-item["count"], -item["delta"], item["keyword"].casefold()))

    compact_all = [_compact_paper(row, tags) for row, tags in parsed_rows]
    by_score = sorted(
        compact_all,
        key=lambda p: (-(p["score"] if p["score"] is not None else -1.0), -p["citation_count"], -p["hf_upvotes"], p["id"]),
    )[:10]
    by_upvotes = sorted(
        compact_all,
        key=lambda p: (-p["hf_upvotes"], -(p["score"] if p["score"] is not None else -1.0), p["id"]),
    )[:10]
    by_citations = sorted(
        compact_all,
        key=lambda p: (-p["citation_count"], -(p["score"] if p["score"] is not None else -1.0), p["id"]),
    )[:10]

    return {
        "window": {
            "granularity": granularity,
            "days": days,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "total_papers": len(parsed_rows),
        },
        "topic_labels": topic_labels,
        "topic_totals": {key: int(topic_totals[key]) for key in series_keys},
        "series": series,
        "top_keywords": keyword_items[:20],
        "source_distribution": [
            {"source": name, "count": int(count)}
            for name, count in sorted(source_counts.items(), key=lambda item: (-item[1], item[0]))
        ],
        "venue_distribution": [
            {"venue": name, "count": int(count)}
            for name, count in sorted(venue_counts.items(), key=lambda item: (-item[1], item[0]))[:12]
        ],
        "top_papers": {
            "by_score": by_score,
            "by_upvotes": by_upvotes,
            "by_citations": by_citations,
        },
    }


async def generate_trend_report(
    connection: sqlite3.Connection,
    settings: Settings,
    router: LLMRouter,
    storage: StorageAdapter,
    *,
    granularity: Literal["week", "month"] = "week",
    days: int = 7,
    top_n: int = 15,
    export_obsidian: bool = True,
    title: str | None = None,
    today: date | None = None,
    target_language: LanguageCode | None = None,
) -> TrendReportResult:
    language = target_language or settings.effective_language
    metrics = compute_trend_metrics(connection, settings, granularity=granularity, days=days, today=today)
    paper_count = metrics["window"]["total_papers"]
    if paper_count == 0:
        raise CodedError("No papers are available in the selected reporting window.", error_code="TREND_NO_PAPERS")

    start_str = metrics["window"]["start_date"]
    end_str = metrics["window"]["end_date"]
    top_rows = connection.execute(
        """
        SELECT *
        FROM papers
        WHERE COALESCE(published_date, substr(created_at, 1, 10)) BETWEEN ? AND ?
        ORDER BY score IS NULL, score DESC, hf_upvotes DESC, citation_count DESC, id DESC
        LIMIT ?
        """,
        (start_str, end_str, top_n),
    ).fetchall()

    featured_candidates = []
    for row in top_rows:
        note_pair = get_latest_note(connection, int(row["id"]))
        note = note_pair[0] if note_pair is not None else None
        featured_candidates.append({
            "title": row["title"],
            "arxiv_id": row["arxiv_id"],
            "published_date": row["published_date"],
            "category": row["category"],
            "venue": row["venue"],
            "score": row["score"],
            "citation_count": int(row["citation_count"]),
            "hf_upvotes": int(row["hf_upvotes"]),
            "tags": json.loads(row["tags"]) if row["tags"] else [],
            "one_sentence": note.one_sentence if note and note.one_sentence else "",
            "core_method": note.core_method if note and note.core_method else "",
            "abstract_excerpt": (row["abstract"] or "")[:400],
        })

    payload = {
        "window": metrics["window"],
        "topic_labels": metrics["topic_labels"],
        "topic_totals": metrics["topic_totals"],
        "series": metrics["series"],
        "top_keywords": metrics["top_keywords"][:15],
        "venue_distribution": metrics["venue_distribution"],
        "featured_candidates": featured_candidates,
    }
    prompt = TREND_REPORT_INPUT[language] + "\n" + json.dumps(payload, ensure_ascii=False)

    generated = await router.generate(
        "trend_report",
        LLMRequest(
            prompt=prompt, system_prompt=TREND_REPORT_PROMPTS[language], json_response=True, target_language=language,
        ),
    )
    structured = TrendReportFields.model_validate_json(generated.text)
    report_title = title.strip() if title and title.strip() else structured.title
    model_used = generated.effective_model or settings.model_routes.trend_report.model
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")

    localized_topics = {item.topic_key: item.topic_name for item in structured.topic_highlights}
    topic_counts_named = {
        localized_topics.get(key, metrics["topic_labels"].get(key, key)): count
        for key, count in metrics["topic_totals"].items()
    }
    markdown = render_trend_report(
        title=report_title,
        granularity=granularity,
        period_start=start_str,
        period_end=end_str,
        generated_at=generated_at,
        paper_count=paper_count,
        model=model_used,
        executive_summary=structured.executive_summary,
        topic_highlights=[item.model_dump() for item in structured.topic_highlights],
        hot_keywords_analysis=structured.hot_keywords_analysis,
        featured_papers=[item.model_dump() for item in structured.featured_papers],
        outlook_and_actions=structured.outlook_and_actions,
        metrics_summary={"topic_counts": topic_counts_named, "top_keywords": metrics["top_keywords"]},
        target_language=language,
    )

    report_path: str | None = None
    exported = False
    if export_obsidian and settings.integrations.obsidian_enabled:
        end_dt = date.fromisoformat(end_str)
        if granularity == "week":
            iso_year, iso_week, _ = end_dt.isocalendar()
            filename = f"{iso_year:04d}-W{iso_week:02d}_trend_report"
        else:
            filename = f"{end_dt:%Y-%m}_trend_report"
        try:
            locator = storage.write_obsidian_report(filename, markdown)
        except (OSError, ValueError, NotImplementedError, DriveAPIError) as error:
            raise CodedError("Trend report export failed.", error_code="TREND_EXPORT_FAILED") from error
        report_path = str(locator)
        exported = True

    return TrendReportResult(
        title=report_title,
        granularity=granularity,
        period_start=start_str,
        period_end=end_str,
        paper_count=paper_count,
        markdown=markdown,
        report_path=report_path,
        exported=exported,
        model=model_used,
        metrics=metrics,
        structured=structured,
    )
