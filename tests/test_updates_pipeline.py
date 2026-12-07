"""lawline.updates.pipeline end to end on the tiny corpus: fake sources in the registry, the fake embedder, generations
built and promoted in a temporary updates directory. The Acts and wordings are made up for the test."""
import itertools, json, sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures" / "updates"))
from updates_fakes import MODEL, TAG, FakeEmbedder, fake_embedder, judgment, tiny_index, upd_env  # noqa: E402,F401
from lawline.updates import pipeline, sources, status, store  # noqa: E402
from lawline.updates.sources import Fetched, Inbox, Source, SourceError  # noqa: E402

OLD_420 = "statute::indian-penal-code-1860::420"
NEW_420 = {"act": "Indian Penal Code, 1860", "section": "420", "title": "Cheating and dishonestly inducing delivery of property",
           "text": "420. Whoever cheats by means of a forged electronic token and thereby dishonestly induces delivery of property "
                   "shall be punished with imprisonment up to ten years. Test wording only.",
           "effective_date": "2026-10-01", "authority": "Test Act No. 99 of 2026", "authority_url": "https://example.org/t"}
NOTICE = {"status": "repealed", "act": "Old Warehouse Test Act, 1900", "effective_date": "2026-07-01",
          "successor": "Warehouse Test Act, 2026", "authority": "S.O. 1 (test)"}
J1 = judgment("2026_1_1_10", "Asha Test v. State of Test", "The appellant challenged the auction of the warehouse goods. " * 20)
J2 = judgment("2026_1_11_20", "Ravi Test v. Union of Test", "The question was whether the inspector could seal the premises at night. " * 20)


class FakeJudgments(Source):
    name = "fake_sc"; label = "fake judgments"; kind = "judgments"; cadence = "daily"

    def __init__(self):
        self.version, self.docs = 0, []

    def baseline(self):
        return {"v": 0}

    def fingerprint(self):
        return {"v": self.version}

    def fetch(self, ctx):
        return Fetched(documents=[d for d in self.docs if d.doc_id not in ctx.live_hash], state={"seen": len(self.docs)})


class FakeStatutes(Source):
    name = "fake_ic"; label = "fake statutes"; kind = "statutes"; cadence = "weekly"

    def __init__(self):
        self.version, self.records = 0, []

    def baseline(self):
        return {"v": 0}

    def fingerprint(self):
        return {"v": self.version}

    def fetch(self, ctx):
        out = Fetched()
        if self.records:
            out.proposals.append({"name": "fake-warehouse-test-act-2026", "title": "Warehouse Test Act, 2026", "url": "https://example.org/w",
                                  "notes": ["test"], "records": list(self.records)})
        return out


class Broken(Source):
    name = "broken"; label = "broken"; kind = "judgments"; cadence = "daily"

    def fingerprint(self):
        return {"v": 1}

    def fetch(self, ctx):
        raise SourceError("upstream returned nonsense")


WAREHOUSE = [{"act": "Warehouse Test Act, 2026", "section": str(i), "title": f"Duty {i}", "authority": "Act No. 99 of 2026 (test)",
              "text": f"{i}. Every warehouse keeper shall keep record number {i} of perishable consignments for inspection. Test wording only."}
             for i in (1, 2)]


@pytest.fixture
def env(upd_env, monkeypatch, tiny_chunks, tiny_corpus_path):
    fj, fs, br = FakeJudgments(), FakeStatutes(), Broken()
    monkeypatch.setattr(sources, "REGISTRY", [fj, fs, br, Inbox()])
    ids = (f"r20261206T{h:02d}{m:02d}00Z" for h, m in itertools.product(range(24), range(60)))
    monkeypatch.setattr(store, "new_run_id", lambda suffix="": next(ids) + (f"-{suffix}" if suffix else ""))   # predictable ids for the assertions
    emb = FakeEmbedder()

    def run(**kw):
        args = dict(names=kw.pop("names", ["fake_sc", "fake_ic", "inbox"]), gate=False, corpus_path=tiny_corpus_path, chunks=list(tiny_chunks),
                    embedder=emb, log=lambda *_: None)
        return pipeline.run(**(args | kw))
    return type("Env", (), {"fj": fj, "fs": fs, "broken": br, "run": staticmethod(run), "emb": emb, "dir": upd_env})


