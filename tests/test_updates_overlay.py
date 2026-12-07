"""lawline.updates.overlay: wording identity, generations built on a tiny base, the in-memory merge into FAISS and the
chunk list, and HybridRetriever serving a generation end to end. The fake embedder stands in for the model; the Acts
and wordings below are made up for the test and say nothing about the law."""
import json, sys
from dataclasses import asdict, replace
from pathlib import Path
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures" / "updates"))
from updates_fakes import MODEL, TAG, FakeEmbedder, fake_embedder, statute, tiny_index, upd_env  # noqa: E402,F401
from lawline.index.faiss_index import FaissIndex  # noqa: E402
from lawline.updates import overlay, store  # noqa: E402
from lawline.updates.overlay import Overlay, base_fingerprint, build_generation, doc_hash  # noqa: E402

IPC = "Indian Penal Code, 1860"
OLD_420 = "statute::indian-penal-code-1860::420"
NEW_420_TEXT = ("Whoever cheats by means of a forged electronic token and thereby dishonestly induces the person deceived to "
                "deliver any property shall be punished with imprisonment up to ten years. Test wording only.")
ADDED_TEXT = ("Every warehouse keeper shall maintain a register of perishable consignments and produce it on demand before "
              "the inspector. Test wording only.")


def _doc(d, kind, run="r20261201T000000Z"):
    out = asdict(d)
    out["extra"]["update"] = {"kind": kind, "run_id": run, "date": "2026-12-01", "source": "test"}
    return out


@pytest.fixture
def changes():
    amended = statute(IPC, "420", "Cheating", NEW_420_TEXT)
    added = statute("Warehouse Test Act, 2026", "5", "Register of consignments", ADDED_TEXT)
    assert amended.doc_id == OLD_420
    return {amended.doc_id: _doc(amended, "amended"), added.doc_id: _doc(added, "added")}


def _build(name, tiny_chunks, tiny_corpus_path, docs, parent=None, emb=None):
    return build_generation(name, tiny_chunks, tiny_corpus_path, docs, parent, emb or FakeEmbedder(), TAG, MODEL, meta={"run_id": "test"}, log=lambda *_: None)


# ------------------------------------------------------------------------------------------------ identity
def test_doc_hash_ignores_white_space_only():
    a = "Whoever commits murder shall be punished."
    assert doc_hash(a) == doc_hash("  Whoever  commits\nmurder\tshall be punished.\n")
    assert doc_hash(a) != doc_hash(a.replace("murder", "Murder"))
    assert doc_hash(a) != doc_hash(a.rstrip("."))
    assert doc_hash("") == doc_hash(None) == doc_hash("   ")


def test_base_fingerprint_changes_when_an_id_changes(tiny_chunks):
    fp = base_fingerprint(tiny_chunks)
    assert fp == base_fingerprint(list(tiny_chunks)) and fp["chunks"] == len(tiny_chunks)
    renamed = [replace(tiny_chunks[0], chunk_id=tiny_chunks[0].chunk_id + "x")] + tiny_chunks[1:]
    assert base_fingerprint(renamed) != fp
    assert base_fingerprint(tiny_chunks[:-1])["chunks"] == len(tiny_chunks) - 1
    reworded = [replace(tiny_chunks[0], text="other words")] + tiny_chunks[1:]
    assert base_fingerprint(reworded) == fp                 # the fingerprint is of ids, not of wording


