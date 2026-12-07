"""lawline.updates.store: the schedule, atomic files, the run log, generation names, the CURRENT pointer and the lock."""
import json, os, subprocess, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures" / "updates"))
from updates_fakes import upd_env  # noqa: E402,F401
from lawline.updates import store  # noqa: E402

AT = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------ schedule
@pytest.mark.parametrize("cadence,days", [(c, d) for c, d in store.CADENCES.items() if d is not None])
def test_is_due_and_next_due_for_every_cadence(cadence, days):
    last = AT - timedelta(days=days)
    assert store.is_due(store.iso(last), cadence, at=AT)
    assert store.is_due(store.iso(last + timedelta(minutes=20)), cadence, at=AT)          # a job starting a little early still runs
    assert not store.is_due(store.iso(last + timedelta(hours=2)), cadence, at=AT)
    assert store.next_due(store.iso(AT), cadence) == store.iso(AT + timedelta(days=days))


def test_bimonthly_means_every_two_months_not_twice_a_month():
    assert store.CADENCES["bimonthly"] == 61 and store.CADENCES["fortnightly"] == 14


def test_manual_is_never_due_and_has_no_next_date():
    assert not store.is_due(None, "manual", at=AT)
    assert not store.is_due(store.iso(AT - timedelta(days=3650)), "manual", at=AT)
    assert store.next_due(store.iso(AT), "manual") is None and store.next_due(None, "manual") is None


def test_never_checked_is_due_now():
    assert store.is_due(None, "quarterly", at=AT) and store.is_due("not a timestamp", "weekly", at=AT)
    nd = store.parse(store.next_due(None, "weekly"))
    assert abs((nd - store.now()).total_seconds()) < 5


def test_unknown_cadence_counts_as_daily():
    assert store.is_due(store.iso(AT - timedelta(days=1)), "hourly", at=AT)
    assert not store.is_due(store.iso(AT - timedelta(hours=3)), "hourly", at=AT)


def test_parse_and_iso_round_trip():
    assert store.parse(store.iso(AT)) == AT
    assert store.parse(None) is None and store.parse("") is None and store.parse("2026-12-06") is None


# ------------------------------------------------------------------------------------------------ files
def test_write_json_is_atomic_and_leaves_no_temporary_file(upd_env):
    p = upd_env / "a" / "b.json"
    store.write_json(p, {"x": 1})
    store.write_json(p, {"x": 2, "words": "धारा"})
    assert store.read_json(p) == {"x": 2, "words": "धारा"}
    assert [f.name for f in p.parent.iterdir()] == ["b.json"]


def test_write_json_failure_keeps_the_old_file(upd_env):
    p = upd_env / "s.json"
    store.write_json(p, {"ok": True})
    with pytest.raises(TypeError):
        store.write_json(p, {"bad": object()})            # not serialisable: fails half way through the temporary file
    assert store.read_json(p) == {"ok": True}


def test_read_json_default_on_missing_or_malformed(upd_env):
    assert store.read_json(upd_env / "none.json", {"d": 1}) == {"d": 1}
    (upd_env).mkdir(parents=True, exist_ok=True); (upd_env / "bad.json").write_text("{not json")
    assert store.read_json(upd_env / "bad.json", []) == []


def test_state_round_trip(upd_env):
    st = store.load_state()
    assert st == {"sources": {}}
    st["sources"]["inbox"] = {"last_checked": "2026-12-01T00:00:00Z"}
    store.save_state(st)
    assert store.load_state()["sources"]["inbox"]["last_checked"] == "2026-12-01T00:00:00Z"


# ------------------------------------------------------------------------------------------------ runs
def test_run_log_is_returned_newest_first(upd_env):
    store.append_run({"run_id": "r20261201T000000Z", "status": "no_change"})
    store.append_run({"run_id": "r20261202T000000Z", "status": "promoted"}, [{"doc_id": "x", "kind": "added"}])
    store.append_run({"run_id": "r20261203T000000Z-rb", "status": "rolled_back"})
    assert [r["run_id"] for r in store.runs()] == ["r20261203T000000Z-rb", "r20261202T000000Z", "r20261201T000000Z"]
    assert [r["run_id"] for r in store.runs(1)] == ["r20261203T000000Z-rb"]
    assert store.run_changes("r20261202T000000Z") == [{"doc_id": "x", "kind": "added"}]
    assert store.run_changes("r20261201T000000Z") == []      # a run with no changes file


def test_a_torn_last_line_is_skipped(upd_env):
    store.append_run({"run_id": "r20261201T000000Z", "status": "no_change"})
    with open(upd_env / "history.jsonl", "a") as f:
        f.write('{"run_id": "r2026120')                  # a crash in the middle of a write
    assert [r["run_id"] for r in store.runs()] == ["r20261201T000000Z"]


def test_the_record_after_a_torn_line_is_not_lost(upd_env):
    store.append_run({"run_id": "r20261201T000000Z", "status": "no_change"})
    with open(upd_env / "history.jsonl", "a") as f:
        f.write('{"run_id": "r2026120')
    store.append_run({"run_id": "r20261203T000000Z", "status": "promoted"})
    assert [r["run_id"] for r in store.runs()] == ["r20261203T000000Z", "r20261201T000000Z"]


@pytest.mark.parametrize("bad", ["../state", "r20261202T000000Z/../../x", "state", "", "r2026", "r20261202T000000Z-UPPER", "/etc/passwd"])
def test_run_changes_refuses_ids_that_are_not_run_ids(upd_env, bad):
    store.write_json(upd_env / "state.json", [{"secret": 1}])
    store.write_json(upd_env / "runs" / "state.json", [{"secret": 1}])
    assert store.run_changes(bad) == []


