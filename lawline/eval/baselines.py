"""Closed-set baselines for the IPC fact-pattern task, and dataset facts that the evaluation claims rest on.

Nothing here loads an index or an embedding model. Inputs are the frozen files under data/processed and the saved
per-query runs under outputs/results, so every number can be re-derived on a laptop in about a minute:

    python -m lawline.eval.baselines            # writes outputs/results/extras/ipc_baselines.json and claim_facts.json

Baselines (finding 6). IPC-Facts gives each query one or more IPC sections. Two systems that need no retrieval:
  * frequency prior: always answer the k sections most frequent among the training labels;
  * TF-IDF (word 1-2 grams) + logistic regression over the sections seen in training.
Both are closed-set: they can only output a label they were trained on. The dense retriever ranks all provisions in
the corpus, so it can return a section that never appeared in training. The "unseen" slice measures exactly that.
"""
from __future__ import annotations
import argparse, hashlib, json, re
from collections import Counter
from pathlib import Path
import numpy as np
from ..config import DATA_PROCESSED, RESULTS_DIR, ROUTE_WORDS, SHORT_QUERY_WORDS
from .metrics import recall_at_k

EXTRAS = RESULTS_DIR / "extras"
SEED = 13
# Bail-type narratives: regular bail, anticipatory bail, or a petitioner "apprehending arrest".
BAIL_RE = re.compile(r"\bbail\b|anticipatory|apprehend", re.I)


def read_jsonl(p: Path) -> list[dict]:
    with open(p) as f:
        return [json.loads(line) for line in f if line.strip()]


# ---------------------------------------------------------------- baselines
def frequency_prior(train_labels: list[str], k: int = 10) -> list[str]:
    """The k most frequent training labels, ties broken by label so the order is deterministic."""
    c = Counter(train_labels)
    return [lab for lab, _ in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:k]]


def fit_tfidf_lr(texts: list[str], labels: list[str], max_features: int = 200_000, C: float = 10.0):
    """TF-IDF over word 1-2 grams and a multinomial logistic regression. Returns (vectorizer, classifier)."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    vec = TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=max_features, sublinear_tf=True, lowercase=True)
    X = vec.fit_transform(texts)
    clf = LogisticRegression(C=C, max_iter=2000, random_state=SEED)
    clf.fit(X, labels)
    return vec, clf


def rank_tfidf_lr(vec, clf, texts: list[str], k: int = 10) -> list[list[str]]:
    """Top-k classes per text, best first."""
    P = clf.predict_proba(vec.transform(texts))
    order = np.argsort(-P, axis=1)[:, :k]
    return [[str(clf.classes_[j]) for j in row] for row in order]


def score(ranked: dict[str, list[str]], gold: list[dict], ks=(1, 5, 10)) -> dict[str, float]:
    """Mean Recall@k with the benchmark's definition (lawline/eval/metrics.py: |top-k & relevant| / |relevant|)."""
    out = {f"R@{k}": float(np.mean([recall_at_k(ranked.get(g["qid"], []), set(g["relevant"]), k) for g in gold])) for k in ks}
    return out | {"n": len(gold)}


def unseen_slice(ranked: dict[str, list[str]], gold: list[dict], seen: set[str], k: int = 5) -> dict:
    """Recall@k restricted to gold sections never seen as a training label.
    Counted over (query, unseen gold section) pairs, so a query with two unseen sections counts twice."""
    pairs = [(g["qid"], d) for g in gold for d in g["relevant"] if d not in seen]
    hits = sum(1 for q, d in pairs if d in ranked.get(q, [])[:k])
    return {"pairs": len(pairs), "queries": len({q for q, _ in pairs}), f"hits@{k}": hits,
            f"R@{k}": (hits / len(pairs)) if pairs else None}


