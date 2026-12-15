"""Library search (blue/tools/rag.py): chunking, indexing, scoped retrieval.

ChromaDB's own embedding model is not what these test (and is not loaded:
it may need a download). A small in-memory collection with the same
get/add/delete/query/count surface stands in, scoring by shared words, so
what is tested is Blue's side: how text is cut, how a re-index replaces a
document, how folder and file scoping, per-document de-duplication and caps
behave. The real index in data/chromadb is never opened.
"""

import re

import pytest

from blue.tools import documents as docs
from blue.tools import rag


def words(text):
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


class FakeCollection:
    def __init__(self):
        self.rows = {}

    def count(self):
        return len(self.rows)

    @staticmethod
    def _match(meta, where):
        if not where:
            return True
        (key, want), = where.items()
        return meta.get(key) in want["$in"] if isinstance(want, dict) else meta.get(key) == want

    def get(self, where=None, include=None):
        ids = [i for i, (_, m) in self.rows.items() if self._match(m, where)]
        return {"ids": ids, "metadatas": [self.rows[i][1] for i in ids],
                "documents": [self.rows[i][0] for i in ids]}

    def add(self, documents, ids, metadatas):
        for doc, i, meta in zip(documents, ids, metadatas):
            assert i not in self.rows, f"duplicate id {i}"
            self.rows[i] = (doc, dict(meta))

    def delete(self, ids):
        for i in ids:
            self.rows.pop(i, None)

    def query(self, query_texts, n_results, where=None, include=None):
        q = words(query_texts[0])
        scored = sorted(
            ((1 - len(q & words(d)) / max(len(q), 1), d, m)
             for d, m in self.rows.values() if self._match(m, where)),
            key=lambda row: row[0])[:n_results]
        return {"documents": [[d for _, d, _ in scored]],
                "metadatas": [[m for _, _, m in scored]],
                "distances": [[s for s, _, _ in scored]]}


@pytest.fixture
def index(monkeypatch):
    fake = FakeCollection()
    monkeypatch.setattr(rag, "_collection", fake)
    return fake