# ------------------------------------------------------------------------------------------------ building
def test_build_generation_with_an_added_and_an_amended_document(upd_env, tiny_chunks, tiny_corpus_path, changes):
    emb = FakeEmbedder()
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes, emb=emb)
    assert ov.dir == store.generation_dir("gen-0001") and not ov.dir.with_name("gen-0001.building").exists()
    m = ov.manifest
    assert m["generation"] == "gen-0001" and m["parent"] is None and m["run_id"] == "test"
    assert m["base"] == base_fingerprint(tiny_chunks) and m["faiss_tag"] == TAG and m["embed_model"] == MODEL and m["dim"] == 32
    c = m["counts"]
    assert (c["documents"], c["added"], c["amended"], c["superseded_base_documents"]) == (2, 1, 1, 1)
    assert c["chunks"] == len(ov.chunks()) == c["chunks_embedded"] == emb.encoded and c["chunks_reused"] == 0
    base_docs = len({ch.doc_id for ch in tiny_chunks})
    assert m["live"]["documents"] == base_docs - 1 + 2
    assert m["live"]["chunks"] == len([ch for ch in tiny_chunks if ch.doc_id != OLD_420]) + c["chunks"]
    assert ov.superseded() == {OLD_420}
    assert {k: v["kind"] for k, v in ov.updated().items()} == {OLD_420: "amended", "statute::warehouse-test-act-2026::5": "added"}
    assert ov.hashes()[OLD_420] == doc_hash(NEW_420_TEXT)
    v = ov.vectors()
    assert v.shape == (c["chunks"], 32) and v.dtype == np.float32 and np.allclose(np.linalg.norm(v, axis=1), 1, atol=1e-5)
    assert {d["doc_id"] for d in ov.docs()} == set(changes)
    assert (ov.dir / "bm25").exists() and (ov.dir / "kg").exists()


def test_only_added_documents_supersede_nothing(upd_env, tiny_chunks, tiny_corpus_path, changes):
    added = {k: v for k, v in changes.items() if v["extra"]["update"]["kind"] == "added"}
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, added)
    assert ov.superseded() == set() and ov.manifest["counts"]["superseded_base_documents"] == 0
    assert ov.manifest["live"]["chunks"] == len(tiny_chunks) + ov.manifest["counts"]["chunks"]


def test_only_an_amended_document(upd_env, tiny_chunks, tiny_corpus_path, changes):
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, {OLD_420: changes[OLD_420]})
    assert ov.superseded() == {OLD_420} and ov.manifest["counts"]["amended"] == 1 and ov.manifest["counts"]["added"] == 0


def test_child_generation_reuses_vectors_only_for_unchanged_wording(upd_env, tiny_chunks, tiny_corpus_path, changes):
    g1 = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    more = statute("Warehouse Test Act, 2026", "6", "Inspection", "The inspector may enter any warehouse at a reasonable hour and examine the register. Test wording only.")
    docs2 = {d["doc_id"]: d for d in g1.docs()} | {more.doc_id: _doc(more, "added", "r20261202T000000Z")}
    emb = FakeEmbedder()
    g2 = _build("gen-0002", tiny_chunks, tiny_corpus_path, docs2, parent=g1, emb=emb)
    c = g2.manifest["counts"]
    assert g2.manifest["parent"] == "gen-0001"
    assert c["chunks_reused"] == g1.manifest["counts"]["chunks"] and c["chunks_embedded"] == emb.encoded == 1
    old = {ch.chunk_id: v for ch, v in zip(g1.chunks(), g1.vectors())}
    for ch, v in zip(g2.chunks(), g2.vectors()):
        if ch.chunk_id in old:
            assert np.array_equal(v, old[ch.chunk_id])
    # the parent's wording of 420 changes again: that document alone is embedded afresh
    docs3 = dict(docs2); docs3[OLD_420] = _doc(statute(IPC, "420", "Cheating", NEW_420_TEXT + " Second test change."), "amended", "r20261203T000000Z")
    emb3 = FakeEmbedder()
    g3 = _build("gen-0003", tiny_chunks, tiny_corpus_path, docs3, parent=g2, emb=emb3)
    n420 = sum(ch.doc_id == OLD_420 for ch in g3.chunks())
    assert g3.manifest["counts"]["chunks_embedded"] == emb3.encoded == n420
    assert g3.hashes()[OLD_420] != g2.hashes()[OLD_420]


