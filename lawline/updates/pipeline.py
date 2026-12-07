"""check -> fetch -> diff -> build a generation -> gate -> promote.

`check()` asks each source whether anything upstream differs from what was last taken in. `run()` does the rest for
the sources that changed: it fetches the new and reworded documents, classifies each against the corpus as served
(added, amended, or already held), builds a generation that embeds only the new chunks, runs the gate, and moves the
`CURRENT` pointer if the gate passes. An amended provision's previous wording is archived with the dates it was
current. Nothing in the base corpus or its indices is touched, and `rollback()` undoes a run by moving the pointer back.

Judgments go through on their own. Statute changes found by a source are written to data/updates/pending/ as a
proposal; `approve()` moves a proposal to the inbox with the approver's name, and the next run takes it in.
"""
from __future__ import annotations
import os
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from ..config import CORPUS_PATH, CORPUS_VERSION, FINETUNED_EMBEDDING_MODEL, BASE_EMBEDDING_MODEL
from ..data.schema import read_jsonl
from . import gate as _gate, sources as _sources, status as _status, store
from .overlay import Overlay, build_generation, doc_hash, prune


def serving_model() -> tuple[str, str]:
    """(faiss tag, embedding model) the API serves with: the same environment variables, the same defaults."""
    tag = os.environ.get("LAWLINE_FAISS_TAG") or ("ft" if (Path(FINETUNED_EMBEDDING_MODEL) / "model.safetensors").exists() else "base")
    return tag, os.environ.get("LAWLINE_EMBED_MODEL") or (FINETUNED_EMBEDDING_MODEL if tag == "ft" else BASE_EMBEDDING_MODEL)


def _select(names) -> list[_sources.Source]:
    return [_sources.get(n) for n in names] if names else list(_sources.REGISTRY)


def cadence_of(src: _sources.Source, state: dict) -> str:
    return (state["sources"].get(src.name) or {}).get("cadence") or os.environ.get(f"LAWLINE_UPDATE_CADENCE_{src.name.upper()}") or os.environ.get("LAWLINE_UPDATE_CADENCE") or src.cadence


def set_cadence(cadence: str, names=None) -> dict:
    if cadence not in store.CADENCES:
        raise ValueError(f"unknown cadence {cadence!r}; choose from {', '.join(store.CADENCES)}")
    state = store.load_state()
    for src in _select(names):
        state["sources"].setdefault(src.name, {})["cadence"] = cadence
    store.save_state(state)
    return {s.name: cadence_of(s, state) for s in _sources.REGISTRY}


def due(names=None, at=None) -> list[str]:
    state = store.load_state()
    # a source already seen to have changed (by a manual check, or a run that left work over) is due whatever its cadence
    return [s.name for s in _select(names) if (state["sources"].get(s.name) or {}).get("pending")
            or store.is_due((state["sources"].get(s.name) or {}).get("last_checked"), cadence_of(s, state), at)]


def check(names=None, due_only: bool = False, save: bool = True, at=None) -> dict:
    """Fingerprint each source. Returns name -> {changed, fingerprint, ...}; `changed` also when an earlier run left work over."""
    state = store.load_state(); out = {}
    for src in _select(names):
        st = state["sources"].setdefault(src.name, {})
        if due_only and not st.get("pending") and not store.is_due(st.get("last_checked"), cadence_of(src, state), at):
            out[src.name] = {"changed": False, "skipped": "not due"}
            continue
        try:
            fp = src.fingerprint()
        except Exception as e:                    # the network is down, or the source moved: report, do not stop the others
            # last_checked is left as it was: a check that failed has not happened, so the next scheduled run tries again
            st["last_error"] = f"{type(e).__name__}: {e}"[:300]; st["last_attempt"] = store.iso()
            out[src.name] = {"changed": False, "error": st["last_error"]}
            continue
        known = st["fingerprint"] if "fingerprint" in st else src.baseline()
        changed = fp != known or bool(st.get("backlog"))
        st.update(last_checked=store.iso(), upstream=fp, pending=changed, last_error=None)
        out[src.name] = {"changed": changed, "fingerprint": fp, "detail": src.describe(fp)}
    if save:
        store.save_state(state)
    return out


