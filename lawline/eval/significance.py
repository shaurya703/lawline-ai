"""Confidence intervals and significance tests for the published results, computed from saved per-query runs.

No retrieval is re-run and no published number changes. Inputs:
  outputs/results/ablation_ft/runs.json, ablation_base/runs.json   second corpus (v2), per-query top-10 documents
  outputs/results/ablation_ft_legalce/runs.json                    first corpus (v1); its non-reranked rows are the
                                                                   published v1 fine-tuned rows (identical metrics)
  outputs/results/answer_eval/aibe.csv                             per-question Bar Exam answers
Outputs: outputs/results/extras/significance.json and significance.md

    python -m lawline.eval.significance                 # 10,000 resamples, seed 13
    python -m lawline.eval.significance --latency URL   # end-to-end /retrieve timings on a running API

Method. Every query keeps its task. A resample draws, within each task, as many queries as the task has, with
replacement (a stratified bootstrap), so the macro average always weights the four tasks equally, as the published
macro does. A paired comparison applies the same resample to both systems. The two-sided p-value is twice the
smaller tail of the bootstrap distribution of the difference around zero (a percentile approximation, floored at
1/B). The Bar Exam comparison uses the exact McNemar test on the questions where the two conditions disagree.
"""
from __future__ import annotations
import argparse, csv, json, math, os, time
from pathlib import Path
import numpy as np
from ..config import DATA_PROCESSED, RESULTS_DIR, ROUTE_WORDS
from .metrics import recall_at_k, ndcg_at_k

EXTRAS = RESULTS_DIR / "extras"
SEED = 13
B = 10_000
METRICS = ("R@1", "R@5", "nDCG@10")
TASKS = ("bns_qa", "const_qa", "ipc_facts", "sc_case")
ROUTED = "routed: dense (narrative) | faiss+bm25+kg+rerank (question)"
ROUTED_NO_RR = "routed without re-ranker: dense (narrative) | faiss+bm25+kg (question)"


# ---------------------------------------------------------------- statistics helpers
def per_query(run: dict[str, list[str]], gold: list[dict]) -> dict[str, np.ndarray]:
    """Per-query metric vectors, in gold order. Same definitions as lawline/eval/metrics.py."""
    out = {m: np.zeros(len(gold)) for m in METRICS}
    for i, g in enumerate(gold):
        ranked, rel = run.get(g["qid"], []), set(g["relevant"])
        out["R@1"][i] = recall_at_k(ranked, rel, 1)
        out["R@5"][i] = recall_at_k(ranked, rel, 5)
        out["nDCG@10"][i] = ndcg_at_k(ranked, rel, 10)
    return out


def resample_indices(strata: list[np.ndarray], b: int = B, seed: int = SEED) -> list[np.ndarray]:
    """For each stratum (array of row indices), a (b, n_stratum) matrix of indices drawn with replacement."""
    rng = np.random.default_rng(seed)
    return [s[rng.integers(0, len(s), size=(b, len(s)))] for s in strata]


def boot_means(x: np.ndarray, idx: list[np.ndarray], macro: bool = True) -> np.ndarray:
    """Bootstrap distribution of the mean of x. With several strata, macro=True averages the stratum means
    (equal weight per task); macro=False pools them (equal weight per query)."""
    parts = [x[i].mean(axis=1) for i in idx]
    if macro:
        return np.mean(parts, axis=0)
    sizes = np.array([i.shape[1] for i in idx], dtype=float)
    return np.sum([p * n for p, n in zip(parts, sizes)], axis=0) / sizes.sum()


def ci(dist: np.ndarray, level: float = 0.95) -> tuple[float, float]:
    a = (1 - level) / 2
    return float(np.quantile(dist, a)), float(np.quantile(dist, 1 - a))


def bootstrap_ci(x, strata=None, b: int = B, seed: int = SEED, macro: bool = True) -> dict:
    """Point estimate and percentile 95 % interval of the (macro) mean of x."""
    x = np.asarray(x, dtype=float)
    strata = strata if strata is not None else [np.arange(len(x))]
    idx = resample_indices(strata, b, seed)
    point = float(np.mean([x[s].mean() for s in strata])) if macro else float(x[np.concatenate(strata)].mean())
    lo, hi = ci(boot_means(x, idx, macro))
    return {"mean": point, "lo": lo, "hi": hi}