def test_new_run_id_matches_the_run_id_pattern():
    assert store._RUN_ID.match(store.new_run_id())
    assert store._RUN_ID.match(store.new_run_id() + "-rb")


def test_two_runs_in_the_same_second_get_different_ids(monkeypatch):
    monkeypatch.setattr(store, "now", lambda: AT)
    assert store.new_run_id() != store.new_run_id()


def test_versions_are_kept_per_document_oldest_first(upd_env):
    store.append_versions([{"doc_id": "a", "text": "one"}, {"doc_id": "b", "text": "x"}])
    store.append_versions([{"doc_id": "a", "text": "two"}])
    assert [v["text"] for v in store.versions_of("a")] == ["one", "two"] and store.versions_of("zz") == []


# ------------------------------------------------------------------------------------------------ generations
def _gen(name, manifest=True):
    d = store.generation_dir(name); d.mkdir(parents=True, exist_ok=True)
    if manifest:
        store.write_json(d / "manifest.json", {"generation": name})
    return d


def test_generation_naming_skips_rejected_and_half_built(upd_env):
    assert store.next_generation() == "gen-0001" and store.generations() == []
    _gen("gen-0001"); _gen("gen-0002.rejected", manifest=True); _gen("gen-0003.building", manifest=False)
    _gen("gen-0004", manifest=False)                      # no manifest: never finished
    (store.root() / "overlay" / "notes.txt").write_text("x")
    assert store.next_generation() == "gen-0005"
    assert store.generations() == ["gen-0001"]


def test_current_and_set_current(upd_env):
    assert store.current() is None and store.current_stamp() == (None, 0.0)
    _gen("gen-0001"); _gen("gen-0002")
    store.set_current("gen-0002")
    assert store.current() == "gen-0002"
    gen, mtime = store.current_stamp()
    assert gen == "gen-0002" and mtime > 0
    assert not list(store.root().glob("CURRENT.tmp*"))
    store.set_current(None)
    assert store.current() is None
    store.set_current(None)                               # already the base: no error


@pytest.mark.parametrize("bad", ["gen-0009", "gen-1", "../gen-0001", "base", "gen-0001\n"])
def test_set_current_refuses_unknown_or_malformed_names(upd_env, bad):
    _gen("gen-0001")
    with pytest.raises(ValueError):
        store.set_current(bad)
    assert store.current() is None


@pytest.mark.parametrize("content", ["", "garbage", "gen-0007", "../../etc", "gen-0001.rejected"])
def test_malformed_or_dangling_pointer_means_the_base(upd_env, content):
    _gen("gen-0001"); _gen("gen-0001.rejected")
    (store.root() / "CURRENT").write_text(content)
    assert store.current() is None


def test_pointer_with_trailing_whitespace_is_read(upd_env):
    _gen("gen-0001")
    (store.root() / "CURRENT").write_text("  gen-0001 \n")
    assert store.current() == "gen-0001"


def test_pointer_to_a_generation_that_lost_its_manifest_means_the_base(upd_env):
    d = _gen("gen-0001"); store.set_current("gen-0001")
    (d / "manifest.json").unlink()
    assert store.current() is None


# ------------------------------------------------------------------------------------------------ switches
@pytest.mark.parametrize("value,on", [(None, True), ("on", True), ("OFF", False), ("0", False), ("false", False), ("no", False), ("1", True)])
def test_enabled(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv("LAWLINE_UPDATES", raising=False)
    else:
        monkeypatch.setenv("LAWLINE_UPDATES", value)
    assert store.enabled() is on


def test_paths_follow_the_environment(upd_env, tmp_path):
    assert store.root() == upd_env and store.inbox() == tmp_path / "inbox"


# ------------------------------------------------------------------------------------------------ lock
def test_second_holder_is_refused_and_the_lock_is_released(upd_env):
    with store.lock("run"):
        info = store.lock_holder()
        assert info["pid"] == os.getpid() and info["what"] == "run"
        with pytest.raises(store.Busy):
            with store.lock("rollback"):
                pass
        assert (upd_env / "update.lock").exists()         # the refused attempt did not remove the holder's lock
    assert not (upd_env / "update.lock").exists() and store.lock_holder() is None


def test_lock_is_released_when_the_body_raises(upd_env):
    with pytest.raises(RuntimeError):
        with store.lock():
            raise RuntimeError("boom")
    assert store.lock_holder() is None
    with store.lock():
        pass


def _dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"]); p.wait()
    return p.pid


def test_stale_lock_of_a_dead_process_is_taken_over(upd_env):
    upd_env.mkdir(parents=True, exist_ok=True)
    (upd_env / "update.lock").write_text(json.dumps({"pid": _dead_pid(), "what": "run"}))
    assert store.lock_holder() is None
    with store.lock("run"):
        assert store.lock_holder()["pid"] == os.getpid()


def test_unreadable_lock_file_is_treated_as_stale(upd_env):
    upd_env.mkdir(parents=True, exist_ok=True)
    (upd_env / "update.lock").write_text("")
    with store.lock():
        assert store.lock_holder()["pid"] == os.getpid()


def test_lock_held_by_another_live_process_is_respected(upd_env):
    upd_env.mkdir(parents=True, exist_ok=True)
    (upd_env / "update.lock").write_text(json.dumps({"pid": os.getppid(), "what": "run"}))
    assert store.lock_holder()["pid"] == os.getppid()
    with pytest.raises(store.Busy):
        with store.lock():
            pass
