"""Shared fakes for the tests of lawline.updates: a deterministic embedder, a tiny index directory built from the
conftest corpus, an isolated updates directory, and sources that answer from memory. No network, no model files."""
from __future__ import annotations
import hashlib, json, re
from pathlib import Path
import numpy as np
import pytest
from lawline.data.schema import Document

FIXTURES = Path(__file__).parent
TAG, MODEL = "t", "fake-embedder"


class FakeEmbedder:
    """Hashed bag of words in 32 dimensions, unit length. Same text, same vector; shared words, nearby vectors."""
    dim = 32

    def __init__(self):
        self.encoded = 0                       # passages encoded so far: lets a test see which vectors were reused

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype="float32")
        for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % self.dim] += 1.0
        n = np.linalg.norm(v)
        if n == 0:
            v[0] = 1.0; n = 1.0
        return v / n

    def encode_passages(self, texts, show_progress=False):
        self.encoded += len(texts)
        return np.stack([self._vec(t) for t in texts]).astype("float32") if texts else np.zeros((0, self.dim), "float32")

    def encode_queries(self, texts):
        return np.stack([self._vec(t) for t in texts]).astype("float32")


def build_index(index_dir: Path, chunks, corpus, embedder: FakeEmbedder, tag: str = TAG) -> Path:
    """faiss_<tag>, bm25 and kg over the given chunks, as scripts/build_indices.py lays them out."""
    from lawline.index.bm25_index import BM25Index
    from lawline.index.faiss_index import FaissIndex
    from lawline.index.knowledge_graph import LegalKG
    index_dir = Path(index_dir)
    FaissIndex.build([c.chunk_id for c in chunks], embedder.encode_passages([c.text for c in chunks])).save(index_dir / f"faiss_{tag}")
    BM25Index.build([c.chunk_id for c in chunks], [c.text for c in chunks]).save(index_dir / "bm25")
    LegalKG.build(corpus, chunks).save(index_dir / "kg")
    return index_dir


@pytest.fixture
def upd_env(tmp_path, monkeypatch):
    """Every test gets its own updates directory and inbox, and the status register is re-read around it."""
    from lawline.updates import status
    d = tmp_path / "updates"; inbox = tmp_path / "inbox"
    monkeypatch.setenv("LAWLINE_UPDATES_DIR", str(d))
    monkeypatch.setenv("LAWLINE_INBOX_DIR", str(inbox))
    monkeypatch.setenv("LAWLINE_FAISS_TAG", TAG)
    monkeypatch.setenv("LAWLINE_EMBED_MODEL", MODEL)
    monkeypatch.delenv("LAWLINE_UPDATES", raising=False)
    monkeypatch.delenv("LAWLINE_UPDATE_CADENCE", raising=False)
    status.reload()
    yield d
    status.reload()


@pytest.fixture
def fake_embedder(monkeypatch):
    """The fake embedder, also returned by get_embedder wherever HybridRetriever asks for one."""
    import lawline.retrieval.hybrid as hybrid
    emb = FakeEmbedder()
    monkeypatch.setattr(hybrid, "get_embedder", lambda name=None: emb)
    return emb


@pytest.fixture
def tiny_index(tmp_path, tiny_chunks, tiny_corpus_path):
    return build_index(tmp_path / "indices", tiny_chunks, tiny_corpus_path, FakeEmbedder())


def statute(act: str, section: str, title: str, text: str, **extra) -> Document:
    from lawline.data.ingest import slug
    return Document(doc_id=f"statute::{slug(act)}::{section}", doc_type="statute", source="t", act=act, section=section,
                    title=f"{section}. {title} — {act}", text=text, extra=dict(extra))


def judgment(key: str, title: str, text: str) -> Document:
    return Document(doc_id=f"case::sc::{key}", doc_type="case", source="SCR/aws-open-data", title=title, text=text,
                    court="Supreme Court of India", year=2026, date="2026-03-02")


def read_fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def ic_http(url: str, **kw) -> bytes:
    """Answers lawline.updates.sources.http_get from the two saved India Code responses."""
    if "f.act_id=AC_CEN_2_33_202615_1793781495664" in url:
        return read_fixture("indiacode_sections_bankers_books_2026.json")
    if "f.act_id=" in url:                          # sections of any other Act: none published yet
        return json.dumps({"_embedded": {"searchResult": {"_embedded": {"objects": []}, "page": {"totalPages": 1}}}}).encode()
    if "f.date_act_year=2026" in url:
        return read_fixture("indiacode_acts_2026.json")
    return json.dumps({"_embedded": {"searchResult": {"_embedded": {"objects": []}, "page": {"totalPages": 1}}}}).encode()
