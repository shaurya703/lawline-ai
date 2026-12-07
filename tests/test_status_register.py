"""lawline.updates.status: the shipped register is well formed, a provision's own entry wins over its Act's, the notes
are what a user reads, and entries written by updates override curated ones."""
import json, re, sys
from datetime import date
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures" / "updates"))
from updates_fakes import upd_env  # noqa: E402,F401
from lawline.data.schema import Chunk  # noqa: E402
from lawline.updates import status, store  # noqa: E402

IPC = "Indian Penal Code, 1860"
CURATED = json.loads(status.CURATED.read_text(encoding="utf-8"))["entries"]


def _chunk(act, section, doc_type="statute", doc_id=None):
    return Chunk(chunk_id=(doc_id or f"statute::x::{section}") + "#c0", doc_id=doc_id or f"statute::x::{section}", doc_type=doc_type,
                 title="t", text="text", position=0, act=act, section=section)


# ------------------------------------------------------------------------------------------------ the shipped file
def test_every_curated_entry_has_act_status_and_sources():
    assert len(CURATED) >= 85
    for e in CURATED:
        assert isinstance(e.get("act"), str) and e["act"].strip(), e
        assert e.get("status") in status.NOT_IN_FORCE | {"in_force"}, e
        assert isinstance(e.get("sources"), list) and e["sources"], e
        assert all(isinstance(s, str) and (s.startswith("https://") or s.startswith("corpus:")) for s in e["sources"]), e


def test_curated_dates_are_real_days_and_not_in_the_future():
    for e in CURATED:
        if e.get("effective_date"):
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", e["effective_date"]), e
            assert date.fromisoformat(e["effective_date"]) <= date(2026, 12, 31), e


def test_curated_register_has_no_duplicate_keys():
    keys = [(e["act"], str(e.get("section") or "").upper()) for e in CURATED]
    assert len(keys) == len(set(keys))


def test_curated_act_names_end_with_a_year():
    for e in CURATED:
        assert re.search(r", (1[789]\d\d|20\d\d)$", e["act"]), e["act"]
        if e.get("successor"):
            assert re.search(r", (1[789]\d\d|20\d\d)$", e["successor"]), e["successor"]


def test_notes_are_one_plain_sentence_or_more_without_markup():
    for e in status.entries():
        n = status.note(e)
        assert n and n[0].isupper() and n.endswith(".") and "<" not in n and "**" not in n, n


# ------------------------------------------------------------------------------------------------ lookups
def test_status_of_prefers_the_provisions_own_entry(upd_env):
    act = status.status_of(IPC)
    assert act["status"] == "repealed" and act["successor"] == "Bharatiya Nyaya Sanhita, 2023"
    assert status.status_of(IPC, "302") is act                 # no entry of its own: the Act's
    assert status.status_of(IPC, "497")["status"] == "struck_down"
    assert status.status_of(IPC, "124a")["status"] == "in_abeyance"       # case of the suffix does not matter
    assert status.status_of(IPC, "377")["status"] == "read_down"


def test_status_of_unknown_or_missing(upd_env):
    assert status.status_of(None) is None and status.status_of("") is None
    assert status.status_of("Bharatiya Nyaya Sanhita, 2023", "103") is None
    assert status.status_of("No Such Test Act, 2099") is None


def test_long_date():
    assert status.long_date("2024-07-01") == "1 July 2024" and status.long_date("2024-07-01T00:00:00Z") == "1 July 2024"
    assert status.long_date(None) is None and status.long_date("2026-02-31") is None and status.long_date("soon") is None


@pytest.mark.parametrize("entry,want", [
    ({"status": "repealed", "effective_date": "2024-07-01", "successor": "Test Code, 2023"}, "Repealed with effect from 1 July 2024; replaced by the Test Code, 2023."),
    ({"status": "superseded", "effective_date": "2025-01-31"}, "Superseded with effect from 31 January 2025."),
    ({"status": "partly_repealed"}, "Partly repealed."),
    ({"status": "struck_down", "effective_date": "2018-09-27"}, "Struck down."),              # no "with effect from" for a ruling
    ({"status": "not_yet_in_force"}, "Enacted but not yet in force."),
    ({"status": "partly_in_force"}, "Only partly in force."),
    ({"status": "in_abeyance"}, "In abeyance."),
    ({"status": "repealed", "note": "Written by hand."}, "Written by hand."),
    ({"status": "repealed", "effective_date": "not a date"}, "Repealed."),
])
def test_note(entry, want):
    assert status.note(entry) == want


