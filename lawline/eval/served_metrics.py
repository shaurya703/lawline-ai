"""The benchmark through the system as it is served: every frozen query is sent to the running API's /retrieve.

lawline.eval.run_ablation measures the retrievers offline from ranked lists of thirty candidates. This asks the
deployed system the same 1,810 questions and scores the ten passages it returns, so it measures what a user gets,
on the corpus being served at that moment (base plus whatever updates have been promoted). The two are different
measurements of the same design and are reported side by side, never as one figure.

    python -m lawline.eval.served_metrics [--api http://localhost:8000] [--limit N]

Result: outputs/results/extras/served_metrics.json (per task and macro: Recall@1/5/10, MRR@10, nDCG@10, and the
median and 95th-percentile response time).
"""
from __future__ import annotations
import argparse, json, time, urllib.request
import numpy as np
from ..config import RESULTS_DIR
from .gold import load_gold
from .metrics import dedupe_docs, evaluate_run


def ask(api: str, question: str, doc_types) -> tuple[list[str], float]:
    body = json.dumps({"question": question[:4000], "final_k": 10, "doc_types": list(doc_types)}).encode()
    t = time.perf_counter()
    req = urllib.request.Request(api + "/retrieve", data=body, headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        passages = json.load(r)["passages"]
    return dedupe_docs([p["chunk_id"] for p in passages]), (time.perf_counter() - t) * 1000


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--out", default=None, help="file name under outputs/results/extras/ (default served_metrics.json)")
    a = ap.parse_args()
    gold = load_gold()[:a.limit] if a.limit else load_gold()
    with urllib.request.urlopen(a.api + "/health", timeout=30) as r:
        health = json.load(r)
    with urllib.request.urlopen(a.api + "/stats", timeout=120) as r:
        stats = json.load(r)
    run, ms = {}, {}
    for i, g in enumerate(gold, 1):
        run[g["qid"]], took = ask(a.api, g["query"], (g.get("meta") or {}).get("doc_types", ()))
        ms.setdefault(g["task"], []).append(took)
        if i % 300 == 0:
            print(f"{i} of {len(gold)}", flush=True)
    tasks = sorted({g["task"] for g in gold})
    keep = ("R@1", "R@5", "R@10", "MRR@10", "nDCG@10")
    per = {t: evaluate_run(run, [g for g in gold if g["task"] == t]) for t in tasks}
    out = {"measured": time.strftime("%Y-%m-%d %H:%M"), "queries": len(gold), "serving": health, "corpus_served": (stats.get("updates") or {}).get("serving") or {"documents": stats["corpus"]["total"], "chunks": stats["chunks"]},
           "updates": {k: v for k, v in (stats.get("updates") or {}).items() if k != "serving"} or None,
           "tasks": {t: {m: round(per[t][m], 4) for m in keep} | {"n": per[t]["n"], "median_ms": round(float(np.median(ms[t]))), "p95_ms": round(float(np.percentile(ms[t], 95)))} for t in tasks}}
    out["macro"] = {m: round(float(np.mean([per[t][m] for t in tasks])), 4) for m in keep}
    path = RESULTS_DIR / "extras" / (a.out or ("served_metrics.json" if not a.limit else "served_metrics.smoke.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1))
    print(json.dumps({"macro": out["macro"], "tasks": {t: out["tasks"][t]["R@5"] for t in tasks}}, indent=1)); print("written", path)


if __name__ == "__main__":
    main()
