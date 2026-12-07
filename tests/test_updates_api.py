"""The /updates routes and the engine swap, through FastAPI's TestClient. The registry holds only the inbox, the engine
is a stub or a HybridRetriever over the tiny corpus with the fake embedder, and no update job is ever started."""
import json, sys
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent / "fixtures" / "updates"))
from updates_fakes import MODEL, TAG, FakeEmbedder, fake_embedder, tiny_index, upd_env  # noqa: E402,F401
from lawline import api, api_ext, api_features, api_updates, ratelimit  # noqa: E402
from lawline.engine import QueryEngine  # noqa: E402
from lawline.updates import pipeline, sources, store  # noqa: E402
from lawline.updates.sources import Inbox  # noqa: E402

OLD_420 = "statute::indian-penal-code-1860::420"
NEW_420 = {"act": "Indian Penal Code, 1860", "section": "420", "title": "Cheating",
           "text": "420. Whoever cheats by means of a forged electronic token and thereby dishonestly induces delivery of property "
                   "shall be punished with imprisonment up to ten years. Test wording only.",
           "effective_date": "2026-10-01", "authority": "Test Act No. 99 of 2026", "authority_url": "https://example.org/t"}


class StubLLM:
    available = ["stub"]


class StubRetriever:
    def __init__(self, chunks, overlay=None):
        self.chunks, self.by_id, self.overlay = chunks, {c.chunk_id: c for c in chunks}, overlay


def _clear():
    ratelimit.reset(); api_updates._generation_docs.cache_clear(); api_ext._statutes.cache_clear()
    api_features._full_text.cache_clear(); api_features._CLS.clear()


@pytest.fixture
def client(upd_env, monkeypatch, tiny_chunks):
    monkeypatch.setattr(sources, "REGISTRY", [Inbox()])           # nothing here may reach the network
    monkeypatch.setattr(api, "_engine", QueryEngine(retriever=StubRetriever(list(tiny_chunks)), llm=StubLLM()))
    monkeypatch.setattr(api, "_served", (None, 0.0))
    started = []
    monkeypatch.setattr(api, "start_update_job", lambda args: started.append(args) or 4242)
    monkeypatch.delenv("LAWLINE_ADMIN_TOKEN", raising=False)
    _clear()
    c = TestClient(api.app)
    c.started = started
    yield c
    _clear()


@pytest.fixture
def admin(client, monkeypatch):
    monkeypatch.setenv("LAWLINE_ADMIN_TOKEN", "s3cret-test-token")
    client.headers["X-Admin-Token"] = "s3cret-test-token"
    return client


def _promote_amendment(tiny_chunks, tiny_corpus_path):
    store.inbox().mkdir(parents=True, exist_ok=True)
    (store.inbox() / "amend.json").write_text(json.dumps([NEW_420]))
    r = pipeline.run(["inbox"], gate=False, corpus_path=tiny_corpus_path, chunks=list(tiny_chunks), embedder=FakeEmbedder(), log=lambda *_: None)
    assert r["status"] == "promoted"
    return r


# ------------------------------------------------------------------------------------------------ reading
def test_status_on_a_fresh_installation(client):
    r = client.get("/updates/status")
    assert r.status_code == 200
    o = r.json()
    assert o["generation"] is None and o["enabled"] is True and o["admin"] is False and o["auto"] is False
    assert o["serving"] == {"generation": None, "chunks": len(api._engine.retriever.chunks)}
    assert [s["name"] for s in o["sources"]] == ["inbox"] and o["sources"][0]["last_checked"] is None
    assert o["not_in_force"] >= 85 and o["notices"] == 0 and o["pending"] == 0 and o["last_run"] is None
    assert o["cadences"] == list(store.CADENCES)


def test_status_before_the_engine_is_loaded(client, monkeypatch):
    monkeypatch.setattr(api, "_engine", None)
    assert client.get("/updates/status").json()["serving"] is None


def test_history_changes_and_diff_after_an_amendment(client, tiny_chunks, tiny_corpus_path):
    run = _promote_amendment(tiny_chunks, tiny_corpus_path)
    h = client.get("/updates/history").json()
    assert [x["run_id"] for x in h] == [run["run_id"]] and h[0]["generation"] == "gen-0001"
    ch = client.get("/updates/changes", params={"run_id": run["run_id"]}).json()
    assert ch["total"] == 1 and ch["rows"][0]["doc_id"] == OLD_420 and ch["rows"][0]["kind"] == "amended"
    assert client.get("/updates/changes", params={"run_id": run["run_id"], "kind": "added"}).json() == {"total": 0, "rows": []}
    assert client.get("/updates/changes", params={"run_id": "../state"}).json() == {"total": 0, "rows": []}
    d = client.get("/updates/diff", params={"doc_id": OLD_420}).json()
    assert d["current"]["text"] == NEW_420["text"] and d["current"]["since"] == "2026-10-01" and d["current"]["kind"] == "amended"
    assert d["current"]["authority"] == "Test Act No. 99 of 2026" and d["current"]["url"] == "https://example.org/t"
    assert len(d["previous"]) == 1 and "seven years" in d["previous"][0]["text"] and d["previous"][0]["valid_to"] == "2026-10-01"