def _inbox(name, rows):
    store.inbox().mkdir(parents=True, exist_ok=True)
    (store.inbox() / name).write_text(json.dumps(rows))


def _snapshot(*dirs):
    return {str(p): p.read_bytes() for d in dirs if d.exists() for p in sorted(d.rglob("*")) if p.is_file()}


# ------------------------------------------------------------------------------------------------ runs
def test_no_change(env):
    r = env.run()
    assert r["status"] == "no_change" and r["counts"] == {"added": 0, "amended": 0, "notices": 0}
    assert store.current() is None and [h["run_id"] for h in store.runs()] == [r["run_id"]]
    st = store.load_state()["sources"]
    assert st["fake_sc"]["last_checked"] and st["fake_sc"]["pending"] is False and "upstream" in st["fake_sc"]


def test_added_judgment_is_promoted(env):
    env.fj.version, env.fj.docs = 1, [J1]
    r = env.run()
    assert r["status"] == "promoted" and r["generation"] == "gen-0001" and r["counts"]["added"] == 1
    assert store.current() == "gen-0001"
    rows = store.run_changes(r["run_id"])
    assert [(c["doc_id"], c["kind"], c["source"]) for c in rows] == [(J1.doc_id, "added", "fake_sc")]
    assert rows[0]["citation"] == "Asha Test v. State of Test, Supreme Court of India, 2026"
    st = store.load_state()["sources"]["fake_sc"]
    assert st["fingerprint"] == {"v": 1} and st["seen"] == 1 and st["last_changed"] and st["pending"] is False
    assert (store.generation_dir("gen-0001") / "state_before.json").exists()
    assert env.run()["status"] == "no_change"               # taken in: the next check finds nothing new


def test_amended_provision_archives_the_previous_wording(env, tiny_docs):
    _inbox("amend.json", [NEW_420])
    r = env.run()
    assert r["status"] == "promoted" and r["counts"] == {"added": 0, "amended": 1, "notices": 0}
    ch = store.run_changes(r["run_id"])[0]
    assert ch["kind"] == "amended" and ch["citation"] == "Section 420, Indian Penal Code, 1860" and ch["effective_date"] == "2026-10-01"
    assert ch["authority"] == "Test Act No. 99 of 2026" and ch["url"] == "https://example.org/t"
    old = next(d for d in tiny_docs if d.doc_id == OLD_420)
    v = store.versions_of(OLD_420)
    assert len(v) == 1 and v[0]["text"] == old.text and v[0]["valid_to"] == "2026-10-01" and v[0]["valid_from"] is None
    assert v[0]["superseded_by"] == r["run_id"]
    assert not list(store.inbox().glob("*.json"))
    assert (store.inbox() / "processed" / r["run_id"] / "amend.json").exists()
    assert store.load_state()["sources"]["inbox"]["fingerprint"] == {}


def test_the_same_wording_twice_is_not_a_change(env):
    _inbox("amend.json", [NEW_420])
    env.run()
    _inbox("again.json", [dict(NEW_420, text=NEW_420["text"].replace(" ", "  "))])    # only white space differs
    r = env.run()
    assert r["status"] == "no_change" and store.current() == "gen-0001"


