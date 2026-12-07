"""The checks a generation must pass before it is served.

1. Integrity: the chunk list and the three indices describe the same collection, and the new vectors are usable.
2. No regression: the frozen benchmark queries (all 1,810 unless a sample is asked for) are run through the retriever
   exactly as it would be served, once on the base corpus alone and once with the generation applied. Macro Recall@5
   over the four tasks may not fall by more than the tolerance, and the queries that changed from found to missed (and
   the other way) are listed by id. Both figures come from the same queries, the same code and the same settings, so
   the comparison is like for like. Neither is the published benchmark figure: that one is computed offline from
   longer ranked lists (lawline.eval.run_ablation), this one from the ten passages the live system returns.
3. Reachability: a sample of the added documents must each come back for a query made from its own heading. This
   shows they were indexed by every retriever; it says nothing about quality.
4. Probes: where the person approving a statute change attached questions to a provision, each must retrieve it.
   The benchmark asks nothing about a provision that did not exist when it was written; a probe does.

New judgments compete with the documents the benchmark asks for, so a small drop is expected and is the price of
coverage; the tolerance says how much is acceptable without a person looking at it.
"""
from __future__ import annotations
import random
import numpy as np
from ..config import RetrievalConfig
from . import store

SEED = 13
VERSION = 2          # bump when retrieval behaviour changes, so a base figure cached under the old behaviour is not reused
TOLERANCE = 0.02
REACHABLE = 0.9


