"""Where update state lives, and what every other module of lawline.updates shares: the paths, the schedule,
the run log, the pointer to the generation being served, and the lock.

    data/updates/
      CURRENT             name of the generation being served (absent = the base corpus alone)
      state.json          per source: last fingerprint, when it was checked, when it last changed, its cadence
      history.jsonl       one line per run, oldest first
      runs/<run>.json     the documents a run added or amended
      versions.jsonl      superseded wordings of amended provisions, with the dates they were current
      status.json         in-force entries written by updates (the curated ones ship with the code)
      overlay/gen-0001/   the documents, chunks, vectors and rebuilt indices of one generation
      cache/              downloaded metadata and extracted text; safe to delete

Nothing here is tracked by git: it is the state of one installation.
"""
from __future__ import annotations
import json, os, re, time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from ..config import ROOT

# How often a source is looked at. "bimonthly" is every two months; twice a month is "fortnightly".
CADENCES = {"daily": 1, "weekly": 7, "fortnightly": 14, "monthly": 30, "bimonthly": 61, "quarterly": 91, "halfyearly": 182, "manual": None}


def root() -> Path:
    return Path(os.environ.get("LAWLINE_UPDATES_DIR") or ROOT / "data" / "updates")


def inbox() -> Path:
    return Path(os.environ.get("LAWLINE_INBOX_DIR") or ROOT / "data" / "inbox")


def enabled() -> bool:
    return os.environ.get("LAWLINE_UPDATES", "on").lower() not in ("off", "0", "false", "no")


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def write_json(path: Path, obj) -> None:
    """Write beside the target and rename over it, so a reader never sees half a file and a crash leaves the old one."""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    torn = False
    try:                                     # a crash can leave the last line unfinished: start this record on its own line
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END); torn = f.read(1) != b"\n"
    except (FileNotFoundError, OSError):
        pass
    with open(path, "a", encoding="utf-8") as f:
        f.write(("\n" if torn else "") + json.dumps(row, ensure_ascii=False) + "\n")


def _lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:      # a line cut short by a crash is skipped, not fatal
                    continue
    return out


# ------------------------------------------------------------------------------------------------ schedule
def is_due(last_checked: str | None, cadence: str, at: datetime | None = None) -> bool:
    """A source never checked is due. "manual" is never due on its own."""
    days = CADENCES.get(cadence, 1)
    if days is None:
        return False
    last = parse(last_checked)
    return last is None or (at or now()) - last >= timedelta(days=days) - timedelta(minutes=30)   # a daily job that starts a little early still runs


def next_due(last_checked: str | None, cadence: str) -> str | None:
    days = CADENCES.get(cadence, 1)
    if days is None:
        return None
    last = parse(last_checked)
    return iso(last + timedelta(days=days)) if last else iso()


# ------------------------------------------------------------------------------------------------ state
def load_state() -> dict:
    st = read_json(root() / "state.json", {}) or {}
    st.setdefault("sources", {})
    return st


def save_state(state: dict) -> None:
    write_json(root() / "state.json", state)


# ------------------------------------------------------------------------------------------------ runs
_issued: set[str] = set()


def new_run_id(suffix: str = "") -> str:
    """r<UTC time>[-n][-suffix]. Two runs in the same second get different ids (the id names a file and a folder)."""
    base = "r" + now().strftime("%Y%m%dT%H%M%SZ")
    rid, n = base, 1
    while rid in _issued or (root() / "runs" / f"{rid}.json").exists():
        n += 1; rid = f"{base}-{n}"
    _issued.add(rid)
    return rid + (f"-{suffix}" if suffix else "")


def append_run(record: dict, changes: list[dict] | None = None) -> None:
    if changes is not None:
        write_json(root() / "runs" / f"{record['run_id']}.json", changes)
    _append(root() / "history.jsonl", record)


def runs(limit: int | None = None) -> list[dict]:
    """Newest first."""
    rows = _lines(root() / "history.jsonl")[::-1]
    return rows[:limit] if limit else rows


_RUN_ID = re.compile(r"^r\d{8}T\d{6}Z(?:-[a-z0-9]{1,12}){0,2}$")


def run_changes(run_id: str) -> list[dict]:
    if not _RUN_ID.match(run_id):            # the id becomes a file name
        return []
    return read_json(root() / "runs" / f"{run_id}.json", []) or []


def append_versions(rows: list[dict]) -> None:
    for r in rows:
        _append(root() / "versions.jsonl", r)


def versions_of(doc_id: str) -> list[dict]:
    """Superseded wordings of one document, oldest first."""
    return [r for r in _lines(root() / "versions.jsonl") if r.get("doc_id") == doc_id]


# ------------------------------------------------------------------------------------------------ generations
_GEN = re.compile(r"^gen-(\d{4})$")


def generation_dir(name: str) -> Path:
    return root() / "overlay" / name


def generations() -> list[str]:
    d = root() / "overlay"
    return sorted(p.name for p in d.iterdir() if _GEN.match(p.name) and (p / "manifest.json").exists()) if d.exists() else []


def next_generation() -> str:
    d = root() / "overlay"
    used = [int(m.group(1)) for p in (d.iterdir() if d.exists() else []) if (m := _GEN.match(p.name.split(".")[0]))]
    return f"gen-{max(used, default=0) + 1:04d}"


def current() -> str | None:
    """The generation being served, or None for the base corpus alone."""
    p = root() / "CURRENT"
    try:
        name = p.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return name if _GEN.match(name) and (generation_dir(name) / "manifest.json").exists() else None


def set_current(name: str | None) -> None:
    """Promotion and rollback are this one rename: readers see the old generation or the new one, never a mixture."""
    p = root() / "CURRENT"
    if name is None:
        p.unlink(missing_ok=True)
        return
    if not _GEN.match(name) or not (generation_dir(name) / "manifest.json").exists():
        raise ValueError(f"no such generation: {name}")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"CURRENT.tmp{os.getpid()}")
    tmp.write_text(name + "\n", encoding="utf-8")
    os.replace(tmp, p)


def current_stamp() -> tuple[str | None, float]:
    """(generation, mtime of the pointer): what a running API compares to notice a promotion or a rollback."""
    p = root() / "CURRENT"
    try:
        return current(), p.stat().st_mtime
    except FileNotFoundError:
        return None, 0.0


# ------------------------------------------------------------------------------------------------ lock
class Busy(RuntimeError):
    pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def lock_holder() -> dict | None:
    """Who holds the update lock, if a live process does."""
    info = read_json(root() / "update.lock")
    if not info or not _alive(int(info.get("pid", 0) or 0)):
        return None
    return info


@contextmanager
def lock(what: str = "run"):
    """One update at a time. A lock left by a process that no longer exists is taken over."""
    p = root() / "update.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if lock_holder() is not None:
                raise Busy("another update is running") from None
            p.unlink(missing_ok=True)            # stale: its process is gone
            continue
        with os.fdopen(fd, "w") as f:
            json.dump({"pid": os.getpid(), "what": what, "started": iso(), "t": time.time()}, f)
        break
    else:
        raise Busy("could not take the update lock")
    try:
        yield
    finally:
        p.unlink(missing_ok=True)