def test_statute_proposal_waits_for_approval_then_the_next_run_takes_it_in(env):
    env.fs.version, env.fs.records = 1, WAREHOUSE
    r = env.run()
    assert r["status"] == "awaiting_approval" and store.current() is None
    assert r["proposals"] == [{"name": "fake-warehouse-test-act-2026", "title": "Warehouse Test Act, 2026", "source": "fake_ic",
                               "url": "https://example.org/w", "provisions": 2, "notices": 0}]
    p = pipeline.pending()
    assert [x["name"] for x in p] == ["fake-warehouse-test-act-2026"] and p[0]["provisions"] == 2 and p[0]["run_id"] == r["run_id"]
    assert store.load_state()["sources"]["fake_ic"]["fingerprint"] == {"v": 1}      # the proposal is the outcome; not offered again
    assert env.run()["status"] == "no_change"

    got = pipeline.approve("fake-warehouse-test-act-2026", "A. Reader")
    assert got["records"] == 2 and got["approved_by"] == "A. Reader"
    moved = json.loads((store.inbox() / "fake-warehouse-test-act-2026.json").read_text())
    assert all(m["approved_by"] == "A. Reader" and m["approved_at"] for m in moved)
    assert pipeline.pending() == [] and (pipeline.pending_dir() / "approved" / "fake-warehouse-test-act-2026.json").exists()

    r = env.run()
    assert r["status"] == "promoted" and r["counts"]["added"] == 2 and store.current() == "gen-0001"


def test_approve_validates_every_record_first(env):
    env.fs.version, env.fs.records = 1, [WAREHOUSE[0], dict(WAREHOUSE[1], authority="")]
    env.run()
    with pytest.raises(SourceError, match="missing authority"):
        pipeline.approve("fake-warehouse-test-act-2026", "A. Reader")
    assert [x["name"] for x in pipeline.pending()] == ["fake-warehouse-test-act-2026"] and not store.inbox().exists()


@pytest.mark.parametrize("name,by", [("fake-warehouse-test-act-2026", ""), ("fake-warehouse-test-act-2026", "  "), ("nope", "A"),
                                     ("../state", "A"), ("approved/x", "A"), (".hidden", "A")])
def test_approve_refuses_without_an_approver_or_a_real_proposal(env, name, by):
    env.fs.version, env.fs.records = 1, WAREHOUSE
    env.run()
    with pytest.raises(ValueError):
        pipeline.approve(name, by)


def test_reject(env):
    env.fs.version, env.fs.records = 1, WAREHOUSE
    env.run()
    got = pipeline.reject("fake-warehouse-test-act-2026", "A. Reader", "not yet notified")
    assert got["by"] == "A. Reader" and got["reason"] == "not yet notified"
    assert pipeline.pending() == []
    kept = store.read_json(pipeline.pending_dir() / "rejected" / "fake-warehouse-test-act-2026.json")
    assert kept["rejected"]["reason"] == "not yet notified" and len(kept["records"]) == 2
    with pytest.raises(ValueError):
        pipeline.reject("fake-warehouse-test-act-2026")


def test_notices_only_run_writes_status_json(env):
    _inbox("notice.json", [NOTICE])
    r = env.run()
    assert r["status"] == "promoted" and r["counts"] == {"added": 0, "amended": 0, "notices": 1} and r.get("generation") is None
    assert store.current() is None and store.generations() == []
    assert store.read_json(env.dir / "status.json")["entries"][0]["act"] == "Old Warehouse Test Act, 1900"
    assert status.status_of("Old Warehouse Test Act, 1900")["successor"] == "Warehouse Test Act, 2026"
    ch = store.run_changes(r["run_id"])[0]
    assert ch["kind"] == "notice" and ch["title"] == "Repealed with effect from 1 July 2026; replaced by the Warehouse Test Act, 2026."
    assert pipeline.overview()["notices"] == 1


def test_dry_run_changes_nothing_on_disk(env, tmp_path):
    env.run()                                                # a first run leaves some state to compare against
    env.fj.version, env.fj.docs = 1, [J1]
    env.fs.version, env.fs.records = 1, WAREHOUSE
    _inbox("amend.json", [NEW_420])
    before = _snapshot(env.dir, store.inbox())
    r = env.run(dry_run=True)
    assert r["status"] == "dry_run" and {c["kind"] for c in r["plan"]} == {"added", "amended"}
    assert _snapshot(env.dir, store.inbox()) == before
    assert store.current() is None and len(store.runs()) == 1 and pipeline.pending() == []