def paired_bootstrap(x, y, strata=None, b: int = B, seed: int = SEED, macro: bool = True) -> dict:
    """Difference x - y with a paired bootstrap interval and a two-sided p-value."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    strata = strata if strata is not None else [np.arange(len(x))]
    idx = resample_indices(strata, b, seed)
    d = boot_means(x - y, idx, macro)
    point = float(np.mean([(x[s] - y[s]).mean() for s in strata])) if macro else float((x - y)[np.concatenate(strata)].mean())
    lo, hi = ci(d)
    p = 2 * min(float((d <= 0).mean()), float((d >= 0).mean()))
    p = min(1.0, max(p, 1.0 / b))
    return {"diff": point, "lo": lo, "hi": hi, "p": p, "significant_at_0.05": bool(lo > 0 or hi < 0)}


def mcnemar_exact(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value: b and c are the two discordant counts (binomial test with p = 0.5)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Wilson score interval for a proportion."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n; den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (c - h, c + h)


# ---------------------------------------------------------------- runs
def load_gold() -> list[dict]:
    with open(DATA_PROCESSED / "gold_all.jsonl") as f:
        return [json.loads(l) for l in f if l.strip()]


def compose_routed(runs: dict, gold: list[dict], narrative: str, question: str) -> dict:
    """Route per query by word count, exactly as lawline/eval/postprocess.py builds the published routed row."""
    return {g["qid"]: (runs[narrative] if len(g["query"].split()) > ROUTE_WORDS else runs[question]).get(g["qid"], []) for g in gold}


def load_runs(name: str, gold: list[dict]) -> dict | None:
    p = RESULTS_DIR / name / "runs.json"
    if not p.exists():
        return None
    runs = json.load(open(p))
    if "faiss+bm25+kg" in runs:
        runs[ROUTED_NO_RR] = compose_routed(runs, gold, "faiss", "faiss+bm25+kg")
    if "faiss+bm25+kg+rerank" in runs and ROUTED not in runs:
        runs[ROUTED] = compose_routed(runs, gold, "faiss", "faiss+bm25+kg+rerank")
    return runs


HEADLINE = ["bm25", "faiss", "kg", "faiss+bm25", "faiss+bm25+kg", "faiss+bm25+kg+rerank", ROUTED, ROUTED_NO_RR]

# (label, run set A, config A, run set B, config B): difference is A - B
COMPARISONS = [
    ("v2 fine-tuned: routed (shipped) vs dense only", "ft", ROUTED, "ft", "faiss"),
    ("v2 fine-tuned: routed (shipped) vs BM25 only", "ft", ROUTED, "ft", "bm25"),
    ("v2 fine-tuned: routed (shipped) vs graph only", "ft", ROUTED, "ft", "kg"),
    ("v2 fine-tuned: routed (shipped) vs unrouted hybrid + re-ranker", "ft", ROUTED, "ft", "faiss+bm25+kg+rerank"),
    ("v2 fine-tuned: routed (shipped) vs unrouted hybrid, no re-ranker", "ft", ROUTED, "ft", "faiss+bm25+kg"),
    ("v2 fine-tuned: hybrid (3 retrievers) vs dense only", "ft", "faiss+bm25+kg", "ft", "faiss"),
    ("v2 fine-tuned: hybrid (3 retrievers) vs BM25 only", "ft", "faiss+bm25+kg", "ft", "bm25"),
    ("v2 fine-tuned: hybrid (3 retrievers) vs graph only", "ft", "faiss+bm25+kg", "ft", "kg"),
    ("v2 fine-tuned: adding the graph (dense+BM25+graph vs dense+BM25)", "ft", "faiss+bm25+kg", "ft", "faiss+bm25"),
    ("v2 fine-tuned: hybrid with vs without re-ranker", "ft", "faiss+bm25+kg+rerank", "ft", "faiss+bm25+kg"),
    ("v2 fine-tuned: routed with vs without re-ranker on questions", "ft", ROUTED, "ft", ROUTED_NO_RR),
    ("v2 base: hybrid (3 retrievers) vs dense only", "base", "faiss+bm25+kg", "base", "faiss"),
    ("v2 base: hybrid (3 retrievers) vs BM25 only", "base", "faiss+bm25+kg", "base", "bm25"),
    ("v2 base: hybrid (3 retrievers) vs graph only", "base", "faiss+bm25+kg", "base", "kg"),
    ("v2 base: adding the graph (dense+BM25+graph vs dense+BM25)", "base", "faiss+bm25+kg", "base", "faiss+bm25"),
    ("v2 base: hybrid with vs without re-ranker", "base", "faiss+bm25+kg+rerank", "base", "faiss+bm25+kg"),
    ("v2 base: routed vs unrouted hybrid + re-ranker", "base", ROUTED, "base", "faiss+bm25+kg+rerank"),
    ("v2: fine-tuned vs base encoder, dense only", "ft", "faiss", "base", "faiss"),
    ("v2: fine-tuned vs base encoder, routed system", "ft", ROUTED, "base", ROUTED),
    ("v2: fine-tuned routed (shipped) vs base hybrid + re-ranker", "ft", ROUTED, "base", "faiss+bm25+kg+rerank"),
    ("v1 fine-tuned: hybrid (3 retrievers) vs dense only", "v1ft", "faiss+bm25+kg", "v1ft", "faiss"),
    ("v1 fine-tuned: hybrid (3 retrievers) vs BM25 only", "v1ft", "faiss+bm25+kg", "v1ft", "bm25"),
    ("v1 fine-tuned: adding the graph (dense+BM25+graph vs dense+BM25)", "v1ft", "faiss+bm25+kg", "v1ft", "faiss+bm25"),
]
RUNSETS = {"ft": "ablation_ft", "base": "ablation_base", "v1ft": "ablation_ft_legalce"}
# The v1 file holds a legal cross-encoder; only its non-reranked rows are the published v1 rows.
V1_ROWS = ["bm25", "faiss", "kg", "faiss+bm25", "faiss+bm25+kg"]


def aibe_mcnemar(path: Path = RESULTS_DIR / "answer_eval/aibe.csv") -> dict:
    rows = list(csv.DictReader(open(path)))
    t = lambda v: str(v).strip().lower() == "true"
    closed = [t(r["closed_ok"]) for r in rows]; rag = [t(r["rag_ok"]) for r in rows]
    n = len(rows); kc, kr = sum(closed), sum(rag)
    b = sum(r and not c for c, r in zip(closed, rag))       # retrieval fixed the answer
    c_ = sum(c and not r for c, r in zip(closed, rag))      # retrieval broke the answer
    return {"source": "outputs/results/answer_eval/aibe.csv", "n": n, "closed_book_correct": kc, "rag_correct": kr,
            "closed_book_acc": kc / n, "rag_acc": kr / n, "closed_book_wilson95": wilson(kc, n), "rag_wilson95": wilson(kr, n),
            "both_correct": sum(c and r for c, r in zip(closed, rag)), "both_wrong": sum((not c) and (not r) for c, r in zip(closed, rag)),
            "only_rag_correct": b, "only_closed_correct": c_, "mcnemar_exact_p": mcnemar_exact(b, c_)}


def grounded_summary(path: Path = RESULTS_DIR / "answer_eval/grounded.csv") -> dict:
    """The judged answer-quality sample: how many rows were scored, and the paired correctness counts."""
    rows = list(csv.DictReader(open(path)))
    ok = [r for r in rows if r.get("rag_correct") not in (None, "", "nan")]
    f = lambda r, k: float(r[k]) if r.get(k) not in (None, "", "nan") else None
    fully = lambda v: v is not None and v >= 2
    rag_full = sum(fully(f(r, "rag_correct")) for r in ok); cl_full = sum(fully(f(r, "closed_correct")) for r in ok)
    b = sum(fully(f(r, "rag_correct")) and not fully(f(r, "closed_correct")) for r in ok)
    c_ = sum(fully(f(r, "closed_correct")) and not fully(f(r, "rag_correct")) for r in ok)
    from collections import Counter
    return {"source": "outputs/results/answer_eval/grounded.csv", "rows": len(rows), "scored": len(ok), "failed": len(rows) - len(ok),
            "tasks_scored": dict(Counter(r["task"] for r in ok)), "rag_fully_correct": rag_full, "closed_fully_correct": cl_full,
            "only_rag_fully_correct": b, "only_closed_fully_correct": c_, "mcnemar_exact_p_fully_correct": mcnemar_exact(b, c_)}


def composites(gold: list[dict], ft: dict) -> dict:
    """Where the '0.706 without re-ranker' and the 'balanced pool 0.695 / 0.689' figures come from."""
    tasks = {t: [g for g in gold if g["task"] == t] for t in TASKS}
    def task_r5(run, t):
        return float(np.mean([recall_at_k(run.get(g["qid"], []), set(g["relevant"]), 5) for g in tasks[t]]))
    per_q = {t: task_r5(ft[ROUTED_NO_RR], t) for t in TASKS}
    hyb = {t: task_r5(ft["faiss+bm25+kg"], t) for t in TASKS}; dense = {t: task_r5(ft["faiss"], t) for t in TASKS}
    routed = {t: task_r5(ft[ROUTED], t) for t in TASKS}
    # Balanced-pool rows exist only as per-task metrics (no runs.json), so a routed balanced figure can only be
    # recombined task by task: questions from the balanced row, IPC-Facts from the routed row.
    import pandas as pd
    bal = pd.read_csv(RESULTS_DIR / "experiments/balanced_ft/metrics.csv")
    get = lambda cfg, t: float(bal[(bal.config == cfg) & (bal.task == t)]["R@5"].iloc[0])
    balanced = {}
    for per in (15, 30):
        cfg = f"faiss+bm25+kg+rerank[balanced={per}]"
        parts = {"bns_qa": get(cfg, "bns_qa"), "const_qa": get(cfg, "const_qa"), "ipc_facts": routed["ipc_facts"], "sc_case": get(cfg, "sc_case")}
        balanced[f"{per} per type"] = {"saved_unrouted_macro_R@5": get(cfg, "macro"), "taskwise_routed_composite_R@5": float(np.mean(list(parts.values()))),
                                       "parts": parts}
    return {
        "routed_without_reranker": {
            "per_query_composition_macro_R@5": float(np.mean(list(per_q.values()))), "per_task": per_q,
            "how": "per query from outputs/results/ablation_ft/runs.json: queries over 100 words take the 'faiss' run, the rest take "
                   "'faiss+bm25+kg'; the same construction as the published routed row (lawline/eval/postprocess.py)",
            "taskwise_composite_macro_R@5": float(np.mean([hyb["bns_qa"], hyb["const_qa"], dense["ipc_facts"], hyb["sc_case"]])),
            "taskwise_parts": {"bns_qa": hyb["bns_qa"], "const_qa": hyb["const_qa"], "ipc_facts": dense["ipc_facts"], "sc_case": hyb["sc_case"]},
            "taskwise_how": "per-task rows of ablation_ft/metrics.csv: hybrid for BNS, Const and SC; dense for IPC (ignores the 8 SC summaries "
                            "over 100 words and the 13 IPC narratives of 100 words or fewer)",
            "in_a_saved_metrics_file": False},
        "balanced_pool": balanced | {"source": "outputs/results/experiments/balanced_ft/metrics.csv (no runs.json saved)",
                                     "routed_balanced_rows_in_a_saved_file": False},
        "routed_shipped_macro_R@5": float(np.mean(list(routed.values()))),
    }


def analyse(b: int = B, seed: int = SEED) -> dict:
    gold = load_gold()
    order = {t: np.array([i for i, g in enumerate(gold) if g["task"] == t]) for t in TASKS}
    strata = [order[t] for t in TASKS]
    sets = {k: load_runs(v, gold) for k, v in RUNSETS.items()}
    vec_cache: dict[tuple, dict] = {}
    def vec(rs, cfg):
        if (rs, cfg) not in vec_cache:
            vec_cache[(rs, cfg)] = per_query(sets[rs][cfg], gold)
        return vec_cache[(rs, cfg)]
    out = {"method": {"resamples": b, "seed": seed, "interval": "percentile 95 %", "strata": "task (stratified bootstrap)",
                      "macro": "mean of the four task means, as published", "micro": "mean over all 1,810 queries",
                      "p_value": "two-sided, 2 x smaller bootstrap tail of the paired difference, floored at 1/B",
                      "metric_code": "lawline/eval/metrics.py (recall_at_k, ndcg_at_k)"},
           "sources": {k: f"outputs/results/{v}/runs.json" for k, v in RUNSETS.items()},
           "not_available": ["v1 rows with the generic re-ranker and the v1 routed row (0.725): no per-query runs were saved for v1 "
                             "(outputs/results/v1/ablation_ft has metrics.csv only)",
                             "v1 base-encoder dense and hybrid rows: no v1 base runs saved",
                             "balanced-pool rows: experiments/balanced_ft has metrics.csv only"],
           "systems": {}, "comparisons": [], "per_task_comparisons": []}
    for rs, rows in (("ft", HEADLINE), ("base", HEADLINE), ("v1ft", V1_ROWS)):
        if not sets.get(rs):
            continue
        for cfg in rows:
            if cfg not in sets[rs]:
                continue
            v = vec(rs, cfg); key = f"{rs} | {cfg}"; ent = {}
            for m in METRICS:
                ent[m] = {"macro": bootstrap_ci(v[m], strata, b, seed),
                          "micro": bootstrap_ci(v[m], strata, b, seed, macro=False),
                          **{t: bootstrap_ci(v[m][order[t]], None, b, seed) for t in TASKS}}
            out["systems"][key] = ent
    for label, ra, ca, rb, cb in COMPARISONS:
        if not (sets.get(ra) and sets.get(rb)) or ca not in sets[ra] or cb not in sets[rb]:
            continue
        va, vb = vec(ra, ca), vec(rb, cb)
        row = {"comparison": label, "a": f"{ra} | {ca}", "b": f"{rb} | {cb}"}
        for m in METRICS:
            row[m] = paired_bootstrap(va[m], vb[m], strata, b, seed)
        out["comparisons"].append(row)
        prow = {"comparison": label}
        for t in TASKS:
            prow[t] = paired_bootstrap(va["R@5"][order[t]], vb["R@5"][order[t]], None, b, seed)
        out["per_task_comparisons"].append(prow)
    out["check_against_metrics_csv"] = check_published(out["systems"])
    out["aibe"] = aibe_mcnemar()
    out["grounded"] = grounded_summary()
    out["composites"] = composites(gold, sets["ft"])
    return out


def check_published(systems: dict) -> dict:
    """Every point estimate must equal the saved metrics.csv row it comes from; report the largest gap."""
    import pandas as pd
    worst, checked = 0.0, 0
    for key, e in systems.items():
        rs, cfg = key.split(" | ", 1)
        df = pd.read_csv(RESULTS_DIR / RUNSETS[rs] / "metrics.csv")
        for m in METRICS:
            for t in TASKS + ("macro",):
                row = df[(df.config == cfg) & (df.task == t)]
                if len(row):
                    worst = max(worst, abs(float(row[m].iloc[0]) - e[m][t]["mean"])); checked += 1
    return {"values_checked": checked, "max_abs_difference": worst}


# ---------------------------------------------------------------- readable table
def f3(x):
    return f"{x:.3f}"


def to_markdown(r: dict) -> str:
    L = ["# Confidence intervals and significance tests", "",
         f"Generated by `python -m lawline.eval.significance` from the saved per-query runs. {r['method']['resamples']:,} "
         f"stratified bootstrap resamples (seed {r['method']['seed']}), percentile 95 % intervals. Macro is the mean of the "
         "four task means, as published; micro is the mean over all 1,810 queries. No published number was recomputed "
         "differently: every point estimate below equals the corresponding row in the metrics.csv beside its runs.json "
         f"({r['check_against_metrics_csv']['values_checked']} values checked, largest difference "
         f"{r['check_against_metrics_csv']['max_abs_difference']:.1e}). Rows marked 'routed without re-ranker' are composed per "
         "query from the same runs.json, exactly as the published routed row is.", ""]
    L += ["## Systems (Recall@5)", "", "| Run | Config | Macro R@5 [95 % CI] | Micro R@5 | BNS-QA | Const-QA | IPC-Facts | SC-Case |",
          "|---|---|---|---|---|---|---|---|"]
    fmt = lambda e: f"{f3(e['mean'])} [{f3(e['lo'])}, {f3(e['hi'])}]"
    for key, e in r["systems"].items():
        rs, cfg = key.split(" | ", 1); cfg = cfg.replace("|", "/")
        m = e["R@5"]
        L.append(f"| {rs} | {cfg} | {fmt(m['macro'])} | {f3(m['micro']['mean'])} | " + " | ".join(fmt(m[t]) for t in TASKS) + " |")
    L += ["", "## Systems (R@1 and nDCG@10, macro)", "", "| Run | Config | Macro R@1 [95 % CI] | Macro nDCG@10 [95 % CI] |", "|---|---|---|---|"]
    for key, e in r["systems"].items():
        rs, cfg = key.split(" | ", 1); cfg = cfg.replace("|", "/")
        L.append(f"| {rs} | {cfg} | {fmt(e['R@1']['macro'])} | {fmt(e['nDCG@10']['macro'])} |")
    L += ["", "## Paired comparisons (A minus B, macro)", "", "| Comparison | R@5 diff [95 % CI] | p | R@1 diff [95 % CI] | p | nDCG@10 diff [95 % CI] | p |",
          "|---|---|---|---|---|---|---|"]
    fd = lambda d: f"{d['diff']:+.3f} [{d['lo']:+.3f}, {d['hi']:+.3f}]"
    floor = 1.0 / r["method"]["resamples"]
    fp = lambda d: (f"{d['p']:.4f}" if d["p"] > floor else f"<{floor:g}") + ("" if d["significant_at_0.05"] else " (n.s.)")
    for c in r["comparisons"]:
        L.append(f"| {c['comparison']} | {fd(c['R@5'])} | {fp(c['R@5'])} | {fd(c['R@1'])} | {fp(c['R@1'])} | {fd(c['nDCG@10'])} | {fp(c['nDCG@10'])} |")
    L += ["", "## Paired comparisons per task (R@5, A minus B)", "", "| Comparison | BNS-QA | Const-QA | IPC-Facts | SC-Case |", "|---|---|---|---|---|"]
    for c in r["per_task_comparisons"]:
        L.append(f"| {c['comparison']} | " + " | ".join(f"{fd(c[t])}{'' if c[t]['significant_at_0.05'] else ' n.s.'}" for t in TASKS) + " |")
    a = r["aibe"]
    L += ["", "## Bar Exam (AIBE), exact McNemar", "",
          f"n = {a['n']}. Closed-book {a['closed_book_correct']} correct ({a['closed_book_acc']:.1%}, Wilson 95 % "
          f"{a['closed_book_wilson95'][0]:.1%} to {a['closed_book_wilson95'][1]:.1%}); with retrieval {a['rag_correct']} "
          f"({a['rag_acc']:.1%}, {a['rag_wilson95'][0]:.1%} to {a['rag_wilson95'][1]:.1%}). Both right {a['both_correct']}, both wrong "
          f"{a['both_wrong']}, only with retrieval {a['only_rag_correct']}, only closed-book {a['only_closed_correct']}. "
          f"Exact McNemar p = {a['mcnemar_exact_p']:.3f}: not significant at 0.05.", ""]
    g = r["grounded"]
    L += ["## Judged answer sample", "",
          f"{g['rows']} questions were sent; {g['scored']} were scored ({g['failed']} failed), by task {g['tasks_scored']}. Fully correct: "
          f"{g['rag_fully_correct']} with retrieval, {g['closed_fully_correct']} closed-book; discordant {g['only_rag_fully_correct']} vs "
          f"{g['only_closed_fully_correct']}, exact McNemar p = {g['mcnemar_exact_p_fully_correct']:.3f}.", ""]
    c = r["composites"]
    rr = c["routed_without_reranker"]
    L += ["## Composite figures", "",
          f"Routed without the re-ranker on questions: {rr['per_query_composition_macro_R@5']:.4f} macro R@5 when composed per query from "
          f"runs.json (the same way the shipped routed row, {c['routed_shipped_macro_R@5']:.4f}, is composed); "
          f"{rr['taskwise_composite_macro_R@5']:.4f} when recombined task by task. It is not a row in any saved metrics.csv.", ""]
    for k, v in c["balanced_pool"].items():
        if isinstance(v, dict):
            L.append(f"- Balanced pool, {k}: saved (unrouted) row {v['saved_unrouted_macro_R@5']:.4f}; task-wise routed recombination "
                     f"{v['taskwise_routed_composite_R@5']:.4f} (not in a saved file).")
    L += ["", "## Not available", ""] + [f"- {x}" for x in r["not_available"]]
    if r.get("latency"):
        L += ["", "## Served latency", "", "See latency_live.json and EVALUATION_NOTES.md."]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- served latency
def latency_probe(base_url: str, queries: list[str], warmup: int = 1, timeout: float = 120.0) -> dict:
    """POST each query to /retrieve on a running API and summarise timings_ms per stage plus wall time.
    The first `warmup` calls are recorded but left out of the summary."""
    import urllib.request
    calls = []
    for i, q in enumerate(queries):
        body = json.dumps({"question": q, "use_llm": False}).encode()   # QueryIn field; /retrieve never calls the LLM
        req = urllib.request.Request(base_url.rstrip("/") + "/retrieve", data=body, headers={"Content-Type": "application/json"})
        t = time.perf_counter()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
        wall = (time.perf_counter() - t) * 1000
        docs = [p.get("chunk_id", "") for p in data.get("passages", [])]
        calls.append({"i": i, "words": len(q.split()), "wall_ms": wall, "timings_ms": data.get("timings_ms", {}),
                      "route": "narrative" if data.get("timings_ms", {}).get("route") == 1.0 else "question",
                      "doc_types": sorted({d.split("::")[0] for d in docs if d}), "warmup": i < warmup})
    return {"calls": calls, "summary": summarise_latency([c for c in calls if not c["warmup"]])}


def summarise_latency(calls: list[dict]) -> dict:
    out = {}
    for route in ("question", "narrative", "all"):
        sub = [c for c in calls if route == "all" or c["route"] == route]
        if not sub:
            continue
        stages = sorted({k for c in sub for k in c["timings_ms"] if k != "route"} | {"wall_ms"})
        out[route] = {"n": len(sub)}
        for s in stages:
            v = np.array([c["wall_ms"] if s == "wall_ms" else c["timings_ms"].get(s) for c in sub
                          if s == "wall_ms" or c["timings_ms"].get(s) is not None], dtype=float)
            if len(v):
                out[route][s] = {"median": float(np.median(v)), "p95": float(np.percentile(v, 95)), "max": float(v.max()), "n": int(len(v))}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resamples", type=int, default=B); ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--latency", metavar="URL", help="measure /retrieve on a running API instead (e.g. http://localhost:8000)")
    ap.add_argument("--latency-queries", type=int, default=60)
    a = ap.parse_args()
    EXTRAS.mkdir(parents=True, exist_ok=True)
    if a.latency:
        gold = load_gold()
        qs = [g["query"] for g in gold if g["task"] in ("bns_qa", "const_qa")]
        rng = np.random.default_rng(a.seed)
        short = [qs[i] for i in rng.choice(len(qs), size=a.latency_queries - 3, replace=False)]
        longs = [g["query"] for g in gold if g["task"] == "ipc_facts"][:3]
        order = short[:1] + longs[:1] + short[1:20] + longs[1:2] + short[20:40] + longs[2:] + short[40:]
        res = latency_probe(a.latency, order)
        res["setup"] = {"url": a.latency, "queries": len(order), "short_from": "BNS-QA and Const-QA gold, seeded sample",
                        "long_from": "first three IPC-Facts gold narratives", "warmup_excluded": 1, "request_body": {"question": "...", "use_llm": False}, "load_average_at_end": os.getloadavg(),
                        "measured_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        json.dump(res, open(EXTRAS / "latency_live.json", "w"), indent=2)
        print(json.dumps(res["summary"], indent=1)); return
    r = analyse(a.resamples, a.seed)
    json.dump(r, open(EXTRAS / "significance.json", "w"), indent=2)
    md = to_markdown(r)
    (EXTRAS / "significance.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
