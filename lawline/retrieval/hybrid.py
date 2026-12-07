"""Hybrid retriever: FAISS (semantic) + BM25 (lexical) + KG (entity) -> RRF -> cross-encoder rerank."""
from __future__ import annotations
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from ..config import RetrievalConfig, INDEX_DIR, CHUNKS_PATH, BASE_EMBEDDING_MODEL, ROUTE_WORDS, SHORT_QUERY_WORDS
from dataclasses import replace as _replace
from ..data.chunking import load_chunks
from ..data.schema import Chunk
from ..index.embedder import get_embedder
from ..index.faiss_index import FaissIndex
from ..index.bm25_index import BM25Index
from ..index.knowledge_graph import LegalKG
from .fusion import rrf
from .reranker import get_reranker
from ..updates.status import passage_meta


@dataclass
class RetrievedPassage:
    chunk: Chunk
    score: float
    sources: list[str]            # which retrievers surfaced it
    rank: int
    meta: dict = field(default_factory=dict)    # `status` when the provision is not in force, `updated` when it came through an update


@dataclass
class RetrievalResult:
    passages: list[RetrievedPassage]
    timings_ms: dict[str, float] = field(default_factory=dict)
    per_retriever: dict[str, list[str]] = field(default_factory=dict)
    fused: list[str] = field(default_factory=list)


