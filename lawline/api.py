"""FastAPI wrapper around the QueryEngine."""
from __future__ import annotations
import gc, logging, os, subprocess, sys, threading, time
from typing import Literal
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field
from .config import RetrievalConfig
from .ratelimit import llm_budget
from . import __version__

app = FastAPI(title="LawLine AI", version=__version__, description="Hybrid RAG for Indian legal research")
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
_engine = None
_engine_lock = threading.Lock()
_served = (None, 0.0)                       # the update generation the engine was loaded with, and when it was promoted
_watcher = None
log = logging.getLogger("lawline")


def _build_engine(llm=None):
    from .engine import QueryEngine
    from .generation.llm import LLMClient
    # an interactive request may honour one ~40 s free-tier rate-limit hint, then gives up instead of queueing
    tag, model = serving()
    return QueryEngine(llm=llm or LLMClient(max_wait_s=float(os.environ.get("LAWLINE_LLM_MAX_WAIT_S", "60"))), faiss_tag=tag, embed_model=model,
                       overlay="auto")      # the base corpus plus whatever updates this installation has promoted


def serving() -> tuple[str, str]:
    """(FAISS index tag, embedding model). The fine-tuned pair when it is on disk, unless the environment names another:
    a bare `uvicorn lawline.api:app` should serve the system the results describe, not the off-the-shelf baseline."""
    from .updates.pipeline import serving_model
    return serving_model()


def get_engine():
    global _engine, _served
    if _engine is not None:
        return _engine
    with _engine_lock:                      # first requests can arrive together; load the indices and models once
        if _engine is None:
            from .updates import store
            stamp = store.current_stamp()
            _engine = _build_engine(); _served = stamp
            _start_watcher()
    return _engine


def _clear_caches():
    """The routes keep views derived from the loaded corpus (the list of Acts, full provision texts, counts)."""
    from . import api_ext, api_features, api_updates
    from .updates import status
    status.reload()
    for mod in (api_ext, api_features, api_updates):
        for obj in list(vars(mod).values()):
            if callable(getattr(obj, "cache_clear", None)):
                obj.cache_clear()
    for name in ("_CLS",):                           # model output cached per provision: the provision may have been reworded
        cache = getattr(api_features, name, None)
        if isinstance(cache, dict):
            cache.clear()


def reload_engine() -> dict:
    """Load the corpus again after an update was promoted or rolled back, and swap it in. Requests already running
    finish on the engine they started with; the models are shared, so only the chunk list and indices are read again."""
    global _engine, _served
    from .updates import store
    with _engine_lock:
        stamp = store.current_stamp()
        _engine, _served = _build_engine(llm=_engine.llm if _engine is not None else None), stamp
        _clear_caches()
    gc.collect()                                     # the old chunk list and indices go as soon as the last request on them ends
    log.info("corpus reloaded: serving %s", stamp[0] or "the base corpus")
    return {"generation": stamp[0]}


def _register_stamp() -> int:
    """When the notices written by updates last changed (0 when there are none)."""
    from .updates import store
    try:
        return (store.root() / "status.json").stat().st_mtime_ns
    except OSError:
        return 0


def _watch(poll_s: float):
    """Notices a promotion or rollback made by another process (the command line, a scheduled job) and reloads. A run
    that carried only notices promotes nothing, so the register's file is watched as well. With LAWLINE_UPDATES_AUTO=1
    it also starts the scheduled run itself when a source is due."""
    from .updates import pipeline, store
    auto, ticks, failed, notices = os.environ.get("LAWLINE_UPDATES_AUTO") == "1", 0, None, _register_stamp()
    while True:
        time.sleep(poll_s)
        try:
            stamp = store.current_stamp()
            if _engine is not None and store.enabled() and stamp != _served and stamp != failed:
                try:
                    reload_engine()
                except Exception:                        # keep serving what is loaded; try again only when the pointer moves again
                    failed = stamp
                    log.exception("could not load %s; still serving the previous corpus", stamp[0] or "the base corpus")
            if _register_stamp() != notices:             # a notice was filed or withdrawn: labels and the views built on them
                notices = _register_stamp()
                _clear_caches()
            ticks += 1
            if auto and ticks * poll_s >= 600:
                ticks = 0
                if pipeline.due() and store.lock_holder() is None:
                    start_update_job(["--due", "--trigger", "schedule"])
        except Exception:                                # the watcher must outlive a failed reload
            log.exception("update watcher")


def _start_watcher():
    global _watcher
    from .updates import store
    if _watcher is None and store.enabled() and os.environ.get("LAWLINE_UPDATES_POLL_S", "20") != "0":
        _watcher = threading.Thread(target=_watch, args=(float(os.environ.get("LAWLINE_UPDATES_POLL_S", "20")),), daemon=True, name="lawline-updates")
        _watcher.start()


def start_update_job(args: list[str]) -> int:
    """Run `python -m lawline.updates run ...` as its own process: building a generation needs a few gigabytes for a
    minute, which should not come out of the process that is answering requests. Returns the process id."""
    from .updates import store
    out = store.root() / "last_run.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as f:
        return subprocess.Popen([sys.executable, "-m", "lawline.updates", "run", *args], stdout=f, stderr=subprocess.STDOUT,
                                cwd=str(__import__("lawline.config", fromlist=["ROOT"]).ROOT)).pid


class QueryIn(BaseModel):
    question: str = Field(..., min_length=3, max_length=4000)
    use_llm: bool = True
    use_faiss: bool = True
    use_bm25: bool = True
    use_kg: bool = True
    use_reranker: bool = True
    final_k: int = Field(5, ge=1, le=20)
    doc_types: list[Literal["statute", "case"]] = Field(default_factory=list, max_length=2, description='e.g. ["statute"] or ["case"]; empty = all')


def _cfg(q: QueryIn) -> RetrievalConfig:
    return RetrievalConfig(use_faiss=q.use_faiss, use_bm25=q.use_bm25, use_kg=q.use_kg, use_reranker=q.use_reranker, final_k=q.final_k, doc_types=tuple(sorted(set(q.doc_types))))


@app.get("/health")
def health():
    """Liveness plus what is being served. `ready` turns true once the indices and models are in memory: the first
    request loads them (about 20 s), so a client can tell "starting" from "ready"."""
    tag, model = serving()
    r = getattr(_engine, "retriever", None)
    llm = getattr(_engine, "llm", None)
    return {"status": "ok", "version": __version__, "ready": _engine is not None, "index": f"faiss_{tag}",
            "encoder": os.path.basename(str(model).rstrip("/")), "updates": (getattr(r, "overlay", None) or {}).get("generation"),
            "llm": list(getattr(llm, "available", []) or []) if llm is not None else None}


@app.post("/query", dependencies=[Depends(llm_budget)])
def query(q: QueryIn):
    if not any((q.use_faiss, q.use_bm25, q.use_kg)):
        raise HTTPException(400, "enable at least one retriever")
    return get_engine().ask(q.question, _cfg(q), use_llm=q.use_llm).to_dict()


@app.post("/retrieve")
def retrieve(q: QueryIn):
    rr = get_engine().retriever.retrieve(q.question, _cfg(q))
    return {"passages": [{"rank": p.rank, "chunk_id": p.chunk.chunk_id, "citation": p.chunk.citation, "score": p.score,
                          "sources": p.sources, "text": p.chunk.text, **p.meta} for p in rr.passages], "timings_ms": rr.timings_ms}


from .api_ext import router as _ext
app.include_router(_ext)
from .api_features import router as _feat
app.include_router(_feat)
from .api_updates import router as _upd
app.include_router(_upd)