def _live_view(parent: Overlay | None, corpus_path) -> tuple[dict, dict]:
    """doc_id -> wording hash and doc_id -> source for the corpus as served."""
    if not Path(corpus_path).exists():
        raise FileNotFoundError(f"{corpus_path} is needed to take in updates (python -m lawline.bootstrap --corpus fetches it)")
    hashes, origin = {}, {}
    for d in read_jsonl(corpus_path):
        hashes[d["doc_id"]] = doc_hash(d["text"]); origin[d["doc_id"]] = d["source"]
    for d in (parent.docs() if parent else []):
        hashes[d["doc_id"]] = doc_hash(d["text"]); origin[d["doc_id"]] = d["source"]
    return hashes, origin


def _statute_index(parent: Overlay | None, corpus_path):
    """(Act -> section numbers held, Act -> its words) over the served statutes, as lawline.data.expand builds them."""
    from ..data.expand import norm_section, _words
    have, words = defaultdict(set), defaultdict(list)
    gone = parent.superseded() if parent else set()
    rows = [d for d in read_jsonl(corpus_path) if d["doc_id"] not in gone] + (parent.docs() if parent else [])
    for d in rows:
        if d["doc_type"] == "statute":
            have[d["act"]].add(norm_section(d["section"])); words[d["act"]].extend(_words(d["text"]))
    return dict(have), {a: " " + " ".join(w) + " " for a, w in words.items()}


def _old_wordings(ids: set[str], parent: Overlay | None, corpus_path) -> dict[str, dict]:
    out = {}
    if ids:
        for d in read_jsonl(corpus_path):
            if d["doc_id"] in ids:
                out[d["doc_id"]] = d
        for d in (parent.docs() if parent else []):
            if d["doc_id"] in ids:
                out[d["doc_id"]] = d
    return out


def _change_row(doc: dict, kind: str, source: str) -> dict:
    cite = f"Section {doc.get('section')}, {doc.get('act')}" if doc["doc_type"] == "statute" else ", ".join(str(x) for x in (doc["title"], doc.get("court"), doc.get("year")) if x)
    return {"doc_id": doc["doc_id"], "kind": kind, "doc_type": doc["doc_type"], "title": doc["title"][:200], "citation": cite,
            "source": source, "date": doc.get("date"), "effective_date": (doc.get("extra") or {}).get("effective_date"),
            "authority": (doc.get("extra") or {}).get("authority"), "url": (doc.get("extra") or {}).get("authority_url") or (doc.get("extra") or {}).get("source_url")}