def test_gate_failure_leaves_current_untouched_and_marks_the_generation_rejected(env, monkeypatch):
    env.fj.version, env.fj.docs = 1, [J1]
    env.run()
    assert store.current() == "gen-0001"
    env.fj.version, env.fj.docs = 2, [J1, J2]
    real_gate = pipeline._gate.run
    monkeypatch.setattr(pipeline._gate, "run", lambda *a, **k: {"passed": False, "reason": "forced for the test"})
    r = env.run(gate=True, retriever_factory=lambda ov: None)
    assert r["status"] == "rejected" and r["gate"]["reason"] == "forced for the test"
    assert store.current() == "gen-0001"
    rejected = store.root() / "overlay" / "gen-0002.rejected"
    assert rejected.is_dir() and store.read_json(rejected / "gate.json")["passed"] is False
    assert store.generations() == ["gen-0001"]
    assert store.load_state()["sources"]["fake_sc"]["fingerprint"] == {"v": 1}      # not taken in: offered again
    monkeypatch.setattr(pipeline._gate, "run", real_gate)
    r = env.run()
    assert r["status"] == "promoted" and r["generation"] == "gen-0003"             # a rejected name is not reused


def test_gate_runs_for_real_on_the_tiny_corpus(env, monkeypatch, fake_embedder, tiny_index, tiny_chunks):
    from lawline.eval import gold as gold_mod
    from lawline.retrieval.hybrid import HybridRetriever
    gold = [{"qid": "q1", "task": "statute", "query": "punishment for murder", "relevant": ["statute::indian-penal-code-1860::302"], "meta": {}},
            {"qid": "q2", "task": "case", "query": "passport impounded procedure fair just reasonable", "relevant": ["case::test::maneka"], "meta": {}}]
    monkeypatch.setattr(gold_mod, "load_gold", lambda task=None: gold)
    def factory(ov):
        return HybridRetriever(index_dir=tiny_index, faiss_tag=TAG, embed_model=MODEL, chunks=list(tiny_chunks), load_reranker=False, overlay=ov)
    env.fj.version, env.fj.docs = 1, [J1]
    r = env.run(gate=True, retriever_factory=factory, gate_n=None)
    g = r["gate"]
    assert r["status"] == "promoted", g
    assert g["passed"] and g["problems"] == [] and g["base"]["queries"] == 2 and g["change"] == 0.0
    assert g["reachability"] == {"checked": 1, "found": 1, "share": 1.0, "missed": []}
    assert store.read_json(store.generation_dir("gen-0001") / "gate.json")["passed"] is True


def test_rollback_restores_the_pointer_and_the_source_state(env):
    env.fj.version, env.fj.docs = 1, [J1]
    env.run()
    env.fj.version, env.fj.docs = 2, [J1, J2]
    r2 = env.run()
    assert store.current() == "gen-0002" and r2["parent"] == "gen-0001"
    assert r2["build"]["chunks_reused"] > 0 and r2["build"]["chunks_embedded"] > 0    # J1's vectors come from gen-0001
    rb = pipeline.rollback()
    assert rb["status"] == "rolled_back" and rb["generation"] == "gen-0001" and rb["undone"] == "gen-0002"
    assert store.current() == "gen-0001" and store.load_state()["sources"]["fake_sc"]["fingerprint"] == {"v": 1}
    assert store.runs(1)[0]["run_id"].endswith("-rb")
    r = env.run()                                            # the undone judgment is offered again
    assert r["status"] == "promoted" and r["counts"]["added"] == 1 and store.current() == "gen-0003"
    assert pipeline.rollback(to="base")["generation"] is None and store.current() is None
    with pytest.raises(ValueError, match="nothing to roll back"):
        pipeline.rollback()


def test_rollback_to_an_unknown_generation_is_refused(env):
    env.fj.version, env.fj.docs = 1, [J1]
    env.run()
    with pytest.raises(ValueError, match="no such generation"):
        pipeline.rollback(to="gen-0009")
    assert store.current() == "gen-0001"


def test_rollback_of_an_inbox_run_offers_the_provision_again(env):
    _inbox("amend.json", [NEW_420])
    env.run()
    pipeline.rollback()
    r = env.run()
    assert r["status"] == "promoted" and r["counts"]["amended"] == 1