def paragraphs(n, size=300, word="alpha"):
    return "\n\n".join(f"{word}{i} " + " ".join(["filler"] * (size // 7)) for i in range(n))


# --- chunking ---------------------------------------------------------------

def test_short_and_empty_text():
    assert rag.chunk_text("  one short note  ") == ["one short note"]
    assert rag.chunk_text("") == [] and rag.chunk_text("   \n ") == []


def test_long_text_is_cut_at_paragraphs_with_overlap_and_nothing_lost():
    text = paragraphs(12)
    chunks = rag.chunk_text(text, chunk_size=800, overlap=200)
    assert len(chunks) > 3
    assert all(len(c) <= 800 + 200 + 1 for c in chunks)
    for earlier, later in zip(chunks, chunks[1:]):
        tail = later.split(" filler")[0]
        assert later[:60] in earlier[-260:] or tail in earlier   # starts with the last one's end
    assert {w for w in words(text) if w.startswith("alpha")} <= set().union(*map(words, chunks))


def test_one_huge_paragraph_is_cut_by_words():
    text = " ".join(f"w{i}" for i in range(2000))
    chunks = rag.chunk_text(text, chunk_size=500, overlap=0)
    assert all(len(c) <= 500 for c in chunks)
    assert " ".join(chunks).split() == text.split()


# --- indexing -----------------------------------------------------------------

def test_a_document_is_indexed_with_its_folder(index):
    res = rag.index_document("x.txt", "Syllabus.pdf", doc_id="d1",
                             text=paragraphs(6), folder="Courses/DH399")
    assert res["success"] and res["chunks_indexed"] == index.count() > 1
    meta = next(iter(index.rows.values()))[1]
    assert meta["folder"] == "Courses/DH399" and meta["filename"] == "Syllabus.pdf"
    assert meta["total_chunks"] == res["chunks_indexed"]


def test_reindexing_replaces_the_old_chunks(index):
    rag.index_document("x.txt", "a.txt", doc_id="d1", text=paragraphs(8))
    rag.index_document("x.txt", "a.txt", doc_id="d1", text="now one short paragraph")
    assert index.count() == 1
    assert next(iter(index.rows.values()))[0] == "now one short paragraph"


def test_extraction_errors_and_empty_text_are_not_indexed(index):
    assert rag.index_document("x", "x", doc_id="d", text="Error: pypdf failed")["success"] is False
    assert rag.index_document("x", "x", doc_id="d", text="   ")["success"] is False
    assert index.count() == 0


def test_without_text_it_extracts_in_the_worker_and_ids_by_hash(index, monkeypatch, tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("content", encoding="utf-8")
    monkeypatch.setattr(docs, "extract_text_isolated", lambda p: "extracted words")
    res = rag.index_document(str(path), "a.txt")
    assert res["success"] and res["doc_id"] == docs.get_file_hash(str(path))


def test_no_chromadb_is_a_failure_not_a_crash(monkeypatch):
    monkeypatch.setattr(rag, "_get_collection", lambda: None)
    assert rag.index_document("x", "x", text="hello")["success"] is False
    assert rag.search("anything") == [] and rag.search_expertise("x") == []
    assert rag.remove_document("d") is False
    assert rag.get_stats()["available"] is False


def test_removing_a_document_removes_all_its_chunks(index):
    rag.index_document("a", "a.txt", doc_id="d1", text=paragraphs(6))
    rag.index_document("b", "b.txt", doc_id="d2", text="other")
    assert rag.remove_document("d1") is True
    assert {m["doc_id"] for _, m in index.rows.values()} == {"d2"}


# --- searching ----------------------------------------------------------------

def library(index):
    rag.index_document("p", "pedagogy.pdf", doc_id="p", folder="Publications",
                       text="Reigeluth instructional design theory.\n\n" + paragraphs(5, word="beta"))
    rag.index_document("c", "syllabus.pdf", doc_id="c", folder="Courses/DH399",
                       text="Week 3 reading: Reigeluth on instructional design.")
    rag.index_document("n", "notes.txt", doc_id="n", folder="",
                       text="Grocery list: milk, eggs.")


def test_search_keeps_the_best_chunk_of_each_document(index):
    library(index)
    found = rag.search("Reigeluth instructional design", max_results=5)
    names = [r["filename"] for r in found]
    assert len(names) == len(set(names)) and set(names) >= {"pedagogy.pdf", "syllabus.pdf"}
    assert found == sorted(found, key=lambda r: r["score"], reverse=True)
    assert found[0]["score"] == pytest.approx(1.0)


def test_search_can_be_scoped_to_folders(index):
    library(index)
    found = rag.search("Reigeluth instructional design", folders=["Courses/DH399"])
    assert [r["filename"] for r in found] == ["syllabus.pdf"]
    both = rag.search("Reigeluth", max_results=5, folders=["Courses/DH399", "Publications"])
    assert {r["folder"] for r in both} <= {"Courses/DH399", "Publications"}
    assert rag._folder_where([]) is None and rag._folder_where([None]) is None


def test_search_in_named_documents_returns_several_passages(index):
    library(index)
    chunks = sum(1 for _, m in index.rows.values() if m["filename"] == "pedagogy.pdf")
    found = rag.search_in_documents("beta filler", ["pedagogy.pdf"], max_results=10)
    assert chunks > 1 and len(found) == chunks       # every passage, not one per file
    assert {r["filename"] for r in found} == {"pedagogy.pdf"}
    assert rag.search_in_documents("anything", []) == []


def test_expertise_search_caps_each_document(index):
    library(index)
    found = rag.search_expertise("beta filler Reigeluth", max_chunks=8, max_per_doc=2)
    per_doc = {}
    for r in found:
        per_doc[r["filename"]] = per_doc.get(r["filename"], 0) + 1
    assert max(per_doc.values()) <= 2 and len(found) <= 8
    assert found == sorted(found, key=lambda r: r["score"], reverse=True)


def test_an_empty_index_finds_nothing(index):
    assert rag.search("x") == [] and rag.search_in_documents("x", ["a"]) == []


def test_indexing_a_folder_walks_subfolders_and_skips_the_rest(index, monkeypatch, tmp_path):
    (tmp_path / "Courses" / "DH399").mkdir(parents=True)
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "Courses" / "DH399" / "syllabus.txt").write_text("week one", encoding="utf-8")
    (tmp_path / "top.md").write_text("top level", encoding="utf-8")
    (tmp_path / "photo.png").write_bytes(b"\x89PNG")
    (tmp_path / ".hidden" / "secret.txt").write_text("no", encoding="utf-8")
    (tmp_path / "empty.txt").write_text("", encoding="utf-8")
    monkeypatch.setattr(docs, "extract_text_isolated",
                        lambda p: open(p, encoding="utf-8").read())
    result = rag.index_all_documents(str(tmp_path))
    assert (result["indexed"], result["skipped"], result["failed"]) == (2, 1, 1)
    folders = {m["filename"]: m["folder"] for _, m in index.rows.values()}
    assert folders == {"syllabus.txt": "Courses/DH399", "top.md": ""}
    assert rag.index_all_documents(str(tmp_path / "nope"))["errors"]


def test_stats_count_documents_not_chunks(index):
    library(index)
    stats = rag.get_stats()
    assert stats["total_documents"] == 3 and stats["total_chunks"] == index.count()
    assert stats["document_names"] == ["notes.txt", "pedagogy.pdf", "syllabus.pdf"]
