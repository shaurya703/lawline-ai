"""python -m lawline.updates drill

A rehearsal of a change in the law, end to end, in a scratch directory. Nothing under data/updates or data/inbox is
read or written; the base corpus and its indices are only read.

Part 1 uses real law: the Bankers' Books Evidence Act, 2026 (Act 15 of 2026, in force 1 October 2026), which repeals
the Bankers' Books Evidence Act, 1891 that the base corpus holds. Its sections are the official text as India Code
serves it (saved beside this file on 6 December 2026 so the rehearsal does not depend on the network).
Part 2 rewords one of those sections to show an amendment travelling through the same path. That text is invented
for the rehearsal, says so in its own words, and never leaves the scratch directory.
"""
from __future__ import annotations
import difflib, json, os, shutil, tempfile, time
from pathlib import Path
from ..config import RetrievalConfig
from . import pipeline, status, store

DATA = Path(__file__).with_name("drill_bankers_books_2026.json")
QUESTION = "How is an entry in a banker's book proved in court?"
MARK = "DRILL TEXT, NOT LAW"


def _show(retriever, question: str, log) -> list[str]:
    rr = retriever.retrieve(question, RetrievalConfig(final_k=5, doc_types=("statute",)))
    for p in rr.passages:
        tag = (p.meta.get("status") or {}).get("state") or ("added by update" if (p.meta.get("updated") or {}).get("kind") == "added" else
               "amended by update" if p.meta.get("updated") else "")
        log(f"      {p.rank}. {p.chunk.citation[:78]:<78} {('[' + tag.replace('_', ' ') + ']') if tag else ''}")
    return [p.chunk.doc_id for p in rr.passages]


def drill(quick: bool = True, log=print) -> int:
    from ..data.chunking import load_chunks
    from ..index.embedder import get_embedder
    from ..retrieval.hybrid import HybridRetriever
    scratch = Path(tempfile.mkdtemp(prefix="lawline-drill-"))
    keep = {k: os.environ.get(k) for k in ("LAWLINE_UPDATES_DIR", "LAWLINE_INBOX_DIR")}
    os.environ["LAWLINE_UPDATES_DIR"], os.environ["LAWLINE_INBOX_DIR"] = str(scratch / "updates"), str(scratch / "inbox")
    status.reload()
    t0 = time.time()
    try:
        log(f"Rehearsal in {scratch} (the live update state is not touched)\n")
        tag, model = pipeline.serving_model()
        chunks = load_chunks(); embedder = get_embedder(model)
        make = lambda overlay: HybridRetriever(faiss_tag=tag, embed_model=model, chunks=chunks, overlay=overlay)
        gate_n = 200 if quick else None
        run = lambda: pipeline.run(["inbox"], gate_n=gate_n, chunks=chunks, embedder=embedder, retriever_factory=make, log=lambda m: log("      " + m))

        log(f"1. Before. Question: {QUESTION}")
        _show(make(None), QUESTION, log)

        log("\n2. A new Act is detected and prepared (official text from India Code), and waits for a person.")
        records = json.loads(DATA.read_text(encoding="utf-8"))
        store.write_json(pipeline.pending_dir() / "indiacode-bankers-books-evidence-act-2026.json",
                         {"proposal": {"name": "indiacode-bankers-books-evidence-act-2026", "title": "Bankers' Books Evidence Act, 2026", "source": "india_code",
                                       "url": records[0]["authority_url"], "prepared": store.iso(), "notes": ["rehearsal copy of the official text"]}, "records": records})
        for p in pipeline.pending():
            log(f"      pending: {p['title']}: {p['provisions']} provisions, {p['notices']} repeal notice(s)")
        pipeline.approve("indiacode-bankers-books-evidence-act-2026", "drill")
        log("      approved (by: drill). Taking it in:")
        r = run()
        g = r.get("gate") or {}
        log(f"      -> {r['status']} as {r.get('generation')}: {r['counts']['added']} provisions added, {r['counts']['notices']} notice; "
            f"gate Recall@5 {g['base']['macro_R@5']:.3f} -> {g['updated']['macro_R@5']:.3f} on {g['base']['queries']} queries, "
            f"{g['reachability']['found']}/{g['reachability']['checked']} new provisions reachable")
        if r["status"] != "promoted":
            log("      the rehearsal stops here: the gate did not pass"); return 1

        log("\n3. After. The same question:")
        ids = _show(make("auto"), QUESTION, log)
        ok_new = any("bankers-books-evidence-act-2026" in i for i in ids)

        log("\n4. An amendment (invented text, marked as such) rewords section 5 of that Act.")
        old = next(x for x in records if x.get("section") == "5")
        new_text = old["text"] + f" [{MARK}: this sentence was added by the update rehearsal to show an amendment being taken in.]"
        store.write_json(store.inbox() / "drill-amendment.json", [{**old, "text": new_text, "effective_date": store.iso()[:10],
                                                                   "authority": f"{MARK} (rehearsal amendment)", "authority_url": None}])
        r2 = run()
        log(f"      -> {r2['status']} as {r2.get('generation')}: {r2['counts']['amended']} provision amended")
        doc_id = "statute::bankers-books-evidence-act-2026::5"
        versions = store.versions_of(doc_id)
        log(f"      previous wording archived: {len(versions)} version(s), current until {versions[-1]['valid_to'] if versions else '?'}")
        added = [w for w in difflib.ndiff(old["text"].split(), new_text.split()) if w.startswith("+ ")]
        log(f"      difference: {len(added)} words added, 0 removed")
        hit = MARK in " ".join(p.chunk.text for p in make("auto").retrieve("update rehearsal amendment banker's book entries", RetrievalConfig(final_k=5, doc_types=("statute",))).passages)
        log(f"      the new wording is what retrieval returns: {'yes' if hit else 'NO'}")

        log("\n5. Roll back the amendment.")
        rb = pipeline.rollback()
        gone = MARK not in " ".join(p.chunk.text for p in make("auto").retrieve("update rehearsal amendment banker's book entries", RetrievalConfig(final_k=5, doc_types=("statute",))).passages)
        log(f"      now serving {rb['generation']}; the invented sentence is gone: {'yes' if gone else 'NO'}")
        rb2 = pipeline.rollback()
        log(f"      rolled back once more: serving {rb2['generation'] or 'the base corpus'}")

        passed = ok_new and r2["status"] == "promoted" and bool(versions) and hit and gone
        log(f"\n{'Rehearsal passed' if passed else 'Rehearsal FAILED'} in {time.time() - t0:.0f} s. Scratch directory removed; live state untouched.")
        return 0 if passed else 1
    finally:
        for k, v in keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        status.reload()
        shutil.rmtree(scratch, ignore_errors=True)