def run(names=None, due_only: bool = False, max_new: int | None = None, dry_run: bool = False, gate: bool = True,
        gate_n: int | None = 400, tolerance: float = _gate.TOLERANCE, trigger: str = "manual", force: bool = False,
        corpus_path=CORPUS_PATH, chunks=None, embedder=None, retriever_factory=None, log=print) -> dict:
    """One update run. Returns the run record (also appended to the history unless `dry_run`).
    `chunks`, `embedder` and `retriever_factory` exist for tests; a real run loads what the API serves with."""
    with store.lock("dry run" if dry_run else "run"):
        rid, started = store.new_run_id(), store.iso()
        record: dict = {"run_id": rid, "trigger": trigger, "started": started, "base": CORPUS_VERSION, "sources": {}}
        def finish(status: str, changes=None, **more) -> dict:
            record.update(status=status, finished=store.iso(), **more)
            if not dry_run:
                store.append_run(record, changes)
            return record

        checked = check(names, due_only, save=not dry_run)
        state = store.load_state()
        todo = [s for s in _select(names) if checked.get(s.name, {}).get("changed")]
        record["sources"] = {n: {k: v for k, v in c.items() if k != "fingerprint"} for n, c in checked.items()}
        if not todo:
            return finish("no_change", counts={"added": 0, "amended": 0, "notices": 0})

        parent = Overlay.resolve("auto")
        live_hash, live_source = _live_view(parent, corpus_path)
        fetched: dict[str, _sources.Fetched] = {}
        for src in todo:
            ctx = _sources.Context(live_hash=live_hash, live_source=live_source, state=state["sources"].get(src.name, {}),
                                   fingerprint=checked[src.name]["fingerprint"], cache=store.root() / "cache", max_new=max_new,
                                   statutes=lambda: _statute_index(parent, corpus_path), log=log)
            try:
                fetched[src.name] = src.fetch(ctx)
            except Exception as e:
                record["sources"][src.name]["error"] = f"{type(e).__name__}: {e}"[:300]
                log(f"{src.name}: {record['sources'][src.name]['error']}")
                continue
            record["sources"][src.name].update(skipped=fetched[src.name].skipped, notes=fetched[src.name].notes)

        # ---- diff against the corpus as served
        new_docs: dict[str, dict] = {}; changes: list[dict] = []; notices: list[dict] = []; proposals: list[dict] = []
        today = store.iso()[:10]
        for name, got in fetched.items():
            rows = []
            for prop in got.proposals:                         # statute changes wait for a person
                if not dry_run:
                    store.write_json(pending_dir() / f"{prop['name']}.json", {"proposal": {k: prop[k] for k in ("name", "title", "url", "notes")} | {"source": name, "prepared": store.iso(), "run_id": rid},
                                                                             "records": prop["records"]})
                proposals.append({"name": prop["name"], "title": prop["title"], "source": name, "url": prop.get("url"),
                                  "provisions": sum(1 for r in prop["records"] if not r.get("status")), "notices": sum(1 for r in prop["records"] if r.get("status"))})
            for doc in got.documents:
                old = live_hash.get(doc.doc_id)
                if old == doc_hash(doc.text) or doc.doc_id in new_docs:
                    continue                                   # already held in this wording
                kind = "added" if old is None else "amended"
                d = asdict(doc)
                d["extra"]["update"] = {"kind": kind, "run_id": rid, "date": today, "source": name,
                                        **({"effective_date": doc.extra["effective_date"]} if doc.extra.get("effective_date") else {})}
                rows.append((kind, d))
            reworded = sum(k == "amended" for k, _ in rows)
            for kind, d in rows:
                new_docs[d["doc_id"]] = d; changes.append(_change_row(d, kind, name))
            for s in got.statuses:
                notices.append(s); changes.append({"doc_id": None, "kind": "notice", "doc_type": "statute", "title": _status.note(s),
                                                   "citation": (f"Section {s['section']}, " if s.get("section") else "") + s["act"], "source": name,
                                                   "date": None, "effective_date": s.get("effective_date"), "authority": s.get("authority"), "url": s.get("authority_url")})
            record["sources"][name].update(added=sum(k == "added" for k, _ in rows), amended=reworded, notices=len(got.statuses), proposals=len(got.proposals))
        counts = {"added": sum(c["kind"] == "added" for c in changes), "amended": sum(c["kind"] == "amended" for c in changes), "notices": len(notices)}
        record["counts"] = counts
        if proposals:
            record["proposals"] = proposals

        def commit_sources(applied: bool):
            """Remember what was taken in, so the next check compares against it."""
            for name, got in fetched.items():
                if "error" in record["sources"][name]:
                    continue
                st = state["sources"].setdefault(name, {})
                st.update(got.state)
                st["fingerprint"] = checked[name]["fingerprint"]
                if got.done:
                    got.done(rid)
                    try:
                        st["fingerprint"] = _sources.get(name).fingerprint()
                    except Exception:
                        pass
                st["pending"] = bool(st.get("backlog"))
                if applied and (record["sources"][name].get("added") or record["sources"][name].get("amended") or record["sources"][name].get("notices")):
                    st["last_changed"] = store.iso()
            store.save_state(state)

        if not new_docs and not notices:
            if not dry_run:
                commit_sources(False)
            failed = any("error" in s for s in record["sources"].values())      # nothing came in because a source could not be read
            return finish("awaiting_approval" if proposals else "failed" if failed else "no_change")
        if dry_run:
            record["plan"] = changes[:50]
            return finish("dry_run")

        # ---- notices only: nothing to index
        if not new_docs:
            _status.add_runtime(notices)
            commit_sources(True)
            return finish("promoted", changes, generation=store.current())

        # ---- build
        tag, model = serving_model()
        if chunks is None:
            from ..data.chunking import load_chunks
            log("loading the base chunks"); chunks = load_chunks()
        if embedder is None:
            from ..index.embedder import get_embedder
            embedder = get_embedder(model)
        docs = {d["doc_id"]: d for d in (parent.docs() if parent else [])} | new_docs
        name = store.next_generation()
        before = store.read_json(store.root() / "state.json", {})
        ov = build_generation(name, chunks, corpus_path, docs, parent, embedder, tag, model,
                              meta={"run_id": rid, "base_version": CORPUS_VERSION}, log=log)
        store.write_json(ov.dir / "state_before.json", before)
        store.write_json(ov.dir / "undo.json", {"run_id": rid, "sources": {n: (before.get("sources") or {}).get(n) for n in fetched},
                                               "status": _status._entries(store.root() / "status.json")})
        record.update(generation=name, parent=parent.name if parent else None, build=ov.manifest["counts"])

        # ---- gate
        if gate:
            if retriever_factory is None:
                from ..retrieval.hybrid import HybridRetriever
                def retriever_factory(overlay):
                    return HybridRetriever(faiss_tag=tag, embed_model=model, chunks=chunks, overlay=overlay)
            amended_ids = {c["doc_id"] for c in changes if c["kind"] == "amended"}
            verdict = _gate.run(lambda: retriever_factory(ov.dir), lambda: retriever_factory(None), ov, list(new_docs.values()),
                                n=gate_n, tolerance=tolerance, amended=amended_ids, log=log)
            record["gate"] = verdict
            store.write_json(ov.dir / "gate.json", verdict)
            if not verdict["passed"]:
                ov.dir.rename(ov.dir.with_name(name + ".rejected"))
                log(f"gate failed: {verdict.get('reason')}")
                return finish("rejected", changes)
        else:
            record["gate"] = {"passed": None, "reason": "skipped on request"}

        # ---- promote
        old_ids = {c["doc_id"] for c in changes if c["kind"] == "amended"}
        olds = _old_wordings(old_ids, parent, corpus_path)
        store.append_versions([{"doc_id": i, "title": d["title"], "text": d["text"], "hash": doc_hash(d["text"]), "source": d["source"],
                                "valid_from": ((d.get("extra") or {}).get("update") or {}).get("effective_date") or ((d.get("extra") or {}).get("update") or {}).get("date"),
                                "valid_to": (new_docs[i]["extra"]["update"].get("effective_date") or today), "superseded_by": rid} for i, d in olds.items()])
        if notices:
            _status.add_runtime(notices)
        store.set_current(name)
        commit_sources(True)
        prune()
        log(f"promoted {name}: {counts['added']} added, {counts['amended']} amended, {counts['notices']} notices")
        return finish("promoted", changes)


