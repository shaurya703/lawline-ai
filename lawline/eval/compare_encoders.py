"""Other embedding models on the LawLine benchmark.

Each model embeds the same 204,426 chunks of the base corpus and answers the same 1,810 frozen queries by dense
retrieval alone, scored exactly as the dense rows of lawline.eval.run_ablation are: exact inner-product search over
unit vectors, the statute-or-judgment scope that a query's gold label carries, chunks collapsed to documents, the
metrics of lawline.eval.metrics. The harness first replays the two encoders the project already has from their saved
indices and checks that it reproduces the published dense rows; a figure for another model is only as good as that check.

    python -m lawline.eval.compare_encoders                      # all models below; each takes 10 to 90 minutes
    python -m lawline.eval.compare_encoders --models sentence-transformers/all-MiniLM-L6-v2
    python -m lawline.eval.compare_encoders --limit 3000         # smoke run on the first chunks (figures meaningless)

Results: outputs/results/extras/encoder_comparison.json and .md. Embeddings are kept under
outputs/results/extras/encoders/ so an interrupted run resumes and a finished model is not embedded twice.
"""
from __future__ import annotations
import argparse, json, re, time
from pathlib import Path
import numpy as np
from ..config import INDEX_DIR, RESULTS_DIR, FINETUNED_EMBEDDING_MODEL
from .gold import load_gold
from .metrics import dedupe_docs, evaluate_run

OUT = RESULTS_DIR / "extras"
# name -> (query prefix, passage prefix, what it is)
MODELS = {
    "sentence-transformers/all-MiniLM-L6-v2": ("", "", "general-purpose, 22 M parameters"),
    "intfloat/e5-small-v2": ("query: ", "passage: ", "general-purpose retrieval, 33 M parameters"),
    "BAAI/bge-base-en-v1.5": ("Represent this sentence for searching relevant passages: ", "", "general-purpose retrieval, 109 M parameters"),
    "law-ai/InLegalBERT": ("", "", "BERT pre-trained on Indian legal text, 110 M parameters, mean-pooled (not trained for retrieval)"),
}
PUBLISHED = {"faiss_base": "ablation_base", "faiss_ft": "ablation_ft"}       # saved index -> the ablation whose "faiss" row it must reproduce
TOP = 30


def scopes(gold: list[dict]) -> dict[str, tuple]:
    return {g["qid"]: tuple((g.get("meta") or {}).get("doc_types", ())) for g in gold}


def dense_run(index, ids: list[str], doc_type: list[str], qvecs: np.ndarray, gold: list[dict]) -> dict[str, list[str]]:
    """qid -> ranked document ids, with each query restricted to the document types its gold label names."""
    import faiss
    faiss.omp_set_num_threads(1)
    types = np.array(doc_type)
    allowed = {ty: np.flatnonzero(np.isin(types, ty)).astype("int64") for ty in {s for s in scopes(gold).values() if s}}
    sc, run = scopes(gold), {}
    for g, q in zip(gold, qvecs):
        ty = sc[g["qid"]]
        if ty:
            params = faiss.SearchParameters(sel=faiss.IDSelectorBatch(allowed[ty]))
            _, idx = index.search(q[None, :].astype("float32"), TOP, params=params)
        else:
            _, idx = index.search(q[None, :].astype("float32"), TOP)
        run[g["qid"]] = dedupe_docs([ids[j] for j in idx[0] if j >= 0])
    return run


def table(run: dict, gold: list[dict]) -> dict:
    tasks = sorted({g["task"] for g in gold})
    per = {t: evaluate_run(run, [g for g in gold if g["task"] == t]) for t in tasks}
    keep = ("R@1", "R@5", "R@10", "nDCG@10")
    out = {t: {m: round(per[t][m], 4) for m in keep} for t in tasks}
    out["macro"] = {m: round(float(np.mean([per[t][m] for t in tasks])), 4) for m in keep}
    return out


def embed(model_name: str, texts: list[str], prefix: str, batch: int = 64, show: bool = False) -> np.ndarray:
    import torch
    from sentence_transformers import SentenceTransformer
    device = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
    m = SentenceTransformer(model_name, device=device)
    m.max_seq_length = min(384, m.max_seq_length or 384)          # the length the project's own index was built with
    return m.encode([prefix + t for t in texts] if prefix else texts, batch_size=batch, normalize_embeddings=True,
                    convert_to_numpy=True, show_progress_bar=show).astype("float32")


