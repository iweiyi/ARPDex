from __future__ import annotations

import argparse
import asyncio
import io
import sqlite3
import sys
from collections import Counter
from contextlib import closing, nullcontext
from datetime import UTC, date, datetime, timedelta

import httpx
from pydantic import ValidationError

from .config import Settings, load_settings, missing_drive_credentials
from .db import connect, initialize_database
from .fetchers.http import FetchError
from .llm.router import build_router
from .pipelines.backfill import BackfillOptions, BackfillPipeline, BackfillResult
from .pipelines.cloud_sync import sync_cloud
from .pipelines.daily import DailyPipeline, DailyResult
from .pipelines.summarize import SummaryPipeline
from .pipelines.venues import (
    DEFAULT_VENUE_LIMIT, SUPPORTED_VENUE_SOURCES, VenueSyncOptions, VenueSyncPipeline, VenueSyncResult,
)
from .search import EmbeddingUnavailable, build_embedder, hybrid_search, index_embeddings
from .storage import LocalDriveAdapter, daily_storage


def main(argv: list[str] | None = None, *, client: httpx.Client | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty() and stream.encoding.lower() != "utf-8":
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(prog="arpdex")
    commands = parser.add_subparsers(dest="command", required=True)
    backfill = commands.add_parser("backfill", help="回溯并导入历史论文")
    backfill.add_argument("--years", type=int, help="回溯年份数，含当年")
    backfill.add_argument("--target", type=int, help="拟入选论文数")
    backfill.add_argument("--topic", help="仅回溯指定研究方向")
    backfill.add_argument("--dry-run", action="store_true", help="只输出候选分布和样例")
    backfill.add_argument("--skip-s2", action="store_true", help="跳过 Semantic Scholar 补全")
    daily = commands.add_parser("daily", help="抓取、初筛和精读每日增量")
    daily.add_argument("--days", type=_positive_int, default=1, help="扫描 UTC 日历日，云端模式从最近已结束的日期起算")
    daily.add_argument("--exact-window", action="store_true", help="云端只扫描 --days 指定的窗口，关闭自动补采")
    daily.add_argument("--dry-run", action="store_true", help="只抓取和预览候选")
    daily.add_argument("--storage", choices=("local", "gdrive-api"), default="local", help="文件存储位置")
    prereqs = commands.add_parser("check-cloud-prereqs", help="检查每日任务所需凭据。缺少凭据时退出码为 3")
    prereqs.add_argument("--storage", choices=("local", "gdrive-api"), default="local", help="文件存储位置")
    prereqs.add_argument("--dry-run", action="store_true", help="预览无需模型或存储凭据")
    sync = commands.add_parser("sync-cloud", help="从挂载目录导入云端增量清单")
    sync.add_argument("--dry-run", action="store_true", help="检查清单与 PDF 就绪状态")
    venues = commands.add_parser("sync-venues", help="同步开放顶会论文")
    venues.add_argument("--sources", default=",".join(SUPPORTED_VENUE_SOURCES), help="逗号分隔的顶会数据源")
    venues.add_argument("--year", type=int, default=date.today().year, help="会议年份")
    venues.add_argument("--limit", type=_positive_int, default=DEFAULT_VENUE_LIMIT, help="每个数据源的最大论文数")
    venues.add_argument("--dry-run", action="store_true", help="抓取并预览候选，不写库或导出文件")
    summarize = commands.add_parser("summarize", help="按评分批量补全历史精读")
    summarize.add_argument("--limit", type=_positive_int, default=20)
    summarize.add_argument("--retry-failed", action="store_true")
    index = commands.add_parser("index-embeddings", help="构建本地语义向量")
    index.add_argument("--limit", type=_positive_int, default=200)
    search = commands.add_parser("search", help="检索本地论文")
    search.add_argument("query")
    search.add_argument("--limit", type=_positive_int, default=10)
    args = parser.parse_args(argv)

    if args.command == "sync-venues":
        try:
            venue_options = VenueSyncOptions(
                [source.strip() for source in args.sources.split(",")], args.year, args.limit, args.dry_run,
            )
        except ValueError as error:
            venues.error(str(error))

    try:
        settings = load_settings()
    except (ValueError, OSError) as error:
        print(f"配置加载失败。{error}", file=sys.stderr)
        return 2
    if args.command == "backfill":
        years = args.years if args.years is not None else settings.backfill.years
        target = args.target if args.target is not None else settings.backfill.target
        if not 1 <= years <= 20 or target < 1:
            backfill.error("--years 必须在 1 到 20 之间，--target 必须大于 0")
        if args.topic is not None and args.topic not in settings.topics:
            backfill.error(f"未知的 --topic {args.topic!r}。可用方向为 {', '.join(settings.topics)}")
        options = BackfillOptions(years, target, args.topic, args.dry_run, args.skip_s2)

    try:
        if args.command == "check-cloud-prereqs":
            return _check_cloud_prereqs(settings, storage=args.storage, dry_run=args.dry_run)
        if args.command == "sync-cloud":
            result = sync_cloud(settings, dry_run=args.dry_run)
            print(f"扫描 {result.scanned} 份，已就绪 {result.ready} 份，导入 {result.imported} 份，"
                  f"跳过 {result.skipped} 份，暂缓 {result.deferred} 份。论文 {result.papers} 篇，导出笔记 {result.notes} 篇。")
            for message in [*result.warnings, *result.errors]:
                print(message, file=sys.stderr)
            return int(bool(result.errors or result.deferred))
        if args.command in {"index-embeddings", "search"}:
            return _local_search_command(settings, args)
        with (nullcontext(client) if client is not None else httpx.Client(timeout=httpx.Timeout(25, connect=10))) as http:
            if args.command == "backfill":
                result = BackfillPipeline(settings, http, LocalDriveAdapter(settings.paths)).run(options)
                _print_result(result)
                return 0
            if args.command == "sync-venues":
                result = VenueSyncPipeline(settings, http).run(venue_options)
                _print_venue_result(result)
                return int(result.audit.status == "failed")
            return asyncio.run(_model_command(settings, http, args))
    except (FetchError, sqlite3.Error, ValidationError, OSError, RuntimeError, ValueError, OverflowError) as error:
        print(f"{args.command} 执行失败。{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("任务已中断。", file=sys.stderr)
        return 130


def _positive_int(value: str) -> int:
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("参数必须大于 0")
    return result


def _check_cloud_prereqs(settings: Settings, *, storage: str, dry_run: bool) -> int:
    if dry_run:
        print("dry_run")
        print("Preview mode. Model and storage credentials are optional.", file=sys.stderr)
        return 0

    missing = set()
    for route in (settings.model_routes.screen, settings.model_routes.deep_summary):
        provider = settings.providers[route.provider]
        if provider.api_key_env and not settings.provider_configured(provider):
            missing.add(provider.api_key_env)
    if storage == "gdrive-api":
        if not settings.integrations.drive_enabled:
            raise ValueError("Google Drive integration is disabled")
        missing.update(missing_drive_credentials(settings.credentials))
    if missing:
        print("missing_secrets")
        print("Skipping collection. Missing credentials: " + ", ".join(sorted(missing)), file=sys.stderr)
        return 3
    print("ready")
    print("Required credentials are configured.", file=sys.stderr)
    return 0


async def _model_command(settings: Settings, http: httpx.Client, args: argparse.Namespace) -> int:
    cloud = args.command == "daily" and args.storage == "gdrive-api"
    end_date = datetime.now(UTC).date() - timedelta(days=1) if cloud else None

    def progress(message: str) -> None:
        print(message, flush=True)

    if args.command == "daily" and args.dry_run:
        result = await DailyPipeline(settings, http).run(days=args.days, dry_run=True, today=end_date, progress=progress)
        _print_daily(result)
        return int(not result.arxiv_ok or result.hf_days_ok != args.days)

    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10)) as llm_http:
        router = build_router(settings, client=llm_http)
        storage = daily_storage(settings, http, cloud=cloud)
        if args.command == "daily":
            result = await DailyPipeline(settings, http, router, storage).run(
                days=args.days, today=end_date, exact_window=args.exact_window, progress=progress,
            )
            _print_daily(result)
            if cloud:
                if result.manifest_path is None or not (result.arxiv_ok or result.hf_days_ok):
                    return 1
                if result.status == "partial":
                    print(f"云端每日任务部分完成，已上传清单。共 {len(set(result.errors))} 项告警。", file=sys.stderr)
                return 0
            return int(not result.arxiv_ok and not result.hf_days_ok and not result.papers)
        outcomes = await SummaryPipeline(settings, http, router, storage).run(limit=args.limit, retry_failed=args.retry_failed)
    failures = sum(item.error is not None for item in outcomes)
    if any(item.budget_exceeded for item in outcomes):
        print("批量精读状态 partial（预算熔断）", file=sys.stderr)
    print(f"计划精读 {len(outcomes)} 篇，完成 {sum(item.summarized for item in outcomes)} 篇，失败 {failures} 篇。")
    for item in outcomes:
        for message in (item.error, item.warning):
            if message:
                print(message, file=sys.stderr)
    return int(bool(outcomes) and failures == len(outcomes))