# ------------------------------------------------------------------------------------------------ approval
def pending_dir() -> Path:
    return store.root() / "pending"


def pending() -> list[dict]:
    """Proposals waiting for a decision, oldest first."""
    out = []
    d = pending_dir()
    for f in sorted(d.glob("*.json")) if d.exists() else []:
        data = store.read_json(f) or {}
        recs = data.get("records", [])
        out.append({**data.get("proposal", {}), "name": f.stem, "provisions": sum(1 for r in recs if not r.get("status")), "notices": sum(1 for r in recs if r.get("status")),
                    "sections": [{"section": r.get("section"), "title": r.get("title"), "words": len(str(r.get("text", "")).split())} for r in recs if not r.get("status")][:400],
                    "drafted_notices": [{k: r.get(k) for k in ("act", "status", "effective_date", "successor", "authority")} for r in recs if r.get("status")]})
    return out


def sync_act(act_name: str, corpus_path=CORPUS_PATH) -> dict:
    """Prepare a proposal that brings one Act the corpus holds up to the consolidated text India Code serves today.
    This is how an amendment to an existing Act is taken in when no Gazette entry was filed for it: the whole Act is
    compared with the official text and offered for approval, section by section, under the same identifiers."""
    parent = Overlay.resolve("auto")
    gone = parent.superseded() if parent else set()
    rows = [d for d in read_jsonl(corpus_path) if d["doc_type"] == "statute" and d["doc_id"] not in gone] + [d for d in (parent.docs() if parent else []) if d["doc_type"] == "statute"]
    names = {d["act"] for d in rows}
    act = act_name if act_name in names else next((n for n in sorted(names) if _sources.same_act(n, act_name)), None)
    if act is None:
        raise ValueError(f"the corpus holds no Act named {act_name!r} (names are as GET /acts lists them)")
    held = {str(d["section"]): d["text"] for d in rows if d["act"] == act}
    prop = _sources.IndiaCode().official_text(act, held)
    rid = store.new_run_id()
    store.write_json(pending_dir() / f"{prop['name']}.json", {"proposal": {k: prop[k] for k in ("name", "title", "url", "notes")} | {"source": "india_code", "prepared": store.iso(), "run_id": rid},
                                                             "records": prop["records"]})
    summary = {"name": prop["name"], "title": prop["title"], "source": "india_code", "url": prop["url"], "provisions": len(prop["records"]), "notices": 0}
    store.append_run({"run_id": rid, "trigger": "manual", "started": store.iso(), "finished": store.iso(), "status": "awaiting_approval", "base": CORPUS_VERSION,
                      "sources": {"india_code": {"changed": True, "notes": prop["notes"], "proposals": 1}}, "counts": {"added": 0, "amended": 0, "notices": 0}, "proposals": [summary]})
    return summary | {"notes": prop["notes"]}


