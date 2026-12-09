from datetime import date

import pytest
import yaml

from arpdex.models import Paper, PaperNote
from arpdex.obsidian import export_note
from arpdex.storage import LocalDriveAdapter, sanitize_filename


@pytest.mark.parametrize(("original", "expected"), [
    ('A:<B>/C\\D|EF?*"\x01.', "A__B__C_D_EF____"),
    ("  multi  word.  ", "multi_word"),
    ("..", "_"),
    ("con.txt", "_con.txt"),
    ("COM¹", "_COM1"),
    ("NUL", "_NUL"),
])
def test_windows_filename_cleaning(original, expected):
    assert sanitize_filename(original) == expected


def test_filename_limit_counts_windows_utf16_units():
    assert sanitize_filename("智能😀😀论文", max_length=5) == "智能😀"
    assert sanitize_filename("CONFERENCE", max_length=3) == "_CO"


def test_pdf_archive_uses_sanitized_template_and_replaces_same_file(tmp_path, settings):
    source = tmp_path / "original.pdf"
    source.write_bytes(b"%PDF-1.7\nfirst")
    paper = Paper(
        title="Tool: Memory?", authors=["Ada Lovelace"], published_date=date(2026, 6, 1), category="../llm_agents",
        source="arxiv", arxiv_id="hep-th/9901001v2",
    )
    adapter = LocalDriveAdapter(settings.paths)
    target = adapter.archive_pdf(source, paper)
    assert target.relative_to(settings.paths.gdrive_dir).as_posix() == (
        "PDFs/2026/_llm_agents/2026_Ada_Lovelace_Tool__Memory__hep-th_9901001.pdf"
    )
    assert target.read_bytes() == b"%PDF-1.7\nfirst"
    source.write_bytes(b"%PDF-1.7\nupdated")
    assert adapter.archive_pdf(source, paper) == target
    assert target.read_bytes() == source.read_bytes()
    assert list(target.parent.iterdir()) == [target]


def test_obsidian_yaml_fields_chinese_sections_and_idempotent_export(settings):
    paper = Paper(
        title='工具调用: "记忆" #测试\n---\n第二行', authors=["Li: Ming", "王五"], published_date=date(2026, 6, 1),
        venue="ACL", arxiv_id="2606.01234v2", score=86, category="llm_agents", tags=["推理", "yes"],
        code_url="https://example.org/repo", pdf_path=str(settings.paths.gdrive_dir / "with space.pdf"), source="arxiv",
    )
    adapter = LocalDriveAdapter(settings.paths)
    note = PaperNote(source_version="v2", one_sentence="改善长程推理。", related_topics=["工具调用", "任务规划"])
    target = export_note(adapter, paper, note)
    assert target.relative_to(settings.paths.obsidian_dir).as_posix() == "Papers/2026/2606.01234.md"
    markdown = target.read_text(encoding="utf-8")
    assert markdown.startswith("---\n")
    header, body = markdown.removeprefix("---\n").split("\n---\n", 1)
    assert yaml.safe_load(header) == {
        "title": paper.title, "authors": ["Li: Ming", "王五"], "published_date": "2026-06-01", "venue": "ACL",
        "arxiv_id": "2606.01234", "score": 86, "category": "llm_agents", "tags": ["推理", "yes"],
        "code_url": "https://example.org/repo", "pdf_path": paper.pdf_path, "read_status": "unread", "source": "arxiv",
        "summary_status": "pending",
    }
    for heading in ("一句话核心结论", "研究问题", "核心方法", "关键实验与数据", "局限性与启发", "相关主题双链"):
        assert f"## {heading}\n" in body
    assert "[[工具调用]]" in body and "[[任务规划]]" in body
    assert export_note(adapter, paper, note) == target
    assert target.read_text(encoding="utf-8") == markdown
    updated = PaperNote(source_version="v3", one_sentence="覆盖之前的笔记。")
    assert export_note(adapter, paper, updated) == target
    assert "覆盖之前的笔记。" in target.read_text(encoding="utf-8")
    assert list(target.parent.iterdir()) == [target]