def ipc_baselines(runs_path: Path = RESULTS_DIR / "ablation_ft/runs.json", base_runs_path: Path = RESULTS_DIR / "ablation_base/runs.json",
                  triplets_path: Path = DATA_PROCESSED / "train_triplets.parquet") -> dict:
    gold = read_jsonl(DATA_PROCESSED / "gold_ipc_facts.jsonl")
    train = [p for p in read_jsonl(DATA_PROCESSED / "train_pairs.jsonl") if p["task"] == "ipc_facts"]
    texts, labels = [p["query"] for p in train], [p["pos_doc"] for p in train]
    prior = frequency_prior(labels, 10)
    runs: dict[str, dict] = {"frequency prior": {g["qid"]: prior for g in gold}}
    vec, clf = fit_tfidf_lr(texts, labels)
    runs["TF-IDF + logistic regression"] = dict(zip([g["qid"] for g in gold], rank_tfidf_lr(vec, clf, [g["query"] for g in gold], 10)))
    saved = json.load(open(runs_path)); base = json.load(open(base_runs_path)) if base_runs_path.exists() else {}
    if base:
        runs["dense, base encoder (saved run)"] = base["faiss"]
    runs["dense, fine-tuned encoder (saved run)"] = saved["faiss"]
    seen_pairs = set(labels)
    # The encoder saw only the IPC pairs that made it into the triplet file (7,000 of the 12,000), so its own
    # "seen" set is smaller than the classifier's. Both are reported.
    seen_triplets = _triplet_positive_docs(triplets_path, train) if triplets_path.exists() else None
    gold_secs = sorted({d for g in gold for d in g["relevant"]})
    res = {
        "source": {"train": "data/processed/train_pairs.jsonl (task ipc_facts)", "gold": "data/processed/gold_ipc_facts.jsonl",
                   "dense_runs": str(runs_path.relative_to(RESULTS_DIR.parent.parent)), "metric": "lawline/eval/metrics.py recall_at_k",
                   "note": "Dense rows are recomputed from the saved per-query runs; they equal the published per-task rows. "
                           "All IPC-Facts rows (dense included) are scored over statutes only (gold meta doc_types=['statute'])."},
        "label_set": {
            "train_pairs": len(train), "train_cases_one_label_each": True,
            "classes_seen_in_training": len(seen_pairs),
            "gold_queries": len(gold), "distinct_gold_sections": len(gold_secs),
            "gold_sections_per_query_mean": float(np.mean([len(g["relevant"]) for g in gold])),
            "bail_type_queries": sum(bool(BAIL_RE.search(g["query"])) for g in gold), "bail_pattern": BAIL_RE.pattern,
            "frequency_prior_top5": [d.split("::")[-1] for d in prior[:5]],
        },
        "systems": {},
        "unseen": {},
    }
    res["label_set"]["bail_type_share"] = res["label_set"]["bail_type_queries"] / len(gold)
    for name, r in runs.items():
        res["systems"][name] = score(r, gold)
    for tag, seen in (("never a training label (12,000 pairs)", seen_pairs), ("never a positive in the encoder's triplets", seen_triplets)):
        if seen is None:
            continue
        uns = [d for d in gold_secs if d not in seen]
        res["unseen"][tag] = {"gold_sections_unseen": len(uns), "sections": [d.split("::")[-1] for d in uns],
                              "queries_with_an_unseen_section": sum(any(d not in seen for d in g["relevant"]) for g in gold),
                              "queries_whose_sections_are_all_unseen": sum(all(d not in seen for d in g["relevant"]) for g in gold),
                              "recall_on_unseen_pairs": {name: unseen_slice(r, gold, seen, 5) | {"R@10": unseen_slice(r, gold, seen, 10)["R@10"]}
                                                         for name, r in runs.items()}}
    return res


def _triplet_positive_docs(triplets_path: Path, train: list[dict]) -> set[str]:
    """IPC sections that were a positive in the encoder's training triplets. Triplets keep only text, so each IPC
    anchor is mapped back to its pair through the query text (anchors are the query cut to 1,500 characters)."""
    import pandas as pd
    t = pd.read_parquet(triplets_path, columns=["anchor"])
    by_anchor = {p["query"][:1500]: p["pos_doc"] for p in train}
    return {by_anchor[a] for a in t.anchor if a in by_anchor}


# ---------------------------------------------------------------- dataset facts behind wording claims
def words(s: str) -> int:
    return len(s.split())


def length_facts(threshold: int = ROUTE_WORDS, short: int = SHORT_QUERY_WORDS) -> dict:
    """Word-length distribution of every gold task against the routing threshold (finding 33)."""
    out = {"route_threshold_words": threshold, "graph_slot_max_words": short, "split": "str.split(), as the router counts", "tasks": {}}
    for task in ("bns_qa", "const_qa", "ipc_facts", "sc_case"):
        L = np.array([words(g["query"]) for g in read_jsonl(DATA_PROCESSED / f"gold_{task}.jsonl")])
        out["tasks"][task] = {"n": int(len(L)), "min": int(L.min()), "p5": float(np.percentile(L, 5)), "median": float(np.median(L)),
                              "p95": float(np.percentile(L, 95)), "max": int(L.max()),
                              f"over_{short}": int((L > short).sum()), f"over_{threshold}_routed_as_narrative": int((L > threshold).sum()),
                              f"at_most_{threshold}_routed_as_question": int((L <= threshold).sum())}
    return out


def overlap_facts() -> dict:
    """Gold sections that were also training positives, per task (finding 24), plus near-duplicate questions."""
    train = read_jsonl(DATA_PROCESSED / "train_pairs.jsonl")
    out = {}
    for task in ("bns_qa", "const_qa", "ipc_facts", "sc_case"):
        gold = read_jsonl(DATA_PROCESSED / f"gold_{task}.jsonl")
        tr = [p for p in train if p["task"] == task]
        pos = {p["pos_doc"] for p in tr}
        gs = {d for g in gold for d in g["relevant"]}
        o = {"train_pairs": len(tr), "distinct_gold_docs": len(gs), "gold_docs_also_training_positives": len(gs & pos),
             "queries_with_a_seen_answer": sum(any(d in pos for d in g["relevant"]) for g in gold),
             "queries_all_answers_seen": sum(all(d in pos for d in g["relevant"]) for g in gold), "queries": len(gold)}
        if task in ("bns_qa", "const_qa") and tr:
            tq = [set(re.findall(r"\w+", p["query"].lower())) for p in tr]
            exact = {p["query"].strip().lower() for p in tr}
            near = 0; ex = 0
            for g in gold:
                q = set(re.findall(r"\w+", g["query"].lower()))
                ex += g["query"].strip().lower() in exact
                near += any(len(q & t) / max(1, len(q | t)) >= 0.7 for t in tq)
            o["near_duplicate_questions_jaccard_ge_0.7"] = near; o["exact_duplicate_questions"] = ex
        out[task] = o
    return out