def _proposal(name: str) -> Path:
    f = pending_dir() / f"{name}.json"
    if "/" in name or name.startswith(".") or not f.exists():
        raise ValueError(f"no pending proposal named {name!r}")
    return f


def approve(name: str, by: str) -> dict:
    """Move a proposal to the inbox, stamped with who approved it and when. The next run takes it in. Every record is
    validated first, so a proposal that the inbox would refuse is not approved."""
    by = (by or "").strip()
    if not by:
        raise ValueError("say who approves: --by NAME")
    f = _proposal(name)
    data = store.read_json(f) or {}
    stamp = {"approved_by": by, "approved_at": store.iso()}
    records = [{k: v for k, v in r.items() if k != "drafted"} | stamp for r in data.get("records", [])]
    for i, r in enumerate(records, 1):
        _sources.Inbox.parse(r, f"{name} record {i}")           # raises SourceError with the reason
    store.inbox().mkdir(parents=True, exist_ok=True)
    store.write_json(store.inbox() / f"{name}.json", records)
    done = pending_dir() / "approved"; done.mkdir(parents=True, exist_ok=True)
    f.rename(done / f.name)
    return {"name": name, "records": len(records), **stamp}


def reject(name: str, by: str = "", reason: str = "") -> dict:
    f = _proposal(name)
    data = store.read_json(f) or {}
    data["rejected"] = {"by": by, "at": store.iso(), "reason": reason}
    done = pending_dir() / "rejected"; done.mkdir(parents=True, exist_ok=True)
    store.write_json(done / f.name, data); f.unlink()
    return {"name": name, **data["rejected"]}


def _undo(gen: str) -> dict:
    """What undoing a generation puts back: the saved state of the sources that fed it, and the register of notices
    as it stood before. Generations built before this record existed fall back on their whole-state snapshot,
    narrowed to the sources their run took documents from."""
    d = store.generation_dir(gen)
    undo = store.read_json(d / "undo.json")
    if undo is not None:
        return undo
    manifest = store.read_json(d / "manifest.json", {}) or {}
    before = store.read_json(d / "state_before.json", {}) or {}
    run = next((r for r in store.runs() if r.get("run_id") == manifest.get("run_id")), {})
    fed = [n for n, v in (run.get("sources") or {}).items() if v.get("added") or v.get("amended") or v.get("notices")]
    return {"run_id": manifest.get("run_id"), "sources": {n: (before.get("sources") or {}).get(n) for n in fed}, "status": None}