class HybridRetriever:
    def __init__(self, index_dir: Path = INDEX_DIR, faiss_tag: str = "base", embed_model: str = BASE_EMBEDDING_MODEL,
                 chunks: list[Chunk] | None = None, load_reranker: bool = True, overlay=None):
        """overlay: None serves the base corpus as built (what every evaluation measures). "auto" also applies the
        generation of updates this installation has promoted, a path applies that generation (lawline.updates)."""
        self.chunks = chunks or load_chunks(CHUNKS_PATH)
        self.embedder = get_embedder(embed_model)
        self.faiss = FaissIndex.load(index_dir / f"faiss_{faiss_tag}")
        self.overlay, self.updated = None, {}
        ov = None
        if overlay:
            from ..updates.overlay import Overlay, base_fingerprint
            ov = Overlay.resolve(overlay)
            why = ov.mismatch(base_fingerprint(self.chunks), faiss_tag, embed_model, self.embedder.dim) if ov else None
            if why:                                                          # serve the base rather than a mixture
                logging.getLogger("lawline").warning("updates in %s are not applied: %s", ov.dir, why)
                ov = None
        if ov:
            self.chunks = ov.merge(self.chunks, self.faiss)                  # hides superseded wordings, adds the new documents
            self.overlay, self.updated = ov.manifest, ov.updated()
        self.by_id = {c.chunk_id: c for c in self.chunks}
        self.bm25 = BM25Index.load((ov.dir if ov else index_dir) / "bm25")
        self.kg = LegalKG.load((ov.dir if ov else index_dir) / "kg")
        self.reranker = get_reranker() if load_reranker else None
        self._type_masks: dict[tuple, tuple] = {}
        self.doc_types = frozenset(c.doc_type for c in self.chunks)          # the only values a doc_types filter can name
        if self.faiss.index.d != self.embedder.dim:
            raise ValueError(f"faiss_{faiss_tag} holds {self.faiss.index.d}-dimensional vectors but {embed_model} produces "
                             f"{self.embedder.dim}: LAWLINE_FAISS_TAG and LAWLINE_EMBED_MODEL do not belong together")
        # The chunk file and the indices are built together and must be fetched together. A host that mixes two
        # versions (say, new chunks with an older FAISS index) still starts, but retrieves from a partial corpus.
        self.index_sizes = {"chunks": len(self.chunks), "faiss": self.faiss.index.ntotal, "bm25": len(self.bm25.ids)}
        unknown = {"faiss": sum(i not in self.by_id for i in self.faiss.ids), "bm25": sum(i not in self.by_id for i in self.bm25.ids),
                   "kg": sum(i not in self.by_id for ids in self.kg.node_chunks.values() for i in ids)}
        if len(set(self.index_sizes.values())) > 1 or any(unknown.values()):
            logging.getLogger("lawline").warning("chunk file and indices were not built together: sizes %s, ids missing from the chunk file %s",
                                                 self.index_sizes, unknown)
        # Each index keeps its own copy of every chunk id (16 MB each at 204k chunks); point them at the strings the chunks hold.
        for ids in (self.faiss.ids, self.bm25.ids, *self.kg.node_chunks.values()):
            ids[:] = [self.by_id[i].chunk_id if i in self.by_id else i for i in ids]

    def type_masks(self, types: tuple):
        """(bm25 boolean mask, faiss allowed-id array) for a document-type restriction; cached."""
        if types not in self._type_masks:
            import numpy as np
            tset = set(types)
            bm = np.array([self.by_id[c].doc_type in tset if c in self.by_id else False for c in self.bm25.ids])
            fa = np.array([i for i, c in enumerate(self.faiss.ids) if c in self.by_id and self.by_id[c].doc_type in tset], dtype="int64")
            self._type_masks[types] = (bm, fa)
        return self._type_masks[types]

    def retrieve(self, query: str, cfg: RetrievalConfig | None = None) -> RetrievalResult:
        cfg = cfg or RetrievalConfig()
        route = "question"
        if cfg.auto_route and len(query.split()) > ROUTE_WORDS and cfg.use_faiss:
            # Narrative fact patterns: lexical overlap with procedural boilerplate misleads BM25 and the generic
            # cross-encoder (ablation on the v1 corpus: R@5 0.325 dense-only vs 0.023 hybrid+rerank); use the legal-tuned dense retriever.
            cfg = _replace(cfg, use_bm25=False, use_kg=False, use_reranker=False)
            route = "narrative"
        rankings, timings = {}, {}
        timings["route"] = 1.0 if route == "narrative" else 0.0
        types = tuple(sorted(set(cfg.doc_types) & self.doc_types))    # canonical, so junk, duplicates and order cannot mint cache entries
        if cfg.doc_types and not types:                               # the filter names no document type this corpus holds
            return RetrievalResult([], timings)
        bm_mask, fa_allowed = self.type_masks(types) if types else (None, None)
        def keep(ranked):                               # KG results are filtered after the fact (cheap, small)
            if not types:
                return ranked[:cfg.top_k_each]
            return [(c, s) for c, s in ranked if c in self.by_id and self.by_id[c].doc_type in types][:cfg.top_k_each]
        if cfg.use_faiss:
            t = time.perf_counter()
            qv = self.embedder.encode_queries([query])
            timings["embed"] = (time.perf_counter() - t) * 1000
            t = time.perf_counter()
            if route == "narrative" and not types and {"statute", "case"} <= self.doc_types:
                # A long narrative with no scope chosen may be a fact pattern (the user wants the provisions that
                # apply) or the facts of a case (the user wants the judgment). One list over everything answers only
                # the second: thousands of judgments read like any narrative and crowd every provision out. So the
                # provisions and the judgments are ranked separately and returned alternately, a provision first.
                # A caller who names a scope gets that scope; the benchmark's fact-pattern task is scored that way
                # (its gold label names statutes), which the Retrieval Lab's "Statutes" scope reproduces.
                s = self.faiss.search(qv, cfg.top_k_each, allowed=self.type_masks(("statute",))[1])[0]
                c = self.faiss.search(qv, cfg.top_k_each, allowed=self.type_masks(("case",))[1])[0]
                rankings["faiss"] = [x for pair in zip(s, c) for x in pair] + s[len(c):] + c[len(s):]
                timings["mixed"] = 1.0
            else:
                rankings["faiss"] = self.faiss.search(qv, cfg.top_k_each, allowed=fa_allowed)[0]
            timings["faiss"] = (time.perf_counter() - t) * 1000
        if cfg.use_bm25:
            t = time.perf_counter()
            rankings["bm25"] = self.bm25.search(query, cfg.top_k_each, mask=bm_mask)
            timings["bm25"] = (time.perf_counter() - t) * 1000
        if cfg.use_kg:
            t = time.perf_counter()
            rankings["kg"] = keep(self.kg.retrieve(query, cfg.top_k_each * (8 if types else 1)))
            timings["kg"] = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        weights = dict(cfg.weights)
        if rankings.get("kg") and rankings["kg"][0][1] >= 0.9:
            weights["kg"] = weights.get("kg", 1.0) * cfg.kg_confident_boost
        fused = rrf(rankings, k=cfg.rrf_k, weights=weights) if len(rankings) > 1 else \
            [(d, s) for d, s in next(iter(rankings.values()), [])]
        timings["fusion"] = (time.perf_counter() - t) * 1000
        src = {}
        for name, ranked in rankings.items():
            for cid, _ in ranked:
                src.setdefault(cid, []).append(name)
        cand_n = cfg.top_k_each if cfg.use_reranker else cfg.final_k
        candidates = [(cid, s) for cid, s in fused[:cand_n] if cid in self.by_id]
        if cfg.use_reranker and self.reranker and candidates:
            t = time.perf_counter()
            reranked = self.reranker.rerank(query, [(cid, self.by_id[cid].text) for cid, _ in candidates], cfg.final_k)
            timings["rerank"] = (time.perf_counter() - t) * 1000
            final = reranked
        else:
            final = candidates[:cfg.final_k]
        # Guaranteed slot: for short questions an exact KG match (e.g. "anticipatory bail" -> BNSS s.482, whose text never
        # contains the word) is kept even when lexical/dense consensus and the generic reranker drop it. Offline evaluation
        # showed this is neutral on the benchmark (v1 corpus: macro R@5 0.725 -> 0.724) while fixing such vocabulary-gap queries.
        if cfg.kg_guarantee_slot and rankings.get("kg") and rankings["kg"][0][1] >= 0.9 and len(query.split()) <= SHORT_QUERY_WORDS:
            top_cid = rankings["kg"][0][0]
            top_doc = top_cid.split("#c")[0]
            if top_cid in self.by_id and not any(c.split("#c")[0] == top_doc for c, _ in final):
                final = final[:max(0, cfg.final_k - 1)] + [(top_cid, rankings["kg"][0][1])]
                src.setdefault(top_cid, []).append("kg-slot")
        passages = [RetrievedPassage(self.by_id[cid], float(s), src.get(cid, []), i + 1, passage_meta(self.by_id[cid], self.updated)) for i, (cid, s) in enumerate(final)]
        return RetrievalResult(passages, timings, {k: [c for c, _ in v] for k, v in rankings.items()}, [c for c, _ in fused])
