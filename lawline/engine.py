"""QueryEngine: orchestrates retrieval -> prompt -> generation -> cited answer."""
from __future__ import annotations
import logging, re, time
from dataclasses import dataclass, field, asdict
from .config import RetrievalConfig
from .retrieval.hybrid import HybridRetriever, RetrievalResult
from .generation.llm import LLMClient, extractive_answer
from .generation.prompts import SYSTEM_PROMPT, USER_TEMPLATE, format_context

# ------------------------------------------------------------------------------------------- retrieval coverage
# Thresholds on the cross-encoder score of the best reranked passage, chosen on 24 in-scope and 12 off-topic questions
# sent to POST /retrieve (December 2026, faiss_ft + reranker). Off-topic questions (recipes, sport, science) scored
# -10.8 to -6.3; every in-scope question scored above -2.2. In-scope questions between -2.2 and 1.0 (the sedition
# replacement, arrest of a woman at night) were the ones where two or more passages were found by more than one
# retriever. A score cannot tell a foreign-law question from an Indian one (US wire fraud scored 2.3 on Companies Act
# s.447), so jurisdiction is left to the chat prompt.
COVERAGE_NONE_BELOW = -5.0
COVERAGE_OK_FROM = 1.0
COVERAGE_AGREE_FROM = -3.0
_STOP = frozenset(("the and for are was were with what which who whom how does did can could may might should would "
                   "will shall have has had not any all this that these those from into about under over than then "
                   "there their them they you your yours mine our its it's when where why get got give gets being been "
                   "law laws legal india indian please tell explain mean means").split())


def _words(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in _STOP}


def coverage(question: str, rr: RetrievalResult) -> str:
    """How well the retrieved passages cover the question: "none", "weak" or "ok". Uses only what retrieval already
    computed (reranker scores, which retrievers found each passage) plus word overlap, so it adds no model."""
    ps = rr.passages
    if not ps:
        return "none"
    q = _words(question)
    if len(q) >= 2 and not (q & set().union(*(_words(p.chunk.text[:4000] + " " + p.chunk.citation) for p in ps))):
        return "none"                      # not one content word of the question appears in any passage (gibberish)
    if "rerank" not in rr.timings_ms:      # fact-pattern route or reranker turned off: there is no calibrated score
        return "ok"
    ranked = [p for p in ps if p.sources != ["kg-slot"] and "kg-slot" not in p.sources]
    if not ranked:
        return "weak"
    top = max(p.score for p in ranked)
    agree = sum(len(set(p.sources) - {"kg-slot"}) >= 2 for p in ranked)
    if top < COVERAGE_NONE_BELOW:
        return "none"
    if top >= COVERAGE_OK_FROM or (top >= COVERAGE_AGREE_FROM and agree >= 2):
        return "ok"
    return "weak"


@dataclass
class Answer:
    question: str
    answer: str
    citations: list[dict]
    backend: str
    model: str
    timings_ms: dict
    retrieval: RetrievalResult = field(repr=False)
    coverage: str = "ok"

    def to_dict(self) -> dict:
        d = {k: v for k, v in asdict(self).items() if k != "retrieval"}
        d["passages"] = [{"rank": p.rank, "chunk_id": p.chunk.chunk_id, "citation": p.chunk.citation,
                          "score": p.score, "sources": p.sources, "text": p.chunk.text, **p.meta} for p in self.retrieval.passages]
        return d


class QueryEngine:
    def __init__(self, retriever: HybridRetriever | None = None, llm: LLMClient | None = None, **retriever_kwargs):
        self.retriever = retriever or HybridRetriever(**retriever_kwargs)
        self.llm = llm if llm is not None else LLMClient()

    def ask(self, question: str, cfg: RetrievalConfig | None = None, use_llm: bool = True) -> Answer:
        t0 = time.perf_counter()
        rr = self.retriever.retrieve(question, cfg)
        timings = dict(rr.timings_ms)
        timings["retrieval_total"] = (time.perf_counter() - t0) * 1000
        cov = coverage(question, rr)
        backend = model = "extractive"
        resp = None
        why = "no language model is configured" if use_llm else "generation was not requested"
        if use_llm and self.llm and self.llm.available and rr.passages:
            try:
                resp = self.llm.complete(SYSTEM_PROMPT, USER_TEMPLATE.format(context=format_context(rr.passages), question=question))
            except RuntimeError as err:            # every backend failed: the cited passages are still a useful answer
                logging.getLogger("lawline").warning("language model call failed, answering extractively: %.300s", err)
                why = "the language model is unavailable right now"
        if resp:
            text, backend, model = resp.text, resp.backend, resp.model
            timings["generation"] = resp.latency_ms
            timings["llm_retries"] = len(resp.errors or [])
        else:
            text = extractive_answer(rr.passages, why, covered=cov != "none")
        cited = sorted({int(n) for grp in re.findall(r"\[((?:\d+\s*,\s*)*\d+)\]", text) for n in re.split(r"\s*,\s*", grp)})
        citations = [{"n": p.rank, "citation": p.chunk.citation, "chunk_id": p.chunk.chunk_id, "used": p.rank in cited}
                     for p in rr.passages]
        timings["total"] = (time.perf_counter() - t0) * 1000
        return Answer(question, text, citations, backend, model, timings, rr, cov)