def masking_facts() -> dict:
    """IPC narratives whose text still names one of their own gold section numbers (finding 79)."""
    gold = read_jsonl(DATA_PROCESSED / "gold_ipc_facts.jsonl")
    strict, loose = 0, 0
    for g in gold:
        secs = [d.split("::")[-1] for d in g["relevant"]]
        q = g["query"]
        if any(re.search(rf"(?:\bsections?|\bs\.|\bu/s\.?)\s*{re.escape(s)}\b", q, re.I) for s in secs):
            strict += 1
        if any(re.search(rf"(?<![\d/.-]){re.escape(s)}(?![\d])", q) for s in secs):
            loose += 1
    return {"queries": len(gold), "strict_section_reference": strict,
            "strict_pattern": "'section'/'sections'/'s.'/'u/s' followed by a gold number",
            "bare_number_anywhere": loose, "bare_pattern": "the gold number as a free-standing token (dates and case numbers can match)",
            "masked_token_present": sum("[STATUTE" in g["query"] or "[SECTION" in g["query"].upper() for g in gold)}


def triplet_facts(triplets_path: Path = DATA_PROCESSED / "train_triplets.parquet", chunks_path: Path = DATA_PROCESSED / "chunks.jsonl") -> dict:
    """Hard negatives in the encoder's training triplets (finding 42). Each negative is the first chunk of a
    document (cut to 1,500 characters); it is matched back to its document through a hash of that text."""
    import pandas as pd
    t = pd.read_parquet(triplets_path)
    key = lambda s: hashlib.md5(s.encode()).hexdigest()
    want = {key(x) for x in t.negative}
    doc_of: dict[str, tuple[str, str]] = {}
    with open(chunks_path) as f:                  # streamed: the file is about 300 MB
        for line in f:
            if '"position": 0' not in line and '"position":0' not in line:
                continue
            c = json.loads(line)
            if c.get("position") != 0:
                continue
            h = key(c["text"][:1500])
            if h in want:
                doc_of[h] = (c["doc_id"], c["doc_type"])
    statute_head = re.compile(r"^[^\n]{3,250}? — (?:Section|Article|Rule|Order|Schedule)\b")
    rows = []
    for a, n in zip(t.anchor, t.negative):
        d = doc_of.get(key(n))
        ty = d[1] if d else ("statute" if statute_head.match(n) else "case")
        rows.append({"long": words(a) > ROUTE_WORDS, "type": ty, "matched": d is not None, "doc": d[0] if d else "",
                     "self": a[:120].strip() in n, "self_norm": _norm(a)[:200] in _norm(n) if len(_norm(a)) >= 200 else False})
    df = pd.DataFrame(rows)
    out = {"triplets": len(df), "negatives_matched_to_a_document": int(df.matched.sum()),
           "type_rule": "doc_type of the matched chunk; otherwise a statute header ('<Act> — Section N') means statute"}
    for name, sub in (("long_anchors_over_100_words", df[df.long]), ("short_anchors", df[~df.long])):
        out[name] = {"n": int(len(sub)), "negative_is_judgment": int((sub.type == "case").sum()),
                     "negative_is_statute": int((sub.type == "statute").sum()),
                     "negative_contains_anchor_first_120_chars": int(sub.self.sum()),
                     "negative_contains_anchor_first_200_normalised_chars": int(sub.self_norm.sum()),
                     "negative_from_hc_excerpts": int(sub.doc.str.startswith("case::hc::").sum())}
    return out


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", s.lower()).strip()


def claim_facts(with_triplets: bool = True) -> dict:
    out = {"lengths": length_facts(), "train_gold_overlap": overlap_facts(), "ipc_masking": masking_facts()}
    if with_triplets:
        out["hard_negatives"] = triplet_facts()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-triplets", action="store_true", help="skip the hard-negative scan (streams chunks.jsonl)")
    a = ap.parse_args()
    EXTRAS.mkdir(parents=True, exist_ok=True)
    b = ipc_baselines()
    json.dump(b, open(EXTRAS / "ipc_baselines.json", "w"), indent=2)
    f = claim_facts(not a.skip_triplets)
    json.dump(f, open(EXTRAS / "claim_facts.json", "w"), indent=2)
    for k, v in b["systems"].items():
        print(f"{k:42s} R@1 {v['R@1']:.3f}  R@5 {v['R@5']:.3f}")
    print(json.dumps(b["label_set"], indent=1)); print(json.dumps(b["unseen"], indent=1)[:3000])
    print(json.dumps(f, indent=1)[:6000])


if __name__ == "__main__":
    main()
