"""A generation: the documents taken in since the base corpus was built, stored so they can be served beside it.

The base corpus and its indices are never rewritten. A generation holds only what changed (new documents and the
current wording of amended ones), the vectors of their chunks, the ids of the base documents they supersede, and a
BM25 index and knowledge graph rebuilt over base + changes (twelve seconds; their statistics depend on the whole
collection, so they cannot be patched). Loading is: base chunks minus the superseded documents plus the generation's
chunks; the FAISS index gets the same edit in memory.

Because the base stays as it was measured, the published benchmark stays true of it, the pinned assets stay
byte-identical, and undoing an update is moving one pointer back (lawline.updates.store.set_current).
"""
from __future__ import annotations
import hashlib, json, re, shutil
from pathlib import Path
import numpy as np
from ..data.chunking import chunk_document
from ..data.schema import Chunk, Document, read_jsonl, write_jsonl
from . import store

_WS = re.compile(r"\s+")


def doc_hash(text: str) -> str:
    """Identity of a wording. Two texts that differ only in white space are the same provision."""
    return hashlib.sha256(_WS.sub(" ", text or "").strip().encode("utf-8")).hexdigest()[:32]


def base_fingerprint(chunks) -> dict:
    """What a generation was built on. A generation is only ever applied to the base it was built on."""
    h = hashlib.sha1()
    for c in chunks:
        h.update(c.chunk_id.encode("utf-8")); h.update(b"\n")
    return {"chunks": len(chunks), "ids_sha1": h.hexdigest()}


class Overlay:
    def __init__(self, path):
        self.dir = Path(path)
        with open(self.dir / "manifest.json", encoding="utf-8") as f:
            self.manifest = json.load(f)
        self.name = self.manifest["generation"]

    @staticmethod
    def resolve(which) -> "Overlay | None":
        """"auto" = the generation an installation currently serves (none when updates are switched off or nothing
        has been promoted); a path = that generation; None = the base corpus alone."""
        if not which:
            return None
        if which == "auto":
            name = store.current() if store.enabled() else None
            return Overlay(store.generation_dir(name)) if name else None
        return Overlay(which)

    def mismatch(self, base_fp: dict, faiss_tag: str, embed_model: str, dim: int) -> str | None:
        """Why this generation cannot be applied to what was loaded, or None when it can."""
        m = self.manifest
        if m["base"] != base_fp:
            return f"it was built on a base of {m['base']['chunks']} chunks, and {base_fp['chunks']} different ones are loaded"
        if m["dim"] != dim or m["faiss_tag"] != faiss_tag or Path(m["embed_model"]).name != Path(str(embed_model)).name:
            return f"its vectors come from {Path(m['embed_model']).name} (index faiss_{m['faiss_tag']}), not from the encoder in use"
        return None

    def docs(self) -> list[dict]:
        return list(read_jsonl(self.dir / "docs.jsonl"))

    def chunks(self) -> list[Chunk]:
        return [Chunk.from_dict(d) for d in read_jsonl(self.dir / "chunks.jsonl")]

    def vectors(self) -> np.ndarray:
        return np.load(self.dir / "vectors.npy")

    def _json(self, name: str, default):
        return store.read_json(self.dir / name, default)

    def superseded(self) -> set[str]:
        return set(self._json("superseded.json", []))

    def hashes(self) -> dict[str, str]:
        return self._json("hashes.json", {})

    def updated(self) -> dict[str, dict]:
        """doc_id -> {kind: added | amended, date, run_id, source}: what the API shows next to a passage."""
        return self._json("updated.json", {})

    def merge(self, base_chunks: list[Chunk], faiss_index) -> list[Chunk]:
        """The chunk list to serve. `faiss_index` (already loaded from the base) is edited in memory to match."""
        gone = self.superseded()
        mine, vecs = self.chunks(), self.vectors()
        if len(mine) != vecs.shape[0]:
            raise ValueError(f"{self.dir}: {len(mine)} chunks but {vecs.shape[0]} vectors")
        if gone:
            faiss_index.remove(i for i, cid in enumerate(faiss_index.ids) if cid.split("#c")[0] in gone)
            base_chunks = [c for c in base_chunks if c.doc_id not in gone]
        faiss_index.add([c.chunk_id for c in mine], vecs)
        live = base_chunks + mine
        if len({c.chunk_id for c in live}) != len(live):
            raise ValueError(f"{self.dir}: a chunk id occurs twice after merging; the generation does not belong to this base")
        return live