def test_diff_is_404_for_a_document_no_update_touched(client, tiny_chunks, tiny_corpus_path):
    assert client.get("/updates/diff", params={"doc_id": "statute::indian-penal-code-1860::302"}).status_code == 404
    _promote_amendment(tiny_chunks, tiny_corpus_path)
    assert client.get("/updates/diff", params={"doc_id": "statute::indian-penal-code-1860::302"}).status_code == 404


def test_diff_still_shows_history_after_a_rollback(client, tiny_chunks, tiny_corpus_path):
    _promote_amendment(tiny_chunks, tiny_corpus_path)
    pipeline.rollback()
    d = client.get("/updates/diff", params={"doc_id": OLD_420})
    assert d.status_code == 200 and d.json()["current"] is None and len(d.json()["previous"]) == 1


@pytest.mark.parametrize("path,params", [("/updates/history", {"limit": 0}), ("/updates/history", {"limit": 201}),
                                         ("/updates/changes", {}), ("/updates/changes", {"run_id": "r1", "kind": "deleted"}),
                                         ("/updates/changes", {"run_id": "x" * 41}), ("/updates/diff", {})])
def test_reading_routes_validate_their_input(client, path, params):
    assert client.get(path, params=params).status_code == 422


def test_register(client):
    rows = client.get("/updates/register").json()
    assert len(rows) >= 85
    assert all(r["act"] and r["status"] and r["note"] and r["sources"] for r in rows)
    dates = [r["effective_date"] or "" for r in rows]
    assert dates == sorted(dates, reverse=True)
    ipc = next(r for r in rows if r["act"] == "Indian Penal Code, 1860" and r["section"] is None)
    assert ipc["successor"] == "Bharatiya Nyaya Sanhita, 2023" and ipc["effective_date"] == "2024-07-01"


def test_pending_lists_proposals(client):
    pipeline.pending_dir().mkdir(parents=True)
    store.write_json(pipeline.pending_dir() / "test-proposal.json", {"proposal": {"name": "test-proposal", "title": "T", "source": "india_code"},
                                                                     "records": [{"act": "A Test Act, 2026", "section": "1", "title": "Short title", "text": "1. x y z w v"}]})
    got = client.get("/updates/pending").json()
    assert [p["name"] for p in got] == ["test-proposal"] and got[0]["provisions"] == 1


# ------------------------------------------------------------------------------------------------ admin
ADMIN_CALLS = [("post", "/updates/check", None), ("post", "/updates/run", {}), ("post", "/updates/rollback", {}),
               ("post", "/updates/cadence", {"cadence": "weekly"}), ("post", "/updates/reload", None),
               ("post", "/updates/approve", {"name": "x", "by": "A. Reader"}), ("post", "/updates/reject", {"name": "x"})]


@pytest.mark.parametrize("method,path,body", ADMIN_CALLS)
def test_admin_routes_are_closed_without_a_configured_token(client, method, path, body):
    r = getattr(client, method)(path, json=body, headers={"X-Admin-Token": "anything"})
    assert r.status_code == 403 and "command line" in r.json()["detail"]
    assert client.started == []


@pytest.mark.parametrize("method,path,body", ADMIN_CALLS)
@pytest.mark.parametrize("token", [None, "", "wrong", "s3cret-test-token "])
def test_admin_routes_refuse_a_wrong_token(client, monkeypatch, method, path, body, token):
    monkeypatch.setenv("LAWLINE_ADMIN_TOKEN", "s3cret-test-token")
    headers = {} if token is None else {"X-Admin-Token": token}
    r = getattr(client, method)(path, json=body, headers=headers)
    assert r.status_code == 401, r.text
    assert client.started == [] and store.load_state()["sources"] == {}


def test_admin_cadence_and_check(admin):
    assert admin.post("/updates/cadence", json={"cadence": "monthly", "source": "inbox"}).json() == {"inbox": "monthly"}
    assert admin.post("/updates/cadence", json={"cadence": "hourly"}).status_code == 422
    assert admin.post("/updates/cadence", json={"cadence": "weekly", "source": "nope"}).status_code == 422
    got = admin.post("/updates/check").json()
    assert got["inbox"]["changed"] is False and admin.get("/updates/status").json()["admin"] is True


def test_admin_run_starts_a_job_with_the_right_arguments(admin):
    r = admin.post("/updates/run", json={"sources": ["inbox"], "max_new": 5, "due_only": True})
    assert r.json() == {"started": True, "pid": 4242}
    assert admin.started == [["--trigger", "api", "--source", "inbox", "--max-new", "5", "--due"]]
    assert admin.post("/updates/run", json={"sources": ["somewhere"]}).status_code == 422
    assert admin.post("/updates/run", json={"max_new": 0}).status_code == 422


def test_admin_run_is_refused_while_a_run_holds_the_lock(admin):
    with store.lock("run"):
        assert admin.post("/updates/run", json={}).status_code == 409
    assert admin.started == []


