"""One page that puts the new measurements side by side and says what each is.

    python -m lawline.eval.summary        ->  outputs/results/extras/comparison_summary.md

It only reads result files that other commands wrote (served_metrics, compare_encoders, compare_llms, significance,
baselines, and the update run record); it measures nothing itself, and leaves out any part whose file is missing.
"""
from __future__ import annotations
import json
from ..config import RESULTS_DIR
from .compare_llms import label as model_label

X = RESULTS_DIR / "extras"
TASKS = [("bns_qa", "BNS-QA"), ("const_qa", "Constitution-QA"), ("ipc_facts", "IPC facts"), ("sc_case", "SC cases")]


def _j(name):
    p = X / name
    return json.loads(p.read_text()) if p.exists() else None


def main() -> None:
    out = ["# New measurements, December 2026", "",
           "Every figure below was produced by a command in this repository from the frozen evaluation data. Nothing here replaces the",
           "published benchmark figures (README, Results); these sit beside them and each is labelled with what it measures.", ""]

    base, upd = _j("served_metrics_base.json"), _j("served_metrics_updated.json") or _j("served_metrics.json")
    if upd:
        out += ["## 1. The benchmark through the live system", "",
                "`python -m lawline.eval.served_metrics`: all 1,810 queries sent to the running API's `/retrieve`, scored on the ten passages it returns.",
                "The published figure (macro Recall@5 0.694) is computed offline from ranked lists of thirty candidates; this is what a user of the deployed system gets.", "",
                "| Corpus served | Documents | Recall@1 | Recall@5 | Recall@10 | MRR@10 | " + " | ".join(f"{n} R@5" for _, n in TASKS) + " |", "|---|---|---|---|---|---|" + "---|" * len(TASKS)]
        for label, d in (("Base corpus v2", base), ("Base + updates of 6 and 7 December 2026 (582 judgments, 839 new provisions, 169 corrected)", upd)):
            if d:
                m = d["macro"]
                out.append(f"| {label} | {d['corpus_served']['documents']:,} | {m['R@1']:.3f} | {m['R@5']:.3f} | {m['R@10']:.3f} | {m['MRR@10']:.3f} | " + " | ".join(f"{d['tasks'][t]['R@5']:.3f}" for t, _ in TASKS) + " |")
        t = upd["tasks"]
        out += ["", "Median response time of `/retrieve` in that run: " + ", ".join(f"{n} {t[k]['median_ms']} ms" for k, n in TASKS if k in t) + ".", ""]

    sig = _j("significance.json")
    enc = _j("encoder_comparison.json")
    if enc:
        out += ["## 2. Other embedding models on the same benchmark", "",
                f"`python -m lawline.eval.compare_encoders`: each model embeds the same {enc['chunks']:,} chunks and answers the same {enc['queries']:,} queries by dense retrieval alone,",
                "scored as the dense rows of the published ablation are. The harness first replays the project's two encoders from their saved indices and reproduces the published dense rows exactly.", "",
                "| Encoder | What it is | " + " | ".join(n for _, n in TASKS) + " | Macro R@5 | Macro R@1 |", "|---|---|" + "---|" * (len(TASKS) + 2)]
        names = {"faiss_ft": "LawLine fine-tuned encoder", "faiss_base": "bge-small-en-v1.5, off the shelf"}
        for k, m in sorted(enc["models"].items(), key=lambda kv: -kv[1]["macro"]["R@5"]):
            out.append(f"| {names.get(k, k.split('/')[-1])} | {m.get('what', '')} | " + " | ".join(f"{m[t]['R@5']:.3f}" for t, _ in TASKS) + f" | {m['macro']['R@5']:.3f} | {m['macro']['R@1']:.3f} |")
        out += ["", "These are single retrievers. The full LawLine system (fine-tuned dense + BM25 + knowledge graph, fused, re-ranked, routed) scores 0.694 offline.", ""]

    llm = _j("llm_comparison.json")
    if llm:
        s = llm["samples"]
        out += ["## 3. General-purpose models answering from memory", "",
                "`python -m lawline.eval.compare_llms`: each model is asked, with no documents, to name the provisions that answer a question (up to five, Act and section),",
                f"on fixed samples of the benchmark (BNS-QA {s['bns_qa']}, Constitution-QA {s['const_qa']}, IPC fact patterns {s['ipc_facts']}), and to answer {s['aibe']} bar-examination questions.",
                "LawLine's row is its saved benchmark run on the same questions. A model stopped by its free daily quota answered fewer questions; the number it answered is given, and the last",
                "columns give LawLine's score on exactly those questions.", "",
                "| System | BNS: right provision first | BNS: in five | Constitution: first | Constitution: in five | IPC facts: recall@5 | Named provisions that do not exist | Bar exam |",
                "|---|---|---|---|---|---|---|---|"]
        def cell(i, t, k):
            return (f"{i[t][k]:.3f}" + (f" (n={i[t]['n']})" if i[t]["n"] != s[t] else "")) if i.get(t) else "n/a"
        for name, e in llm["systems"].items():
            i = e["identify"]
            fab = (f"{e['nonexistent_share'] * 100:.1f} % of {e['provisions_named_in_the_complete_codes']}" if "nonexistent_share" in e
                   else ("none (it returns stored text)" if name.startswith("LawLine") else "n/a"))
            bar = "; ".join(f"{'with LawLine passages ' if t == 'aibe_rag' else 'alone '}{e[t]['accuracy'] * 100:.1f} % (n={e[t]['n']})" for t in ("aibe", "aibe_rag") if t in e) or "n/a"
            out.append(f"| {model_label(name)} | {cell(i, 'bns_qa', 'first_is_right')} | {cell(i, 'bns_qa', 'right_in_five')} | {cell(i, 'const_qa', 'first_is_right')} | "
                       f"{cell(i, 'const_qa', 'right_in_five')} | {cell(i, 'ipc_facts', 'recall_at_5')} | {fab} | {bar} |")
        out += ["", "LawLine on exactly the questions each model answered (right provision in five for BNS and Constitution, recall@5 for IPC facts):", ""]
        for name, e in llm["systems"].items():
            w = e.get("lawline_on_the_same_questions")
            if w:
                out.append(f"- against {model_label(name)}: BNS {cell(w, 'bns_qa', 'right_in_five')}, Constitution {cell(w, 'const_qa', 'right_in_five')}, IPC facts {cell(w, 'ipc_facts', 'recall_at_5')}")
        out += ["", "How to read it. The models had no access to any text; LawLine retrieved from its corpus. \"Do not exist\" counts named provisions of the five complete codes",
                "(IPC, BNS, BNSS, BSA, Constitution) whose section number is not in that code. The hosted models are those reachable with the project's one free-tier key;",
                "two small open models were run on the project laptop (`--models local:<Hugging Face id>`), with the same prompts and no quota. Hosted models of other",
                "vendors need their own keys (`--models groq:… openai:…`). A reply that is a single object, or objects without the enclosing list, is read pair by pair,",
                "so the form of a reply does not decide its score.", ""]

    bl = _j("ipc_baselines.json")
    if bl or sig:
        out += ["## 4. Evidence around the published figures", ""]
        if sig:
            out.append("- Confidence intervals and significance tests for the published rows: `significance.md` (10,000 task-stratified bootstrap resamples).")
        if bl:
            sysm = bl["systems"]
            out.append("- Closed-set baselines on the IPC fact-pattern task (500 queries): " + "; ".join(f"{k} R@5 {v['R@5']:.3f}" for k, v in sysm.items()) + ".")
        out.append("")

    first = True
    for day, what in (("2026-12-06", "Supreme Court judgments added"), ("2026-12-07", "provisions added from 22 statute proposals a person approved")):
        runs = X / "updates_rehearsal" / f"live-run-history-{day}.jsonl"
        if not runs.exists():
            continue
        rec = [json.loads(l) for l in runs.read_text().splitlines() if l.strip()]
        r = next((x for x in rec if x.get("status") == "promoted" and (x.get("gate") or {}).get("base")), None)
        if not r:
            continue
        g = r["gate"]
        if first:
            out += ["## 5. The update runs", ""]; first = False
        out += [f"{day}: {r['counts']['added']} {what}" + (f", {r['counts']['amended']} replaced by their official wording" if r["counts"].get("amended") else "") +
                f"; gate on {g['base']['queries']:,} queries, as measured that day: macro Recall@5 {g['base']['macro_R@5']:.3f} on the base, "
                f"{g['updated']['macro_R@5']:.3f} with the update ({g['change']:+.3f}, limit -{g['tolerance']:.3f}); {g['flipped']['lost']} queries lost, {g['flipped']['gained']} gained; "
                f"{g['reachability']['found']} of {g['reachability']['checked']} sampled new documents reachable.", ""]
    if not first:
        out += ["The gate of 6 December was measured before a later correction to how long queries with no scope are handled (docs/EVALUATION_NOTES.md, section 1);",
                "the gate of 7 December and the table in section 1 are after it.", ""]
    (X / "comparison_summary.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