def test_rebuilding_a_generation_replaces_it_whole(upd_env, tiny_chunks, tiny_corpus_path, changes):
    _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, {OLD_420: changes[OLD_420]})
    assert {d["doc_id"] for d in ov.docs()} == {OLD_420}
    assert [p.name for p in (store.root() / "overlay").iterdir()] == ["gen-0001"]


# ------------------------------------------------------------------------------------------------ merging
def test_merge_edits_faiss_and_the_chunk_list_together(upd_env, tiny_index, tiny_chunks, tiny_corpus_path, changes):
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    fi = FaissIndex.load(tiny_index / f"faiss_{TAG}")
    live = ov.merge(list(tiny_chunks), fi)
    assert fi.index.ntotal == len(fi.ids) == len(live)
    assert fi.ids == [c.chunk_id for c in live]               # the same order, so a FAISS row is the chunk at that position
    texts = {c.chunk_id: c.text for c in live}
    assert not any("seven years" in t for cid, t in texts.items() if cid.startswith(OLD_420))
    assert any("forged electronic token" in t for t in texts.values())
    q = FakeEmbedder().encode_queries([NEW_420_TEXT])
    top = fi.search(q, 1)[0][0][0]
    assert top.startswith(OLD_420) and "forged electronic token" in texts[top]
    q = FakeEmbedder().encode_queries([ADDED_TEXT])
    assert fi.search(q, 1)[0][0][0].startswith("statute::warehouse-test-act-2026::5")


def test_merge_refuses_a_generation_that_would_duplicate_ids(upd_env, tiny_index, tiny_chunks, tiny_corpus_path, changes):
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    store.write_json(ov.dir / "superseded.json", [])        # the amended document no longer hides the base wording
    with pytest.raises(ValueError, match="twice"):
        Overlay(ov.dir).merge(list(tiny_chunks), FaissIndex.load(tiny_index / f"faiss_{TAG}"))


def test_merge_refuses_chunks_and_vectors_of_different_lengths(upd_env, tiny_index, tiny_chunks, tiny_corpus_path, changes):
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    np.save(ov.dir / "vectors.npy", ov.vectors()[:-1])
    with pytest.raises(ValueError, match="vectors"):
        Overlay(ov.dir).merge(list(tiny_chunks), FaissIndex.load(tiny_index / f"faiss_{TAG}"))


def test_mismatch(upd_env, tiny_chunks, tiny_corpus_path, changes):
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    fp = base_fingerprint(tiny_chunks)
    assert ov.mismatch(fp, TAG, MODEL, 32) is None
    assert ov.mismatch(fp, TAG, "/models/elsewhere/" + MODEL, 32) is None      # the same model at another path
    assert "chunks" in ov.mismatch(base_fingerprint(tiny_chunks[:-1]), TAG, MODEL, 32)
    assert ov.mismatch(base_fingerprint([replace(tiny_chunks[0], chunk_id="other#c0")] + tiny_chunks[1:]), TAG, MODEL, 32)
    assert "faiss_t" in ov.mismatch(fp, "ft", MODEL, 32)
    assert ov.mismatch(fp, TAG, "another-model", 32) and ov.mismatch(fp, TAG, MODEL, 768)


def test_resolve(upd_env, tiny_chunks, tiny_corpus_path, changes, monkeypatch):
    assert Overlay.resolve(None) is None and Overlay.resolve("") is None and Overlay.resolve("auto") is None
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    assert Overlay.resolve(ov.dir).name == "gen-0001" and Overlay.resolve("auto") is None    # built, not promoted
    store.set_current("gen-0001")
    assert Overlay.resolve("auto").name == "gen-0001"
    monkeypatch.setenv("LAWLINE_UPDATES", "off")
    assert Overlay.resolve("auto") is None