def _local_search_command(settings: Settings, args: argparse.Namespace) -> int:
    path = settings.paths.sqlite_path
    if args.command == "index-embeddings":
        initialize_database(path)
        embedder = build_embedder(settings, allow_download=True)
        try:
            with closing(connect(path)) as connection, connection:
                completed = index_embeddings(connection, embedder, limit=args.limit)
        except EmbeddingUnavailable as error:
            print(f"向量索引不可用。{error}。仍可使用全文检索。", file=sys.stderr)
            return 0
        print(f"模型 {embedder.model} 已新增或刷新 {completed} 个向量。")
        return 0

    matches = []
    if path.is_file():
        with closing(connect(path, read_only=True)) as connection:
            matches = hybrid_search(connection, args.query, embedder=build_embedder(settings), limit=args.limit)
    print(f"找到 {len(matches)} 篇论文。")
    for row in matches:
        print(f"[{row['id']}] {row['title']}  {row['category'] or '待分类'}  {row['published_date'] or '日期未知'}")
    return 0


def _print_daily(result: DailyResult) -> None:
    label = "每日只读干跑" if result.run_id is None else f"每日任务 {result.run_id} ({result.status})"
    day_count = (result.end - result.start).days + 1
    print(f"{label}（UTC {result.start} 至 {result.end}）")
    arxiv_status = "成功" if result.arxiv_ok else "未完整获取"
    print(f"arXiv {arxiv_status}，{result.arxiv_count} 条。Hugging Face {result.hf_days_ok}/{day_count} 天成功，{result.hf_count} 条。")
    print(f"候选去重合并 {result.duplicates} 条，保留 {len(result.papers)} 篇。")
    for paper in result.papers[:10]:
        print(f"{paper.arxiv_id or '无 arXiv ID'}  赞 {paper.hf_upvotes}  {' '.join(paper.title.split())}")
    if result.run_id is not None:
        print(f"新增 {result.inserted}，合并 {result.merged}，初筛 {result.screened}，精读 {result.summarized}，失败 {result.failed}，PDF {result.archived}。")
    if result.manifest_path:
        print(f"云端同步清单 {result.manifest_path}")
    for error in dict.fromkeys(result.errors):
        print(error, file=sys.stderr)