def rollback(to: str | None = None) -> dict:
    """Serve the previous generation again (or an earlier one, or the base corpus with `to="base"`).

    Every generation between the one being served and the target is undone, newest first. For each: the sources that
    fed it go back to what they had taken in before it (so its documents are offered again by the next run; cadences
    and the other sources are left as they are), the approved files it took from the inbox return to the inbox, and
    the register of notices returns to what it was before that run. A run that carried only notices built no
    generation and is not undone here: withdraw a notice by filing an `in_force` entry for the same Act."""
    with store.lock("rollback"):
        cur = store.current()
        if cur is None:
            raise ValueError("the base corpus is being served; there is nothing to roll back")
        chain, g = [], cur                                 # the generation being served and its ancestors, newest first
        while g:
            chain.append(g)
            g = (store.read_json(store.generation_dir(g) / "manifest.json", {}) or {}).get("parent")
        target = chain[1] if to is None and len(chain) > 1 else (None if to in (None, "base", "") else to)
        if target is not None and target not in chain[1:]:
            raise ValueError(f"no such generation: {target}" if target not in store.generations() else f"{target} is not an ancestor of {cur}")
        undone = chain[:chain.index(target)] if target else chain
        state = store.load_state()
        status_before = None
        for gen in undone:
            undo = _undo(gen)
            for name, saved in (undo.get("sources") or {}).items():
                cadence = (state["sources"].get(name) or {}).get("cadence")
                state["sources"][name] = dict(saved or {})
                if cadence:
                    state["sources"][name]["cadence"] = cadence
            if undo.get("status") is not None:
                status_before = undo["status"]             # the oldest undone generation's snapshot is applied last
            done = store.inbox() / "processed" / str(undo.get("run_id"))
            if undo.get("run_id") and done.is_dir():       # the approved files this run took in wait in the inbox again
                for f in sorted(done.iterdir()):
                    if not (store.inbox() / f.name).exists():
                        f.rename(store.inbox() / f.name)
        store.set_current(target)
        store.save_state(state)
        if status_before is not None:
            store.write_json(store.root() / "status.json", {"entries": status_before})
            _status.reload()
        record = {"run_id": store.new_run_id("rb"), "trigger": "manual", "started": store.iso(), "finished": store.iso(), "status": "rolled_back",
                  "base": CORPUS_VERSION, "generation": target, "undone": cur, "undone_generations": undone, "sources": {},
                  "counts": {"added": 0, "amended": 0, "notices": 0}}
        store.append_run(record)
        return record


def overview() -> dict:
    """Everything the status page shows: what is being served, the sources and when each is next due, the last run."""
    state = store.load_state()
    cur = store.current()
    manifest = store.read_json(store.generation_dir(cur) / "manifest.json", {}) if cur else None
    last = store.runs(1)
    srcs = []
    for s in _sources.REGISTRY:
        st = state["sources"].get(s.name, {})
        cadence = cadence_of(s, state)
        srcs.append({"name": s.name, "label": s.label, "kind": s.kind, "url": s.url, "licence": s.licence, "cadence": cadence, "snapshot": s.snapshot,
                     "approval": s.kind == "statutes",
                     "last_checked": st.get("last_checked"), "last_changed": st.get("last_changed"), "next_due": store.next_due(st.get("last_checked"), cadence),
                     "pending": bool(st.get("pending")), "backlog": int(st.get("backlog") or 0), "error": st.get("last_error"),
                     "upstream": s.describe(st.get("upstream"))})
    return {"enabled": store.enabled(), "base_version": CORPUS_VERSION, "generation": cur,
            "counts": (manifest or {}).get("counts"), "live": (manifest or {}).get("live"),
            "updated_at": (manifest or {}).get("created_at"), "sources": srcs, "last_run": last[0] if last else None,
            "cadences": list(store.CADENCES), "job": store.lock_holder(), "notices": len(_status._entries(store.root() / "status.json")),
            "pending": len(pending()), "not_in_force": len(_status.entries())}