def test_a_source_that_raises_does_not_stop_the_others(env):
    env.fj.version, env.fj.docs = 1, [J1]
    r = env.run(names=["fake_sc", "broken"])
    assert r["status"] == "promoted" and r["counts"]["added"] == 1
    assert "upstream returned nonsense" in r["sources"]["broken"]["error"]
    st = store.load_state()["sources"]
    assert "fingerprint" not in st["broken"] and st["fake_sc"]["fingerprint"] == {"v": 1}


def test_a_fingerprint_that_raises_is_reported_by_check(env, monkeypatch):
    def down():
        raise OSError("network unreachable")
    monkeypatch.setattr(env.fj, "fingerprint", down)
    got = pipeline.check(["fake_sc", "fake_ic"])
    assert got["fake_sc"]["changed"] is False and "network unreachable" in got["fake_sc"]["error"]
    assert got["fake_ic"]["changed"] is False
    assert "network unreachable" in store.load_state()["sources"]["fake_sc"]["last_error"]


def test_second_run_reuses_the_parents_vectors(env):
    env.fj.version, env.fj.docs = 1, [J1]
    r1 = env.run()
    n1 = r1["build"]["chunks"]
    env.emb.encoded = 0
    env.fj.version, env.fj.docs = 2, [J1, J2]
    r2 = env.run()
    assert r2["build"]["chunks_reused"] == n1 and env.emb.encoded == r2["build"]["chunks_embedded"] == r2["build"]["chunks"] - n1


def test_run_is_refused_while_another_holds_the_lock(env):
    with store.lock("run"):
        with pytest.raises(store.Busy):
            env.run()


# ------------------------------------------------------------------------------------------------ schedule
def test_cadence_and_due(env, monkeypatch):
    with pytest.raises(ValueError, match="unknown cadence"):
        pipeline.set_cadence("hourly")
    assert set(pipeline.due()) == {"fake_sc", "fake_ic", "broken", "inbox"}           # never checked: all due
    env.run(names=None)
    assert pipeline.due() == ["broken"]                # its fetch failed, so the next scheduled run tries it again
    got = pipeline.set_cadence("manual", ["fake_sc"])
    assert got["fake_sc"] == "manual" and got["fake_ic"] == "weekly"
    later = store.now() + __import__("datetime").timedelta(days=8)
    assert set(pipeline.due(at=later)) == {"fake_ic", "broken", "inbox"}
    monkeypatch.setenv("LAWLINE_UPDATE_CADENCE_FAKE_IC", "quarterly")
    assert pipeline.cadence_of(env.fs, store.load_state()) == "quarterly"
    assert pipeline.check(due_only=True)["fake_ic"] == {"changed": False, "skipped": "not due"}


def test_overview(env):
    env.fj.version, env.fj.docs = 1, [J1]
    env.run()
    o = pipeline.overview()
    assert o["generation"] == "gen-0001" and o["counts"]["added"] == 1 and o["live"]["documents"] > 0
    assert o["last_run"]["status"] == "promoted" and o["job"] is None and o["pending"] == 0
    by = {s["name"]: s for s in o["sources"]}
    assert by["fake_ic"]["approval"] is True and by["fake_sc"]["approval"] is False
    assert by["fake_sc"]["next_due"] and by["fake_sc"]["last_changed"]
    assert o["not_in_force"] == len(status.entries()) > 0


# ================================================================================================ gate
# lawline.updates.gate with stub retrievers: the benchmark sample, the integrity checks, reachability, probes, the verdict.
from types import SimpleNamespace  # noqa: E402
import numpy as np  # noqa: E402
from lawline.data.schema import Chunk  # noqa: E402
from lawline.retrieval.hybrid import RetrievalResult, RetrievedPassage  # noqa: E402
from lawline.updates import gate  # noqa: E402

GATE_GOLD = [{"qid": f"{t}_{i}", "task": t, "query": f"{t} question {i}", "relevant": [f"doc::{t}::{i}"], "meta": {}}
        for t, n in (("bns", 30), ("ipc", 12), ("sc_case", 50), ("fact", 8)) for i in range(n)]


def _gchunk(doc_id, n=0, text="x"):
    return Chunk(chunk_id=f"{doc_id}#c{n}", doc_id=doc_id, doc_type="statute", title=doc_id, text=text, position=n)