def replay(tag: str, gold, chunk_types: dict[str, str]) -> dict:
    """The project's own encoder, from its saved index: must give the published dense row."""
    import pandas as pd
    from ..index.embedder import Embedder
    from ..index.faiss_index import FaissIndex
    from ..config import BASE_EMBEDDING_MODEL
    fi = FaissIndex.load(INDEX_DIR / tag)
    model = FINETUNED_EMBEDDING_MODEL if tag == "faiss_ft" else BASE_EMBEDDING_MODEL
    q = Embedder(model).encode_queries([g["query"] for g in gold])
    res = table(dense_run(fi.index, fi.ids, [chunk_types.get(i, "") for i in fi.ids], q, gold), gold)
    saved = pd.read_csv(RESULTS_DIR / PUBLISHED[tag] / "metrics.csv")
    row = saved[(saved.config == "faiss") & (saved.task == "macro")].iloc[0]
    res["published_macro_R@5"] = round(float(row["R@5"]), 4)
    res["reproduces_published"] = abs(res["macro"]["R@5"] - float(row["R@5"])) < 5e-4
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="*", default=list(MODELS))
    ap.add_argument("--limit", type=int, default=None, help="embed only the first N chunks (smoke run)")
    ap.add_argument("--skip-replay", action="store_true")
    a = ap.parse_args()
    import faiss
    from ..data.chunking import load_chunks
    gold = load_gold()
    chunks = load_chunks()
    if a.limit:
        chunks = chunks[:a.limit]
    ids, types, texts = [c.chunk_id for c in chunks], [c.doc_type for c in chunks], [c.text for c in chunks]
    out_path = OUT / ("encoder_comparison.json" if not a.limit else "encoder_comparison.smoke.json")
    res = json.loads(out_path.read_text()) if out_path.exists() else {"chunks": len(chunks), "queries": len(gold), "models": {}}
    res.update(chunks=len(chunks), queries=len(gold))
    if not a.skip_replay and not a.limit:
        for tag in PUBLISHED:
            res["models"][tag] = replay(tag, gold, dict(zip(ids, types))) | {"what": "the project's fine-tuned bge-small (33 M parameters)" if tag == "faiss_ft" else "bge-small off the shelf (33 M parameters), the encoder the project started from"}
            print(tag, res["models"][tag]["macro"], "reproduces the published row:", res["models"][tag]["reproduces_published"], flush=True)
            out_path.write_text(json.dumps(res, indent=1))
    for name in a.models:
        qp, pp, what = MODELS.get(name, ("", "", ""))
        cache = OUT / "encoders" / (re.sub(r"[^A-Za-z0-9]+", "_", name) + (f"_{a.limit}" if a.limit else "") + ".npy")
        t = time.time()
        if cache.exists() and np.load(cache, mmap_mode="r").shape[0] == len(texts):
            vecs, secs = np.load(cache), None
        else:
            print(f"{name}: embedding {len(texts):,} chunks", flush=True)
            vecs = embed(name, texts, pp, show=True); secs = round(time.time() - t)
            cache.parent.mkdir(parents=True, exist_ok=True); np.save(cache, vecs.astype("float16"))
        index = faiss.IndexFlatIP(vecs.shape[1]); index.add(np.ascontiguousarray(vecs, dtype="float32"))
        q = embed(name, [g["query"] for g in gold], qp)
        entry = table(dense_run(index, ids, types, q, gold), gold) | {"what": what, "dim": int(vecs.shape[1])}
        if secs is not None:
            entry["embed_seconds"] = secs
        elif "embed_seconds" in res["models"].get(name, {}):
            entry["embed_seconds"] = res["models"][name]["embed_seconds"]
        res["models"][name] = entry
        print(name, entry["macro"], flush=True)
        out_path.write_text(json.dumps(res, indent=1))
        del vecs, index
    write_markdown(res, out_path.with_suffix(".md"))
    print("written", out_path)


def write_markdown(res: dict, path: Path) -> None:
    tasks = ["bns_qa", "const_qa", "ipc_facts", "sc_case"]
    lines = [f"Dense retrieval alone on the LawLine benchmark: {res['queries']:,} queries over {res['chunks']:,} chunks, Recall@5 at document level.", "",
             "| Encoder | BNS-QA | Constitution-QA | IPC facts | SC cases | Macro R@5 | Macro R@1 | Macro nDCG@10 |", "|---|---|---|---|---|---|---|---|"]
    order = sorted(res["models"].items(), key=lambda kv: -kv[1]["macro"]["R@5"])
    for name, m in order:
        label = {"faiss_ft": "LawLine fine-tuned encoder", "faiss_base": "bge-small-en-v1.5 (off the shelf)"}.get(name, name.split("/")[-1])
        lines.append(f"| {label} | " + " | ".join(f"{m[t]['R@5']:.3f}" for t in tasks) + f" | {m['macro']['R@5']:.3f} | {m['macro']['R@1']:.3f} | {m['macro']['nDCG@10']:.3f} |")
    lines += ["", "What each encoder is:", ""] + [f"- {n.split('/')[-1] if '/' in n else n}: {m.get('what', '')}" for n, m in order]
    path.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
