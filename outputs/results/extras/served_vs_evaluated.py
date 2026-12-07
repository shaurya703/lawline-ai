"""Compare served /retrieve top-5 documents with the evaluated routed run for a seeded sample of gold queries."""
import json, urllib.request, sys, numpy as np, time
sys.path.insert(0, ".")
from lawline.eval.metrics import dedupe_docs, recall_at_k
gold = [json.loads(l) for l in open("data/processed/gold_all.jsonl")]
runs = json.load(open("outputs/results/ablation_ft/runs.json"))
R = "routed: dense (narrative) | faiss+bm25+kg+rerank (question)"
rng = np.random.default_rng(13)
pick = []
for t, n in (("bns_qa", 20), ("const_qa", 20), ("ipc_facts", 10)):
    g = [x for x in gold if x["task"] == t]
    pick += [g[i] for i in rng.choice(len(g), n, replace=False)]
rows = []
for g in pick:
    body = json.dumps({"question": g["query"], "use_llm": False}).encode()
    d = json.loads(urllib.request.urlopen(urllib.request.Request("http://localhost:8000/retrieve", body, {"Content-Type": "application/json"}), timeout=120).read())
    served = dedupe_docs([p["chunk_id"] for p in d["passages"]])[:5]
    ev = runs[R][g["qid"]][:5]
    slot = any("kg-slot" in (p.get("sources") or []) for p in d["passages"])
    rel = set(g["relevant"])
    rows.append({"qid": g["qid"], "task": g["task"], "same_top5_set": set(served) == set(ev), "overlap": len(set(served) & set(ev)),
                 "served_R@5": recall_at_k(served, rel, 5), "eval_R@5": recall_at_k(ev, rel, 5), "kg_slot_fired": slot})
out = {"measured_at": time.strftime("%Y-%m-%d %H:%M"), "api": "http://localhost:8000 (faiss_ft, updates overlay gen-0001)", "rows": rows, "by_task": {}}
for t in ("bns_qa", "const_qa", "ipc_facts"):
    s = [r for r in rows if r["task"] == t]
    out["by_task"][t] = {"n": len(s), "same_top5_set": sum(r["same_top5_set"] for r in s), "mean_overlap_of_5": float(np.mean([r["overlap"] for r in s])),
                         "served_R@5": float(np.mean([r["served_R@5"] for r in s])), "eval_R@5": float(np.mean([r["eval_R@5"] for r in s])),
                         "recall_disagreements": sum(r["served_R@5"] != r["eval_R@5"] for r in s), "kg_slot_fired": sum(r["kg_slot_fired"] for r in s)}
json.dump(out, open("outputs/results/extras/served_vs_evaluated.json", "w"), indent=2)
print(json.dumps(out["by_task"], indent=1))