class GateRetriever:
    """Answers each query with the documents `answers` maps it to (or nothing)."""
    def __init__(self, chunks, answers=None, sizes=None):
        self.chunks = chunks
        self.index_sizes = sizes or {"chunks": len(chunks), "faiss": len(chunks), "bm25": len(chunks)}
        self.faiss = SimpleNamespace(ids=[c.chunk_id for c in chunks]); self.bm25 = SimpleNamespace(ids=[c.chunk_id for c in chunks])
        self.answers = answers or {}

    def retrieve(self, query, cfg=None):
        ps = [RetrievedPassage(_gchunk(d), 1.0, ["bm25"], i + 1) for i, d in enumerate(self.answers.get(query, []))]
        return RetrievalResult(ps)


class GateOverlay:
    def __init__(self, chunks=(), vectors=None, gone=(), tag="t"):
        self._chunks, self._gone = list(chunks), set(gone)
        self._v = vectors if vectors is not None else np.eye(max(1, len(self._chunks)), 4, dtype="float32")[:len(self._chunks)]
        self.manifest = {"base": {"ids_sha1": "0123456789abcdef"}, "faiss_tag": tag}

    def vectors(self):
        return self._v

    def superseded(self):
        return self._gone

    def chunks(self):
        return self._chunks


@pytest.fixture
def gate_gold(monkeypatch):
    from lawline.eval import gold as gold_mod
    monkeypatch.setattr(gold_mod, "load_gold", lambda task=None: list(GATE_GOLD))
    return GATE_GOLD


# ------------------------------------------------------------------------------------------------ sample
def test_sample_gold_is_deterministic_and_balanced(gate_gold):
    a = gate.sample_gold(20)
    assert [g["qid"] for g in a] == [g["qid"] for g in gate.sample_gold(20)]
    per = {}
    for g in a:
        per[g["task"]] = per.get(g["task"], 0) + 1
    assert per == {"bns": 5, "fact": 5, "ipc": 5, "sc_case": 5}
    assert [g["qid"] for g in gate.sample_gold(20, seed=99)] != [g["qid"] for g in a]
    assert len(gate.sample_gold(48)) == 12 + 12 + 12 + 8          # a task smaller than its share gives what it has


def test_sample_gold_whole_benchmark(gate_gold):
    assert gate.sample_gold(None) == GATE_GOLD and gate.sample_gold(0) == GATE_GOLD and gate.sample_gold(10_000) == GATE_GOLD


def test_sample_gold_does_not_depend_on_file_order(gate_gold, monkeypatch):
    from lawline.eval import gold as gold_mod
    first = [g["qid"] for g in gate.sample_gold(20)]
    monkeypatch.setattr(gold_mod, "load_gold", lambda task=None: list(reversed(GATE_GOLD)))
    assert sorted(g["qid"] for g in gate.sample_gold(20)) == sorted(first)


# ------------------------------------------------------------------------------------------------ integrity
def test_integrity_passes_a_consistent_retriever():
    cs = [_gchunk("a"), _gchunk("b")]
    assert gate.integrity(GateRetriever(cs), GateOverlay([cs[1]])) == []


def test_integrity_catches_a_size_mismatch():
    cs = [_gchunk("a"), _gchunk("b")]
    got = gate.integrity(GateRetriever(cs, sizes={"chunks": 2, "faiss": 3, "bm25": 2}), GateOverlay())
    assert any("differ in size" in p for p in got)


def test_integrity_catches_duplicate_and_unknown_ids():
    cs = [_gchunk("a"), _gchunk("a")]
    r = GateRetriever(cs); r.faiss.ids.append("ghost#c0")
    got = gate.integrity(r, GateOverlay())
    assert "a chunk id occurs twice" in got and any("ids in the faiss index are not in the chunk list" in p for p in got)


