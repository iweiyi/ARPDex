from contextlib import closing
from importlib.resources import files

from arpdex import cli, config
from arpdex.db import connect, get_paper, initialize_database, insert_paper, save_paper_note, search_papers
from arpdex.models import Paper, PaperNote
from arpdex.search import EmbeddingProvider, EmbeddingUnavailable, hybrid_search, index_embeddings


class FakeEmbeddingProvider(EmbeddingProvider):
    model = "fake-multilingual"

    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(list(texts))
        return [(-1, 0) if "工具调用 旧" in text else (1, 1) if "工具调用 新" in text else (1, 0) for text in texts]


def test_v2_migration_preserves_summary_and_fts_and_adds_vectors(tmp_path):
    path = tmp_path / "v2.db"
    with closing(connect(path)) as connection, connection:
        for version in (1, 2):
            connection.executescript(files("arpdex").joinpath(f"schema_v{version}.sql").read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 2")
        paper = Paper(title="工具调用实验", source="arxiv", citation_count=19, summary_status="summarized")
        connection.execute(
            """INSERT INTO papers (id, title, source, normalized_title, dedup_fingerprint, citation_count, summary_status)
               VALUES (8, ?, 'arxiv', ?, ?, 19, 'summarized')""",
            (paper.title, paper.normalized_title, paper.dedup_fingerprint),
        )
        connection.execute(
            "INSERT INTO paper_notes (paper_id, source_version, one_sentence) VALUES (8, 'v2', ?)",
            ("中文精读内容",),
        )
    initialize_database(path)
    with closing(connect(path)) as connection, connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7
        assert get_paper(connection, 8) == paper
        assert search_papers(connection, "中文精读")[0]["id"] == 8
        assert index_embeddings(connection, FakeEmbeddingProvider()) == 1
        row = connection.execute("SELECT paper_id, dims, length(vector) FROM paper_embeddings").fetchone()
        assert tuple(row) == (8, 2, 8)
        connection.execute("DELETE FROM papers WHERE id = 8")
        assert connection.execute("SELECT count(*) FROM paper_embeddings").fetchone()[0] == 0


def test_rrf_boosts_agreement_and_ignores_stale_vectors(db):
    embedder = FakeEmbeddingProvider()
    old = insert_paper(db, Paper(title="工具调用 旧", source="arxiv"))
    agreement = insert_paper(db, Paper(title="工具调用 新", source="arxiv"))
    semantic = insert_paper(db, Paper(title="Agent orchestration", source="arxiv"))
    assert [row["id"] for row in hybrid_search(db, "工具调用", embedder=embedder)] == [old, agreement]
    assert not embedder.calls
    assert index_embeddings(db, embedder, limit=3) == 3
    assert index_embeddings(db, embedder, limit=3) == 0
    assert [row["id"] for row in hybrid_search(db, "工具调用", embedder=embedder)] == [agreement, old, semantic]
    save_paper_note(db, semantic, PaperNote(source_version="v1", one_sentence="新增了不同语义的结果"))
    assert semantic not in [row["id"] for row in hybrid_search(db, "工具调用", embedder=embedder)]
    assert index_embeddings(db, embedder, limit=1) == 1


def test_search_falls_back_to_fts_on_missing_vector_runtime(db):
    class Offline(FakeEmbeddingProvider):
        def embed(self, texts):
            raise EmbeddingUnavailable("optional dependencies unavailable")

    paper_id = insert_paper(db, Paper(title="语义索引与全文检索", source="arxiv"))
    index_embeddings(db, FakeEmbeddingProvider())
    assert hybrid_search(db, "全文检索", embedder=Offline(), limit=5)[0]["id"] == paper_id
    assert hybrid_search(db, "全文检索", embedder=None, limit=5)[0]["id"] == paper_id


def test_cli_builds_and_queries_local_index(project_root, settings, monkeypatch, capsys):
    monkeypatch.setattr(config, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(cli, "build_embedder", lambda *args, **kwargs: FakeEmbeddingProvider())
    initialize_database(settings.paths.sqlite_path)
    with closing(connect(settings.paths.sqlite_path)) as connection, connection:
        insert_paper(connection, Paper(title="研究目标检测", source="arxiv"))
    assert cli.main(["index-embeddings", "--limit", "1"]) == 0
    assert cli.main(["search", "目标检测", "--limit", "10"]) == 0
    text = capsys.readouterr().out
    assert "新增或刷新 1 个向量" in text
    assert "找到 1 篇论文" in text and "研究目标检测" in text