def sample_gold(n: int | None, seed: int = SEED) -> list[dict]:
    """The same queries every time: an equal share of each task (the benchmark figure is a macro average)."""
    from ..eval.gold import load_gold
    gold = load_gold()
    if not n or n >= len(gold):
        return gold
    by_task: dict[str, list[dict]] = {}
    for g in gold:
        by_task.setdefault(g["task"], []).append(g)
    rng = random.Random(seed)
    out = []
    for task in sorted(by_task):
        rows = sorted(by_task[task], key=lambda g: g["qid"])
        out += rng.sample(rows, min(len(rows), max(1, n // len(by_task))))
    return out


def measure(retriever, gold: list[dict]) -> dict:
    """Recall@5 per task and their mean, at document level, from the ten passages the serving configuration returns."""
    from ..eval.metrics import dedupe_docs, recall_at_k
    per: dict[str, list[float]] = {}; hits: dict[str, int] = {}
    for g in gold:
        types = tuple((g.get("meta") or {}).get("doc_types", ()))
        rr = retriever.retrieve(g["query"], RetrievalConfig(final_k=10, doc_types=types))
        ranked = dedupe_docs([p.chunk.chunk_id for p in rr.passages])
        r = recall_at_k(ranked, set(g["relevant"]), 5)
        per.setdefault(g["task"], []).append(r); hits[g["qid"]] = int(r > 0)
    tasks = {t: round(float(np.mean(v)), 4) for t, v in sorted(per.items())}
    return {"tasks": tasks, "macro_R@5": round(float(np.mean(list(tasks.values()))), 4) if tasks else 0.0, "queries": len(gold), "hits": hits}


def integrity(retriever, overlay) -> list[str]:
    problems = []
    sizes = retriever.index_sizes
    if len(set(sizes.values())) != 1:
        problems.append(f"the chunk list and the indices differ in size: {sizes}")
    ids = {c.chunk_id for c in retriever.chunks}
    if len(ids) != len(retriever.chunks):
        problems.append("a chunk id occurs twice")
    for name, have in (("faiss", retriever.faiss.ids), ("bm25", retriever.bm25.ids)):
        missing = sum(i not in ids for i in have)
        if missing:
            problems.append(f"{missing} ids in the {name} index are not in the chunk list")
    v = overlay.vectors()
    if len(v):
        if not np.isfinite(v).all():
            problems.append("the new vectors contain values that are not finite")
        elif np.abs(np.linalg.norm(v, axis=1) - 1).max() > 1e-3:
            problems.append("the new vectors are not unit length, so inner product is not cosine similarity")
    gone = overlay.superseded()
    if gone:                                   # an amended document must be served in its new wording only
        want: dict[str, int] = {}
        for c in overlay.chunks():
            if c.doc_id in gone:
                want[c.doc_id] = want.get(c.doc_id, 0) + 1
        have: dict[str, int] = {}
        for c in retriever.chunks:
            if c.doc_id in gone:
                have[c.doc_id] = have.get(c.doc_id, 0) + 1
        if have != want:
            problems.append("chunks of a superseded wording are still being served")
    return problems


def reachable(retriever, docs: list[dict], sample: int = 40, seed: int = SEED) -> dict:
    """Share of sampled added documents found among the first ten passages for a query made from their own heading."""
    from ..eval.metrics import dedupe_docs
    rows = sorted(docs, key=lambda d: d["doc_id"])
    rows = random.Random(seed).sample(rows, min(sample, len(rows)))
    hits, missed = 0, []
    for d in rows:
        q = f"{d['title']}" if d["doc_type"] == "case" else f"{d.get('act') or ''} section {d.get('section') or ''} {d['title'].split(' — ')[0]}"
        rr = retriever.retrieve(q[:300], RetrievalConfig(final_k=10, use_reranker=False, auto_route=False))
        if d["doc_id"] in dedupe_docs([p.chunk.chunk_id for p in rr.passages]):
            hits += 1
        else:
            missed.append(d["doc_id"])
    return {"checked": len(rows), "found": hits, "share": round(hits / len(rows), 3) if rows else 1.0, "missed": missed[:10]}


def base_figure(make_base, gold: list[dict], key: str) -> dict:
    """The base measurement depends only on the base corpus and the sample, so it is computed once and kept."""
    f = store.root() / "cache" / f"gate-base-{key}.json"
    got = store.read_json(f)
    if got and got.get("queries") == len(gold):
        return got
    got = measure(make_base(), gold)
    store.write_json(f, got)
    return got


def probes(retriever, docs: list[dict]) -> dict:
    """Questions an approver attached to a provision ("probes"): each must bring that provision back in the first ten
    passages. The benchmark cannot see a new provision, because none of its questions is about one; a probe can."""
    from ..eval.metrics import dedupe_docs
    asked, failed = 0, []
    for d in docs:
        for q in (d.get("extra") or {}).get("probes") or []:
            asked += 1
            rr = retriever.retrieve(q, RetrievalConfig(final_k=10))
            if d["doc_id"] not in dedupe_docs([p.chunk.chunk_id for p in rr.passages]):
                failed.append({"question": q, "expected": d["doc_id"]})
    return {"asked": asked, "failed": failed}


def run(make_live, make_base, overlay, new_docs: list[dict], n: int | None = None, tolerance: float = TOLERANCE, amended=frozenset(), log=print) -> dict:
    """make_live / make_base: () -> HybridRetriever with and without the generation. Returns the verdict with its evidence.
    n=None runs the whole benchmark; a number takes that many queries, an equal share of each task."""
    live = make_live()
    out: dict = {"passed": False, "tolerance": tolerance, "problems": integrity(live, overlay)}
    if out["problems"]:
        out["reason"] = "integrity: " + "; ".join(out["problems"])
        return out
    gold = sample_gold(n)
    fp = overlay.manifest["base"]["ids_sha1"][:12]
    log(f"gate: {len(gold)} benchmark queries on the base corpus and on the updated one")
    base = base_figure(make_base, gold, f"{fp}-{overlay.manifest['faiss_tag']}-{len(gold)}-{VERSION}")
    new = measure(live, gold)
    lost = sorted(q for q, h in base["hits"].items() if h and not new["hits"].get(q))
    gained = sorted(q for q, h in new["hits"].items() if h and not base["hits"].get(q))
    out["base"] = {k: v for k, v in base.items() if k != "hits"}
    out["updated"] = {k: v for k, v in new.items() if k != "hits"}
    out["change"] = round(new["macro_R@5"] - base["macro_R@5"], 4)
    out["flipped"] = {"lost": len(lost), "gained": len(gained), "lost_queries": lost[:60], "gained_queries": gained[:60]}
    # a benchmark question whose answer was itself reworded can legitimately change; it is listed, not hidden
    out["benchmark_targets_amended"] = sorted({g["qid"] for g in gold if set(g["relevant"]) & set(amended)})[:60]
    out["reachability"] = reachable(live, new_docs)
    out["probes"] = probes(live, new_docs)
    if out["change"] < -tolerance:
        out["reason"] = f"macro Recall@5 fell by {-out['change']:.3f}, more than the {tolerance:.3f} allowed"
    elif out["reachability"]["share"] < REACHABLE:
        out["reason"] = f"only {out['reachability']['found']} of {out['reachability']['checked']} sampled new documents could be retrieved by their own heading"
    elif out["probes"]["failed"]:
        out["reason"] = f"{len(out['probes']['failed'])} of {out['probes']['asked']} probe questions did not retrieve the provision they were written for"
    else:
        out["passed"] = True
    return out