def test_integrity_catches_unusable_vectors():
    cs = [_gchunk("a")]
    assert any("not finite" in p for p in gate.integrity(GateRetriever(cs), GateOverlay(cs, np.array([[np.nan, 0, 0, 0]], "float32"))))
    assert any("unit length" in p for p in gate.integrity(GateRetriever(cs), GateOverlay(cs, np.array([[2, 0, 0, 0]], "float32"))))


def test_integrity_catches_a_superseded_wording_still_served():
    new = _gchunk("a", 0, "new"); old_extra = _gchunk("a", 1, "old second chunk")
    ok = gate.integrity(GateRetriever([new, _gchunk("b")]), GateOverlay([new], gone={"a"}))
    assert ok == []
    bad = gate.integrity(GateRetriever([new, old_extra, _gchunk("b")]), GateOverlay([new], gone={"a"}))
    assert "chunks of a superseded wording are still being served" in bad


# ------------------------------------------------------------------------------------------------ reachability and probes
def _gdoc(doc_id, **extra):
    return {"doc_id": doc_id, "doc_type": "statute", "act": "Test Act, 2026", "section": doc_id[-1], "title": f"{doc_id[-1]}. Heading — Test Act, 2026", "extra": extra}


def test_reachable():
    docs = [_gdoc("s::1"), _gdoc("s::2")]
    q1 = "Test Act, 2026 section 1 1. Heading"
    got = gate.reachable(GateRetriever([], {q1: ["s::1"]}), docs)
    assert got["checked"] == 2 and got["found"] == 1 and got["share"] == 0.5 and got["missed"] == ["s::2"]
    assert gate.reachable(GateRetriever([]), [])["share"] == 1.0


def test_probes_pass_and_fail():
    docs = [_gdoc("s::1", probes=["who keeps the register?", "what is kept?"]), _gdoc("s::2")]
    r = GateRetriever([], {"who keeps the register?": ["s::1"], "what is kept?": ["other"]})
    got = gate.probes(r, docs)
    assert got == {"asked": 2, "failed": [{"question": "what is kept?", "expected": "s::1"}]}
    r.answers["what is kept?"] = ["other", "s::1"]
    assert gate.probes(r, docs) == {"asked": 2, "failed": []}


def test_measure_macro_recall(gate_gold):
    small = [g for g in GATE_GOLD if g["qid"] in ("bns_0", "bns_1", "ipc_0")]
    r = GateRetriever([], {"bns question 0": ["doc::bns::0"], "ipc question 0": ["x", "x2", "x3", "x4", "doc::ipc::0"]})
    m = gate.measure(r, small)
    assert m["tasks"] == {"bns": 0.5, "ipc": 1.0} and m["macro_R@5"] == 0.75 and m["hits"] == {"bns_0": 1, "bns_1": 0, "ipc_0": 1}


# ------------------------------------------------------------------------------------------------ verdict
def _ganswers(found):
    return {g["query"]: [g["relevant"][0]] for g in GATE_GOLD if g["qid"] in found}


def test_run_passes_and_records_flips(upd_env, gate_gold):
    new_doc = _gdoc("s::1")
    base = GateRetriever([_gchunk("a")], _ganswers({"bns_0", "ipc_0"}))
    live_answers = _ganswers({"bns_0", "sc_case_0"}) | {"Test Act, 2026 section 1 1. Heading": ["s::1"]}
    live = GateRetriever([_gchunk("a")], live_answers)
    v = gate.run(lambda: live, lambda: base, GateOverlay(), [new_doc], n=None, tolerance=0.5, amended={"doc::ipc::0"}, log=lambda *_: None)
    assert v["passed"] is True and "reason" not in v
    assert v["flipped"]["lost_queries"] == ["ipc_0"] and v["flipped"]["gained_queries"] == ["sc_case_0"]
    assert v["benchmark_targets_amended"] == ["ipc_0"]
    assert v["reachability"]["share"] == 1.0 and v["probes"] == {"asked": 0, "failed": []}


def test_run_fails_on_a_drop_beyond_the_tolerance(upd_env, gate_gold):
    everything = _ganswers({g["qid"] for g in GATE_GOLD})
    v = gate.run(lambda: GateRetriever([_gchunk("a")], {}), lambda: GateRetriever([_gchunk("a")], everything), GateOverlay(), [], n=None, log=lambda *_: None)
    assert v["passed"] is False and "fell by 1.000" in v["reason"] and v["change"] == -1.0