def test_admin_rollback_and_approve_errors(admin, tiny_chunks, tiny_corpus_path):
    assert admin.post("/updates/rollback", json={}).status_code == 400            # nothing to roll back
    assert admin.post("/updates/rollback", json={"to": "../gen-0001"}).status_code == 422
    _promote_amendment(tiny_chunks, tiny_corpus_path)
    assert admin.post("/updates/rollback", json={"to": "gen-0009"}).status_code == 400
    r = admin.post("/updates/rollback", json={"to": "base"})
    assert r.status_code == 200 and r.json()["generation"] is None and store.current() is None
    assert admin.post("/updates/approve", json={"name": "missing", "by": "A. Reader"}).status_code == 400
    assert admin.post("/updates/approve", json={"name": "../x", "by": "A. Reader"}).status_code == 422
    assert admin.post("/updates/approve", json={"name": "x", "by": "A"}).status_code == 422          # an approver must be named
    assert admin.post("/updates/reject", json={"name": "missing"}).status_code == 400


def test_admin_approve_moves_a_proposal_to_the_inbox(admin):
    pipeline.pending_dir().mkdir(parents=True)
    rec = dict(NEW_420); rec.pop("effective_date")
    store.write_json(pipeline.pending_dir() / "p1.json", {"proposal": {"name": "p1"}, "records": [rec]})
    r = admin.post("/updates/approve", json={"name": "p1", "by": "A. Reader"})
    assert r.status_code == 200 and r.json()["approved_by"] == "A. Reader"
    assert json.loads((store.inbox() / "p1.json").read_text())[0]["approved_by"] == "A. Reader"


def test_admin_approve_reports_an_invalid_record(admin):
    pipeline.pending_dir().mkdir(parents=True)
    store.write_json(pipeline.pending_dir() / "p1.json", {"proposal": {"name": "p1"}, "records": [dict(NEW_420, authority="")]})
    r = admin.post("/updates/approve", json={"name": "p1", "by": "A. Reader"})
    assert r.status_code == 400 and "missing authority" in r.json()["detail"]


# ------------------------------------------------------------------------------------------------ engine swap
def test_reload_engine_swaps_the_engine_and_per_corpus_caches_follow(admin, monkeypatch, tiny_chunks):
    from dataclasses import replace
    old = api._engine
    before = {a["act"] for a in admin.get("/acts").json()}
    assert "Warehouse Test Act, 2026" not in before
    api_features._CLS[("x",)] = ["stale"]
    extra = replace(tiny_chunks[0], chunk_id="statute::warehouse-test-act-2026::5#c0", doc_id="statute::warehouse-test-act-2026::5",
                    act="Warehouse Test Act, 2026", section="5", title="5. Register — Warehouse Test Act, 2026")
    built = []
    def build(llm=None):
        built.append(llm)
        return QueryEngine(retriever=StubRetriever(list(tiny_chunks) + [extra], overlay={"generation": "gen-0001"}), llm=llm)
    monkeypatch.setattr(api, "_build_engine", build)
    r = admin.post("/updates/reload")
    assert r.status_code == 200 and r.json() == {"generation": None}
    assert api._engine is not old and built == [old.llm]                          # the language model client is kept
    assert "Warehouse Test Act, 2026" in {a["act"] for a in admin.get("/acts").json()}
    assert api_features._CLS == {}
    assert admin.get("/updates/status").json()["serving"] == {"generation": "gen-0001", "chunks": len(tiny_chunks) + 1}
    seen = api._register_stamp()                                                  # a notice-only run moves no pointer: the watcher
    pipeline._status.add_runtime([{"act": "Warehouse Test Act, 2026", "status": "repealed"}])   # reads the register file's time instead
    assert api._register_stamp() != seen


def test_served_generation_end_to_end(client, monkeypatch, fake_embedder, tiny_index, tiny_chunks, tiny_corpus_path):
    """A promoted amendment, loaded the way the API loads it (overlay="auto"), reaches /retrieve and /health."""
    from lawline.retrieval.hybrid import HybridRetriever
    _promote_amendment(tiny_chunks, tiny_corpus_path)
    r = HybridRetriever(index_dir=tiny_index, faiss_tag=TAG, embed_model=MODEL, chunks=list(tiny_chunks), load_reranker=False, overlay="auto")
    monkeypatch.setattr(api, "_engine", QueryEngine(retriever=r, llm=StubLLM()))
    got = client.post("/retrieve", json={"question": "cheats by means of a forged electronic token", "use_reranker": False}).json()
    top = got["passages"][0]
    assert top["chunk_id"].startswith(OLD_420) and "forged electronic token" in top["text"]
    assert top["updated"]["kind"] == "amended" and top["updated"]["effective_date"] == "2026-10-01"
    assert top["status"]["state"] == "repealed"
    assert not any("seven years" in p["text"] for p in got["passages"] if p["chunk_id"].startswith(OLD_420))
    h = client.get("/health").json()
    assert h["updates"] == "gen-0001" and h["ready"] is True and h["index"] == f"faiss_{TAG}" and h["encoder"] == MODEL
