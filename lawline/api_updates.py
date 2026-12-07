"""Routes for the Law Updates page: what is being served, the sources and their schedule, the run history, the
documents each run added or amended, and the before/after wording of an amended provision.

Reading is open. Anything that changes state (checking now, starting a run, rolling back, changing a cadence) needs
the header X-Admin-Token to equal LAWLINE_ADMIN_TOKEN; when that variable is not set those routes are closed and
updates are run from the command line (python -m lawline.updates)."""
from __future__ import annotations
import hmac, os
from functools import lru_cache
from typing import Literal
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from .updates import pipeline, status, store
from .updates.overlay import Overlay
from .updates.sources import SourceError

router = APIRouter(prefix="/updates")
Cadence = Literal["daily", "weekly", "fortnightly", "monthly", "bimonthly", "quarterly", "halfyearly", "manual"]
SourceName = Literal["sc_open_data", "india_code", "hf_statutes", "inbox"]


def admin(x_admin_token: str | None = Header(None)):
    want = os.environ.get("LAWLINE_ADMIN_TOKEN")
    if not want:
        raise HTTPException(403, "Updates are run from the command line on this deployment (no admin token is configured).")
    if not x_admin_token or not hmac.compare_digest(x_admin_token.encode(), want.encode()):
        raise HTTPException(401, "That admin token is not correct.")


ADMIN = [Depends(admin)]


def _serving() -> dict | None:
    """What the engine in memory holds (None until the first request has loaded it)."""
    from . import api
    e = api._engine
    r = getattr(e, "retriever", None)
    if r is None or not hasattr(r, "chunks"):
        return None
    m = getattr(r, "overlay", None)
    return {"generation": m["generation"] if m else None, "chunks": len(r.chunks)}


@router.get("/status")
def updates_status(x_admin_token: str | None = Header(None)):
    out = pipeline.overview()
    out["serving"] = _serving()
    out["admin"] = bool(os.environ.get("LAWLINE_ADMIN_TOKEN"))
    out["auto"] = os.environ.get("LAWLINE_UPDATES_AUTO") == "1"
    want = os.environ.get("LAWLINE_ADMIN_TOKEN")
    if out["job"] and want and x_admin_token and hmac.compare_digest(x_admin_token.encode(), want.encode()):
        try:                                   # the tail of the run's log names local paths: for the administrator only
            out["job"]["log"] = (store.root() / "last_run.log").read_text(errors="replace")[-1500:]
        except FileNotFoundError:
            pass
    return out


@router.get("/history")
def updates_history(limit: int = Query(20, ge=1, le=200)):
    return store.runs(limit)


@router.get("/changes")
def updates_changes(run_id: str = Query(..., max_length=40), kind: Literal["", "added", "amended", "notice"] = "",
                    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    rows = store.run_changes(run_id)
    if kind:
        rows = [r for r in rows if r["kind"] == kind]
    return {"total": len(rows), "rows": rows[offset:offset + limit]}


@lru_cache(maxsize=2)
def _generation_docs(name: str) -> dict:
    return {d["doc_id"]: d for d in Overlay(store.generation_dir(name)).docs()}


@router.get("/diff")
def updates_diff(doc_id: str = Query(..., max_length=300)):
    """The wording being served and every wording it replaced, oldest first."""
    cur = store.current()
    doc = _generation_docs(cur).get(doc_id) if cur else None
    old = store.versions_of(doc_id)
    if doc is None and not old:
        raise HTTPException(404, "no update has touched this document")
    u = ((doc or {}).get("extra") or {}).get("update") or {}
    return {"doc_id": doc_id, "title": (doc or old[-1])["title"],
            "current": {"text": doc["text"], "since": u.get("effective_date") or u.get("date"), "kind": u.get("kind"),
                        "authority": doc["extra"].get("authority"), "url": doc["extra"].get("authority_url") or doc["extra"].get("source_url")} if doc else None,
            "previous": [{"text": v["text"], "valid_from": v.get("valid_from"), "valid_to": v.get("valid_to"), "superseded_by": v.get("superseded_by")} for v in old]}


@router.get("/register")
def updates_register():
    """The Acts and provisions recorded as not in force, with the date, the successor and the source checked."""
    rows = [{"act": e["act"], "section": e.get("section"), "status": e["status"], "effective_date": e.get("effective_date"),
             "successor": e.get("successor"), "note": status.note(e), "sources": e.get("sources") or ([e["authority_url"]] if e.get("authority_url") else [])}
            for e in status.entries()]
    return sorted(rows, key=lambda r: (r["effective_date"] or "", r["act"]), reverse=True)


@router.get("/pending")
def updates_pending():
    """Statute changes a source has prepared and nobody has decided on yet."""
    return pipeline.pending()


# ------------------------------------------------------------------------------------------------ admin
class ApproveIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    by: str = Field(..., min_length=2, max_length=80)


class RejectIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    by: str = Field("", max_length=80)
    reason: str = Field("", max_length=300)


@router.post("/approve", dependencies=ADMIN)
def updates_approve(q: ApproveIn):
    """Accept a proposal: it moves to the inbox stamped with the approver, and the next run takes it in."""
    try:
        return pipeline.approve(q.name, q.by)
    except (ValueError, SourceError) as e:
        raise HTTPException(400, str(e))


@router.post("/reject", dependencies=ADMIN)
def updates_reject(q: RejectIn):
    try:
        return pipeline.reject(q.name, q.by, q.reason)
    except ValueError as e:
        raise HTTPException(400, str(e))


class RunIn(BaseModel):
    sources: list[SourceName] = Field(default_factory=list, max_length=4)
    max_new: int | None = Field(None, ge=1, le=5000)
    due_only: bool = False


@router.post("/check", dependencies=ADMIN)
def updates_check():
    try:
        return pipeline.check()
    except store.Busy as e:
        raise HTTPException(409, str(e))


@router.post("/run", dependencies=ADMIN)
def updates_run(q: RunIn):
    if store.lock_holder() is not None:
        raise HTTPException(409, "An update is already running.")
    from .api import start_update_job
    args = ["--trigger", "api"] + [x for s in q.sources for x in ("--source", s)] + (["--max-new", str(q.max_new)] if q.max_new else []) + (["--due"] if q.due_only else [])
    return {"started": True, "pid": start_update_job(args)}


class RollbackIn(BaseModel):
    to: str | None = Field(None, max_length=20, pattern=r"^(gen-\d{4}|base)$")


@router.post("/rollback", dependencies=ADMIN)
def updates_rollback(q: RollbackIn):
    try:
        return pipeline.rollback(q.to)
    except store.Busy as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


class CadenceIn(BaseModel):
    cadence: Cadence
    source: SourceName | None = None


@router.post("/cadence", dependencies=ADMIN)
def updates_cadence(q: CadenceIn):
    return pipeline.set_cadence(q.cadence, [q.source] if q.source else None)


@router.post("/reload", dependencies=ADMIN)
def updates_reload():
    from .api import reload_engine
    return reload_engine()