def test_run_fails_when_new_documents_cannot_be_reached(upd_env, gate_gold):
    v = gate.run(lambda: GateRetriever([_gchunk("a")]), lambda: GateRetriever([_gchunk("a")]), GateOverlay(), [_gdoc("s::1")], n=None, log=lambda *_: None)
    assert v["passed"] is False and "could be retrieved by their own heading" in v["reason"]


def test_run_fails_on_a_failed_probe(upd_env, gate_gold):
    d = _gdoc("s::1", probes=["unanswered question"])
    live = GateRetriever([_gchunk("a")], {"Test Act, 2026 section 1 1. Heading": ["s::1"]})
    v = gate.run(lambda: live, lambda: GateRetriever([_gchunk("a")]), GateOverlay(), [d], n=None, log=lambda *_: None)
    assert v["passed"] is False and "probe questions" in v["reason"]


def test_run_stops_at_integrity_without_running_the_benchmark(upd_env, gate_gold):
    calls = []
    def base():
        calls.append(1); return GateRetriever([])
    bad = GateRetriever([_gchunk("a")], sizes={"chunks": 1, "faiss": 2, "bm25": 1})
    v = gate.run(lambda: bad, base, GateOverlay(), [], log=lambda *_: None)
    assert v["passed"] is False and v["reason"].startswith("integrity:") and calls == []


def test_base_figure_is_cached_per_key(upd_env, gate_gold):
    calls = []
    def base():
        calls.append(1); return GateRetriever([])
    g = GATE_GOLD[:4]
    a = gate.base_figure(base, g, "k1"); b = gate.base_figure(base, g, "k1")
    assert a == b and len(calls) == 1
    gate.base_figure(base, GATE_GOLD[:5], "k1")                      # a different sample size is measured again
    assert len(calls) == 2


# ------------------------------------------------------------------------------------------------ rollback over several steps
def test_rollback_to_base_brings_back_every_undone_inbox_file_and_document(env):
    _inbox("amend.json", [NEW_420]); env.run()                       # gen-0001: an approved amendment
    env.fj.version, env.fj.docs = 1, [J1]; env.run()                 # gen-0002: a judgment
    assert store.current() == "gen-0002"
    rb = pipeline.rollback(to="base")
    assert store.current() is None and rb["undone_generations"] == ["gen-0002", "gen-0001"]
    assert (store.inbox() / "amend.json").exists()                   # the amendment waits in the inbox again
    again = env.run()
    assert again["status"] == "promoted" and again["counts"] == {"added": 1, "amended": 1, "notices": 0}


def test_rollback_keeps_cadences_and_the_progress_of_sources_it_did_not_touch(env):
    env.fj.version, env.fj.docs = 1, [J1]; env.run()                 # gen-0001 from the judgments source
    env.fs.version, env.fs.records = 1, WAREHOUSE; env.run()         # a statute proposal: commits fake_ic, builds nothing
    pipeline.reject("fake-warehouse-test-act-2026")
    pipeline.set_cadence("manual", ["fake_sc"])
    pipeline.rollback()
    st = store.load_state()["sources"]
    assert st["fake_ic"]["fingerprint"] == {"v": 1}                  # untouched: its rejected proposal is not prepared again
    assert st["fake_sc"]["cadence"] == "manual" and "fingerprint" not in st["fake_sc"]
    assert env.run(names=["fake_ic"])["status"] == "no_change"


def test_rollback_withdraws_the_notices_of_the_run_it_undoes(env):
    _inbox("a.json", [NEW_420, NOTICE]); env.run()
    assert status.status_of(NOTICE["act"])["status"] == "repealed"
    pipeline.rollback()
    assert status.status_of(NOTICE["act"]) is None


def test_rollback_refuses_a_generation_that_is_not_an_ancestor(env):
    env.fj.version, env.fj.docs = 1, [J1]; env.run()
    with pytest.raises(ValueError):
        pipeline.rollback(to="gen-0007")