def test_context_tag(upd_env):
    assert status.context_tag(_chunk(IPC, "302")).startswith(" — NOT IN FORCE: Repealed on 1 July 2024")
    assert status.context_tag(_chunk(IPC, "497")).startswith(" — NOT IN FORCE: Struck down")
    assert status.context_tag(_chunk(IPC, "377")).startswith(" — NOTE: Read down")
    assert status.context_tag(_chunk("Bharatiya Nyaya Sanhita, 2023", "103")) == ""
    assert status.context_tag(_chunk(IPC, None, doc_type="case", doc_id="case::sc::x")) == ""   # a judgment is never tagged


def test_passage_meta(upd_env):
    m = status.passage_meta(_chunk(IPC, "302"))
    assert m == {"status": {"state": "repealed", "date": "2024-07-01", "successor": "Bharatiya Nyaya Sanhita, 2023", "note": status.note(status.status_of(IPC))}}
    assert status.passage_meta(_chunk("Bharatiya Nyaya Sanhita, 2023", "103")) == {}
    c = _chunk(None, None, doc_type="case", doc_id="case::sc::2026_1_1_10")
    upd = {"case::sc::2026_1_1_10": {"kind": "added", "date": "2026-12-06", "run_id": "r1", "source": "sc_open_data"}}
    assert status.passage_meta(c, upd) == {"updated": {"kind": "added", "date": "2026-12-06", "effective_date": None}}
    both = status.passage_meta(_chunk(IPC, "420", doc_id="statute::indian-penal-code-1860::420"),
                               {"statute::indian-penal-code-1860::420": {"kind": "amended", "date": "2026-12-01", "effective_date": "2026-10-01"}})
    assert set(both) == {"status", "updated"} and both["updated"]["effective_date"] == "2026-10-01"


# ------------------------------------------------------------------------------------------------ runtime entries
def test_runtime_entries_override_curated_ones(upd_env):
    status.add_runtime([{"act": IPC, "status": "repealed", "note": "Runtime note for the test.", "effective_date": "2024-07-01"},
                        {"act": "Old Warehouse Test Act, 1900", "status": "repealed", "successor": "Warehouse Test Act, 2026"},
                        {"act": "Warehouse Test Act, 2026", "section": "9", "status": "not_yet_in_force"}])
    assert status.note(status.status_of(IPC, "302")) == "Runtime note for the test."
    assert status.status_of(IPC, "497")["status"] == "struck_down"            # the provision's curated entry still wins over the Act's
    assert status.status_of("Old Warehouse Test Act, 1900")["successor"] == "Warehouse Test Act, 2026"
    assert status.context_tag(_chunk("Warehouse Test Act, 2026", "9")) == " — NOTE: Enacted but not yet in force."
    assert status.status_of("Warehouse Test Act, 2026", "8") is None
    assert len(status.entries()) == len(CURATED) + 2                          # the IPC entry replaced, two added


def test_runtime_entries_replace_their_own_earlier_versions(upd_env):
    status.add_runtime([{"act": "Old Warehouse Test Act, 1900", "status": "partly_repealed"}])
    status.add_runtime([{"act": "Old Warehouse Test Act, 1900", "status": "repealed"}])
    rows = store.read_json(upd_env / "status.json")["entries"]
    assert [r["status"] for r in rows] == ["repealed"] and status.status_of("Old Warehouse Test Act, 1900")["status"] == "repealed"


def test_an_in_force_entry_clears_the_tag(upd_env):
    status.add_runtime([{"act": IPC, "section": "302", "status": "in_force"}])
    assert status.passage_meta(_chunk(IPC, "302")) == {} and status.context_tag(_chunk(IPC, "302")) == ""
    assert len(status.entries()) == len(CURATED)                              # the register lists law not in force only
    status.add_runtime([{"act": "Negotiable Instruments Act, 1881", "section": "138", "status": "in_force"}])
    assert status.passage_meta(_chunk("Negotiable Instruments Act, 1881", "138")) == {}    # a curated "older wording" flag withdrawn
    assert len(status.entries()) == len(CURATED) - 1


def test_a_broken_runtime_file_is_ignored(upd_env):
    upd_env.mkdir(parents=True, exist_ok=True)
    (upd_env / "status.json").write_text("{broken")
    status.reload()
    assert len(status.entries()) == len(CURATED)
    (upd_env / "status.json").write_text(json.dumps([{"act": "A Test Act, 2026", "status": "repealed"}, {"act": "no status"}, "junk"]))
    status.reload()
    assert len(status.entries()) == len(CURATED) + 1


def test_register_is_read_from_the_current_updates_directory(upd_env, tmp_path, monkeypatch):
    status.add_runtime([{"act": "A Test Act, 2026", "status": "repealed"}])
    monkeypatch.setenv("LAWLINE_UPDATES_DIR", str(tmp_path / "elsewhere"))
    status.reload()
    assert status.status_of("A Test Act, 2026") is None