def build_generation(name: str, base_chunks: list[Chunk], base_corpus, docs: dict[str, dict], parent: Overlay | None,
                     embedder, faiss_tag: str, embed_model: str, meta: dict | None = None, log=print) -> Overlay:
    """Write generation `name`. `docs` is every document of the generation by id: those carried over from `parent`
    and those this run adds or amends (each a corpus document dict whose extra.update says which and when).
    `base_corpus` is the base corpus file (or its documents), needed for the knowledge graph."""
    from ..index.bm25_index import BM25Index
    from ..index.knowledge_graph import LegalKG
    final = store.generation_dir(name)
    tmp = final.with_name(name + ".building")
    shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
    base_docs = {c.doc_id for c in base_chunks}
    gone = sorted(base_docs & set(docs))

    # Chunks and vectors. A document whose wording is as it was in the parent keeps the vectors computed then.
    old_hash = parent.hashes() if parent else {}
    old: dict[str, list[tuple[Chunk, np.ndarray]]] = {}
    if parent:
        pv = parent.vectors()
        for i, c in enumerate(parent.chunks()):
            old.setdefault(c.doc_id, []).append((c, pv[i]))
    chunks: list[Chunk] = []; vecs: list[np.ndarray | None] = []; hashes = {}; updated = {}
    for doc_id, d in docs.items():
        hashes[doc_id] = h = doc_hash(d["text"])
        if (d.get("extra") or {}).get("update"):
            updated[doc_id] = d["extra"]["update"]
        if old_hash.get(doc_id) == h and doc_id in old:
            for c, v in old[doc_id]:
                chunks.append(c); vecs.append(v)
        else:
            for c in chunk_document(Document.from_dict(d)):
                chunks.append(c); vecs.append(None)
    todo = [i for i, v in enumerate(vecs) if v is None]
    if todo:
        log(f"embedding {len(todo):,} new chunks ({len(vecs) - len(todo):,} reused)")
        new = embedder.encode_passages([chunks[i].text for i in todo])
        for i, v in zip(todo, new):
            vecs[i] = v
    matrix = np.stack(vecs).astype("float32") if vecs else np.zeros((0, embedder.dim), dtype="float32")

    live = [c for c in base_chunks if c.doc_id not in set(gone)] + chunks
    log(f"rebuilding BM25 and the knowledge graph over {len(live):,} chunks")
    BM25Index.build([c.chunk_id for c in live], [c.text for c in live]).save(tmp / "bm25")
    hidden = set(gone)
    rows = read_jsonl(base_corpus) if isinstance(base_corpus, (str, Path)) else base_corpus
    def live_docs():
        for d in rows:
            if (d["doc_id"] if isinstance(d, dict) else d.doc_id) not in hidden:
                yield d
        yield from docs.values()
    kg = LegalKG.build(live_docs(), live); kg.save(tmp / "kg")

    write_jsonl(tmp / "docs.jsonl", (json.dumps(d, ensure_ascii=False) for d in docs.values()))
    write_jsonl(tmp / "chunks.jsonl", (c.to_json() for c in chunks))
    np.save(tmp / "vectors.npy", matrix)
    store.write_json(tmp / "superseded.json", gone)
    store.write_json(tmp / "hashes.json", hashes)
    store.write_json(tmp / "updated.json", updated)
    kinds = [u.get("kind") for u in updated.values()]
    store.write_json(tmp / "manifest.json", {
        "generation": name, "parent": parent.name if parent else None, "created_at": store.iso(),
        "base": base_fingerprint(base_chunks), "faiss_tag": faiss_tag, "embed_model": str(embed_model), "dim": int(matrix.shape[1]),
        "counts": {"documents": len(docs), "chunks": len(chunks), "added": kinds.count("added"), "amended": kinds.count("amended"),
                   "superseded_base_documents": len(gone), "chunks_embedded": len(todo), "chunks_reused": len(vecs) - len(todo)},
        "live": {"documents": len(base_docs) - len(gone) + len(docs), "chunks": len(live), "kg": kg.stats()},
        **(meta or {})})
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)                      # the directory appears complete or not at all
    return Overlay(final)


def prune(keep: int = 3) -> list[str]:
    """Delete old generations, keeping the one being served, its ancestors up to `keep` in all, and anything newer."""
    cur = store.current()
    names = store.generations()
    if cur is None or cur not in names:
        return []
    chain, n = [], cur
    while n and len(chain) < keep:
        chain.append(n)
        n = (store.read_json(store.generation_dir(n) / "manifest.json", {}) or {}).get("parent")
    removed = []
    for name in names:
        if name not in chain and name < cur:
            shutil.rmtree(store.generation_dir(name), ignore_errors=True); removed.append(name)
    return removed