def _print_venue_result(result: VenueSyncResult) -> None:
    label = "顶会只读干跑" if result.run_id is None else f"顶会同步任务 {result.run_id}"
    audit = result.audit
    print(f"{label} ({audit.status})。抓取 {audit.fetched_count} 篇，候选去重合并 {result.candidate_duplicates} 篇。")
    print("各源数量 " + "  ".join(f"{source}={count}" for source, count in result.source_counts.items()))
    for paper in result.papers[:10]:
        print(f"{paper.score:6.2f}  {paper.venue}  {paper.category}  {paper.title}")
    if result.run_id is not None:
        print(f"入库新增 {audit.inserted_count} 篇，合并 {audit.duplicate_count} 篇。"
              f"归档 PDF {audit.pdf_download_count} 份，导出笔记 {result.notes} 份。")
    for error in result.errors:
        print(error, file=sys.stderr)


def _print_result(result: BackfillResult) -> None:
    title = "只读干跑" if result.run_id is None else f"回溯任务 {result.run_id} ({result.audit.status})"
    print(f"{title}。抓取 {result.audit.fetched_count} 条，候选去重合并 {result.candidate_duplicates} 条，入选 {len(result.papers)} 篇。")
    by_year = Counter(paper.published_date.year for paper in result.papers if paper.published_date)
    by_topic = Counter(paper.category for paper in result.papers)
    print("年份（入选/配额） " + "  ".join(f"{key} {by_year[key]}/{quota}" for key, quota in result.year_targets.items()))
    print("方向（入选/配额） " + "  ".join(f"{key} {by_topic[key]}/{quota}" for key, quota in result.topic_targets.items()))
    print("Top 10 样例（按评分排序）")
    for paper in result.papers[:10]:
        title = " ".join(paper.title.split())
        print(f"{paper.score:6.2f}  {paper.published_date.year}  {paper.category}  {title}")
    if result.run_id is not None:
        audit = result.audit
        print(f"入库新增 {audit.inserted_count}，合并 {audit.duplicate_count}，归档 PDF {audit.pdf_download_count}。")
    for error in dict.fromkeys(result.errors):
        print(f"数据源或导入异常。{error}", file=sys.stderr)