def test_prune_keeps_the_served_chain_and_anything_newer(upd_env):
    for i in range(1, 7):
        d = store.generation_dir(f"gen-{i:04d}"); d.mkdir(parents=True)
        store.write_json(d / "manifest.json", {"generation": d.name, "parent": f"gen-{i - 1:04d}" if i > 1 else None})
    assert overlay.prune() == []                             # nothing served: nothing removed
    store.set_current("gen-0005")
    assert overlay.prune(keep=3) == ["gen-0001", "gen-0002"]
    assert store.generations() == ["gen-0003", "gen-0004", "gen-0005", "gen-0006"]


# ------------------------------------------------------------------------------------------------ end to end
def _retriever(index_dir, chunks, overlay_arg, **kw):
    from lawline.retrieval.hybrid import HybridRetriever
    return HybridRetriever(index_dir=index_dir, faiss_tag=kw.get("tag", TAG), embed_model=kw.get("model", MODEL), chunks=list(chunks),
                           load_reranker=False, overlay=overlay_arg)


def _docs(rr):
    from lawline.eval.metrics import dedupe_docs
    return dedupe_docs([p.chunk.chunk_id for p in rr.passages])


def test_hybrid_retriever_serves_a_generation(upd_env, fake_embedder, tiny_index, tiny_chunks, tiny_corpus_path, changes):
    from lawline.config import RetrievalConfig
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    r = _retriever(tiny_index, tiny_chunks, ov.dir)
    assert r.overlay["generation"] == "gen-0001"
    assert len(set(r.index_sizes.values())) == 1 and r.index_sizes["chunks"] == ov.manifest["live"]["chunks"]
    cfg = RetrievalConfig(final_k=5, use_reranker=False)
    rr = r.retrieve("cheats by means of a forged electronic token", cfg)
    top = rr.passages[0]
    assert top.chunk.doc_id == OLD_420 and "forged electronic token" in top.chunk.text
    assert top.meta["updated"] == {"kind": "amended", "date": "2026-12-01", "effective_date": None}
    assert top.meta["status"]["state"] == "repealed"          # the Act's own status still travels with the new wording
    for p in r.retrieve("imprisonment up to seven years cheats deceived", cfg).passages:
        assert "seven years" not in p.chunk.text or p.chunk.doc_id != OLD_420
    rr = r.retrieve("register of perishable consignments warehouse keeper", cfg)
    assert _docs(rr)[0] == "statute::warehouse-test-act-2026::5"
    assert "updated" in rr.passages[0].meta and "status" not in rr.passages[0].meta


def test_hybrid_retriever_without_overlay_ignores_a_promoted_generation(upd_env, fake_embedder, tiny_index, tiny_chunks, tiny_corpus_path, changes):
    from lawline.config import RetrievalConfig
    _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    store.set_current("gen-0001")
    r = _retriever(tiny_index, tiny_chunks, None)
    assert r.overlay is None and r.updated == {} and len(r.chunks) == len(tiny_chunks)
    rr = r.retrieve("cheats dishonestly induces deliver property seven years", RetrievalConfig(final_k=5, use_reranker=False))
    p420 = [p for p in rr.passages if p.chunk.doc_id == OLD_420]
    assert p420 and "seven years" in p420[0].chunk.text and "updated" not in p420[0].meta
    assert "statute::warehouse-test-act-2026::5" not in {c.doc_id for c in r.chunks}
    auto = _retriever(tiny_index, tiny_chunks, "auto")       # what the API asks for: the promoted generation
    assert auto.overlay["generation"] == "gen-0001"


def test_hybrid_retriever_serves_the_base_when_the_generation_does_not_fit(upd_env, fake_embedder, tiny_index, tiny_chunks, tiny_corpus_path, changes, caplog):
    ov = _build("gen-0001", tiny_chunks, tiny_corpus_path, changes)
    r = _retriever(tiny_index, tiny_chunks, ov.dir, model="another-model")
    assert r.overlay is None and len(r.chunks) == len(tiny_chunks)
    assert "not applied" in caplog.text
