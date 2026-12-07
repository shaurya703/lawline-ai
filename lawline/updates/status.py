"""Whether a provision is in force.

The corpus keeps repealed law on purpose: an offence committed before 1 July 2024 is still tried under the Indian
Penal Code, and old judgments cite the old sections. What the system must not do is present a repealed section as
the law today. This register says which Acts (or single provisions) are no longer in force, since when, and what
replaced them; the note travels with every passage handed to the language model and shown to the user.

Two files are read: `act_status.json` beside this module (curated; every entry names the source it was checked
against) and `status.json` in the updates directory (entries written by updates, which win where both speak).
"""
from __future__ import annotations
import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from . import store

CURATED = Path(__file__).with_name("act_status.json")
# States that are shown to the user. "outdated_text" is different in kind: the provision is in force, the stored wording is old.
NOT_IN_FORCE = {"repealed", "partly_repealed", "superseded", "struck_down", "read_down", "in_abeyance", "not_yet_in_force", "partly_in_force", "outdated_text"}
_MONTHS = "January February March April May June July August September October November December".split()


def long_date(iso_day: str | None) -> str | None:
    """2024-07-01 -> 1 July 2024."""
    try:
        d = date.fromisoformat((iso_day or "")[:10])
    except ValueError:
        return None
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def _entries(path: Path) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    return [e for e in (data.get("entries", []) if isinstance(data, dict) else data) if isinstance(e, dict) and e.get("act") and e.get("status")]


@lru_cache(maxsize=1)
def _register() -> tuple[dict, dict]:
    acts: dict[str, dict] = {}; provisions: dict[tuple[str, str], dict] = {}
    for e in _entries(CURATED) + _entries(store.root() / "status.json"):
        if e.get("section"):
            provisions[(e["act"], str(e["section"]).upper())] = e
        else:
            acts[e["act"]] = e
    return acts, provisions


def reload() -> None:
    _register.cache_clear()


def entries() -> list[dict]:
    """The register as it is listed: every entry saying an Act or a provision is not in force. An `in_force` entry
    withdraws an earlier one (for example an "older wording" flag once the official text is served) and is not listed."""
    acts, provisions = _register()
    return [e for e in list(acts.values()) + list(provisions.values()) if e["status"] in NOT_IN_FORCE]


def status_of(act: str | None, section: str | None = None) -> dict | None:
    """The entry for a provision: its own if it has one, else its Act's. None = nothing says it is not in force."""
    if not act:
        return None
    acts, provisions = _register()
    return provisions.get((act, str(section).upper())) if section is not None and (act, str(section).upper()) in provisions else acts.get(act)


def note(entry: dict) -> str:
    """One sentence that is safe to put in front of a user."""
    if entry.get("note"):
        return entry["note"]
    when = long_date(entry.get("effective_date"))
    words = {"repealed": "Repealed", "partly_repealed": "Partly repealed", "superseded": "Superseded", "struck_down": "Struck down",
             "read_down": "Read down", "in_abeyance": "In abeyance", "outdated_text": "The text shown is an earlier wording",
             "not_yet_in_force": "Enacted but not yet in force", "partly_in_force": "Only partly in force"}.get(entry["status"], entry["status"])
    s = words + (f" with effect from {when}" if when and entry["status"] in ("repealed", "partly_repealed", "superseded") else "")
    if entry.get("successor"):
        s += f"; replaced by the {entry['successor']}"
    return s + "."


def add_runtime(new: list[dict]) -> None:
    """Entries written by an update (a repeal notified after the curated register was last edited)."""
    path = store.root() / "status.json"
    have = {(e["act"], str(e.get("section") or "").upper()): e for e in _entries(path)}
    for e in new:
        key = (e["act"], str(e.get("section") or "").upper())
        old = have.get(key)
        if old and old.get("successor") and e.get("successor") and e["successor"] not in old["successor"]:
            e = {**e, "successor": old["successor"] + "; " + e["successor"]}      # two Acts each repealed part of it: keep both
        have[key] = e
    store.write_json(path, {"entries": list(have.values())})
    reload()


def passage_meta(chunk, updated: dict | None = None) -> dict:
    """Extra fields for a passage in an API response: `status` when its provision is not in force, `updated` when it
    arrived or changed through an update. Empty for the great majority of passages."""
    out = {}
    e = status_of(chunk.act, chunk.section) if chunk.doc_type == "statute" else None
    if e and e["status"] in NOT_IN_FORCE:
        out["status"] = {"state": e["status"], "date": e.get("effective_date"), "successor": e.get("successor"), "note": note(e)}
    u = (updated or {}).get(chunk.doc_id)
    if u:
        out["updated"] = {"kind": u.get("kind"), "date": u.get("date"), "effective_date": u.get("effective_date")}
    return out


def context_tag(chunk) -> str:
    """Appended to a passage's citation in the model's context, so the answer can say the provision is not in force."""
    e = status_of(chunk.act, chunk.section) if chunk.doc_type == "statute" else None
    if not e or e["status"] not in NOT_IN_FORCE:
        return ""
    return " — NOT IN FORCE: " + note(e) if e["status"] in ("repealed", "superseded", "struck_down", "in_abeyance") else " — NOTE: " + note(e)
