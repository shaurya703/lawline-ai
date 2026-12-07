"""lawline.updates.sources: inbox validation, India Code against two saved API responses, the text helpers, the
Supreme Court candidate filter and the S3 fingerprint. lawline.updates.sources.http_get is replaced in every test
that would touch the network."""
import json, sys
from pathlib import Path
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures" / "updates"))
from updates_fakes import ic_http, upd_env  # noqa: E402,F401
from lawline.updates import sources, store  # noqa: E402
from lawline.updates.sources import Context, IndiaCode, Inbox, SourceError, SupremeCourtReports, act_key, html_to_text, iso_day, same_act  # noqa: E402

BODY = "Whoever does the act described here shall be punished with a fine. Test wording only."
GOOD = {"act": "Warehouse Test Act, 2026", "section": "5", "title": "Register", "text": "5. Register.—" + BODY,
        "effective_date": "2026-10-01", "authority": "Act No. 99 of 2026 (test)", "authority_url": "https://example.org/a"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(url, *a, **k):
        raise AssertionError(f"network call in a test: {url}")
    monkeypatch.setattr(sources, "http_get", refuse)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)


def _ctx(**kw):
    base = dict(live_hash={}, live_source={}, state={}, fingerprint={}, cache=Path("/nonexistent"), log=lambda *_: None)
    return Context(**(base | kw))


# ------------------------------------------------------------------------------------------------ inbox: parse
def test_parse_a_provision():
    doc, status = Inbox.parse(dict(GOOD, probes=["what must a warehouse keeper keep?"], approved_by="A. Reader"), "f record 1")
    assert status is None
    assert doc.doc_id == "statute::warehouse-test-act-2026::5" and doc.doc_type == "statute" and doc.source == sources.SRC_CURATED
    assert doc.title == "5. Register — Warehouse Test Act, 2026" and doc.year == 2026 and doc.section == "5"
    assert doc.extra["effective_date"] == "2026-10-01" and doc.extra["authority"] and doc.extra["approved_by"] == "A. Reader"
    assert doc.extra["probes"] == ["what must a warehouse keeper keep?"]


def test_parse_keeps_a_known_source_label_and_replaces_an_unknown_one():
    assert Inbox.parse(dict(GOOD, source="indiacode/updates"), "x")[0].source == "indiacode/updates"
    assert Inbox.parse(dict(GOOD, source="anything/else"), "x")[0].source == sources.SRC_CURATED


def test_parse_section_suffix_and_trailing_dot():
    assert Inbox.parse(dict(GOOD, section="498A."), "x")[0].doc_id.endswith("::498A")
    assert Inbox.parse(dict(GOOD, title=""), "x")[0].title == "Section 5 — Warehouse Test Act, 2026"


@pytest.mark.parametrize("change,message", [
    ({"authority": ""}, "missing authority"),
    ({"authority": None}, "missing authority"),
    ({"act": "  "}, "missing act"),
    ({"text": ""}, "missing text"),
    ({"section": None}, "missing section"),
    ({"effective_date": "1/10/2026"}, "YYYY-MM-DD"),
    ({"effective_date": "2026-10-1"}, "YYYY-MM-DD"),
    ({"section": "5(1)"}, "section must look like"),
    ({"section": "Schedule I"}, "section must look like"),
    ({"text": "Too short."}, "too short"),
    ({"probes": "a single string"}, "probes"),
    ({"probes": ["ok", ""]}, "probes"),
])
def test_parse_rejects(change, message):
    with pytest.raises(SourceError, match=message):
        Inbox.parse(dict(GOOD, **change), "file.json record 3")


def test_parse_error_names_where():
    with pytest.raises(SourceError, match="file.json record 3"):
        Inbox.parse(dict(GOOD, authority=""), "file.json record 3")


def test_parse_status_notices():
    rec = {"status": "repealed", "act": "Old Test Act, 1900", "effective_date": "2026-07-01", "successor": "Warehouse Test Act, 2026",
           "authority": "S.O. 1 (test)", "authority_url": "https://example.org/n", "text": "ignored", "drafted": True}
    doc, status = Inbox.parse(rec, "x")
    assert doc is None
    assert status == {k: rec[k] for k in ("act", "status", "effective_date", "successor", "authority", "authority_url")}
    assert Inbox.parse({"status": "not_yet_in_force", "act": "A Test Act, 2026", "section": "7", "authority": "x"}, "x")[1]["section"] == "7"
    with pytest.raises(SourceError, match="status must be one of"):
        Inbox.parse(dict(rec, status="abolished"), "x")
    with pytest.raises(SourceError, match="missing authority"):
        Inbox.parse(dict(rec, authority=""), "x")
    with pytest.raises(SourceError, match="YYYY-MM-DD"):
        Inbox.parse(dict(rec, effective_date="July 2026"), "x")


@pytest.mark.parametrize("state", ["struck_down", "read_down", "in_abeyance"])
def test_inbox_accepts_every_state_the_register_knows(state):
    assert Inbox.parse({"status": state, "act": "A Test Act, 2026", "section": "7", "authority": "x"}, "x")[1]["status"] == state


# ------------------------------------------------------------------------------------------------ inbox: files
def _write(name, rows):
    store.inbox().mkdir(parents=True, exist_ok=True)
    p = store.inbox() / name
    p.write_text("\n".join(json.dumps(r) for r in rows) if name.endswith(".jsonl") else json.dumps(rows))
    return p


def test_inbox_fetch_reads_json_and_jsonl(upd_env):
    _write("a.json", [GOOD, {"status": "repealed", "act": "Old Test Act, 1900", "authority": "x"}])
    _write("b.jsonl", [dict(GOOD, section="6")])
    _write("notes.txt", ["ignored"])
    src = Inbox()
    assert [p.name for p in src.files()] == ["a.json", "b.jsonl"] and set(src.fingerprint()) == {"a.json", "b.jsonl"}
    assert src.describe(src.fingerprint()) == "2 files waiting" and src.describe({}) == "empty"
    got = src.fetch(_ctx())
    assert [d.section for d in got.documents] == ["5", "6"] and len(got.statuses) == 1
    assert got.notes == ["2 file(s): 2 provisions, 1 notices"]


def test_inbox_single_object_file(upd_env):
    _write("one.json", GOOD)
    assert len(Inbox().fetch(_ctx()).documents) == 1


def test_inbox_same_provision_in_two_files_is_refused(upd_env):
    _write("a.json", [GOOD]); _write("b.json", [dict(GOOD, text="5. Register.—" + BODY + " Changed.")])
    with pytest.raises(SourceError, match="also given in a.json"):
        Inbox().fetch(_ctx())


def test_inbox_bad_json_and_non_objects(upd_env):
    store.inbox().mkdir(parents=True)
    (store.inbox() / "bad.json").write_text("{nope")
    with pytest.raises(SourceError, match="not valid JSON"):
        Inbox().fetch(_ctx())
    (store.inbox() / "bad.json").write_text(json.dumps([GOOD, "text"]))
    with pytest.raises(SourceError, match="must be an object"):
        Inbox().fetch(_ctx())


def test_inbox_files_move_to_processed_after_promotion(upd_env):
    a = _write("a.json", [GOOD]); b = _write("b.jsonl", [dict(GOOD, section="6")])
    got = Inbox().fetch(_ctx())
    assert a.exists() and b.exists()                         # fetching alone moves nothing
    got.done("r20261206T000000Z")
    dest = store.inbox() / "processed" / "r20261206T000000Z"
    assert sorted(p.name for p in dest.iterdir()) == ["a.json", "b.jsonl"] and Inbox().files() == []
    assert Inbox().fingerprint() == {} == Inbox().baseline()


def test_inbox_missing_directory_is_empty(upd_env):
    assert Inbox().files() == [] and Inbox().fingerprint() == {}


# ------------------------------------------------------------------------------------------------ India Code
@pytest.fixture
def ic(monkeypatch):
    monkeypatch.setattr(sources, "http_get", ic_http)
    src = IndiaCode()
    monkeypatch.setattr(src, "years", lambda: [2026])
    return src


def test_indiacode_acts(ic):
    acts = ic.acts(2026)
    names = [a["name"] for a in acts]
    assert "Bankers' Books Evidence Act, 2026" in names and len(acts) == 4
    bb = next(a for a in acts if a["name"].startswith("Bankers"))
    assert bb["act_id"] == "AC_CEN_2_33_202615_1793781495664" and bb["number"] == "15" and bb["year"] == 2026
    assert bb["handle"] == "123456789/620605" and bb["enacted"]
    assert all(not a["name"].startswith("The ") and "’" not in a["name"] for a in acts)
    assert ic.fingerprint() == {"2026": {a["handle"]: a["modified"] for a in acts}}
    assert ic.describe(ic.fingerprint()) == "2026: 4 Acts listed"


def test_indiacode_sections_of_the_bankers_books_evidence_act(ic):
    bb = next(a for a in ic.acts(2026) if a["name"].startswith("Bankers"))
    rows, commenced = ic.sections(bb)
    assert commenced == "2026-10-01"                         # "1st day of October, 2026" in section 1's footnote
    assert [r["section"] for r in rows] == [str(i) for i in range(1, 17)]
    s1 = rows[0]
    assert s1["text"].startswith("1. Short title and commencement.—") and "[1]" in s1["text"]
    assert s1["authority"] == "Act No. 15 of 2026 (India Code)" and s1["authority_url"].endswith("123456789/620605")
    assert rows[15]["title"] == "Repeal and savings" and "Bankers' Books Evidence Act, 1891" in rows[15]["text"]
    for r in rows:                                           # every record is one the inbox accepts
        Inbox.parse(r, "x")


def test_indiacode_fetch_proposes_the_missing_act(ic):
    have = {"Kerala (Alteration of Name) Act, 2026": {"1"}}
    got = ic.fetch(_ctx(statutes=lambda: (have, {})))
    names = sorted(p["name"] for p in got.proposals)
    assert names == ["indiacode-bankers-books-evidence-act-2026"]
    prop = got.proposals[0]
    assert prop["title"] == "Bankers' Books Evidence Act, 2026" and prop["url"].endswith("123456789/620605")
    assert len(prop["records"]) == 16 and all(r["effective_date"] == "2026-10-01" and not r.get("status") for r in prop["records"])
    assert any("commencement: 2026-10-01" in x for x in prop["notes"])
    assert got.state == {"proposed": ["123456789/620605"], "backlog": 0}
    # the other listed Acts have no published sections in this fake: noted, not proposed, not marked done
    assert any("listed without section text yet" in x and "Tribunals Reforms Act, 2026" in x for x in got.notes)
    again = ic.fetch(_ctx(statutes=lambda: (have, {}), state=got.state))
    assert again.proposals == []


# Regression: the drafted notice was appended to `records` while the loop ran over it and raised KeyError: 'title'.
def test_indiacode_fetch_drafts_the_repeal_of_an_act_the_corpus_holds(ic):
    have = {"Bankers Book Evidence Act, 1891": {"1"}}       # the corpus's own spelling of the 1891 Act
    got = ic.fetch(_ctx(statutes=lambda: (have, {})))
    prop = next(p for p in got.proposals if p["name"] == "indiacode-bankers-books-evidence-act-2026")
    notices = [r for r in prop["records"] if r.get("status")]
    assert len(notices) == 1 and len(prop["records"]) == 17
    n = notices[0]
    assert n["act"] == "Bankers Book Evidence Act, 1891" and n["status"] == "repealed" and n["drafted"] is True
    assert n["successor"] == "Bankers' Books Evidence Act, 2026" and n["effective_date"] == "2026-10-01" and "section 16" in n["authority"]
    Inbox.parse({k: v for k, v in n.items() if k != "drafted"}, "x")


def test_indiacode_max_new_limits_the_work_and_keeps_a_backlog(ic):
    got = ic.fetch(_ctx(statutes=lambda: ({}, {}), max_new=1))
    assert got.state["backlog"] == 3


# Regression: section 16(3) names the General Clauses Act, 1897 only to apply its section 6; it must not be drafted as repealed.
def test_indiacode_does_not_draft_a_repeal_of_an_act_only_mentioned_in_the_savings_clause(ic):
    have = {"Bankers Book Evidence Act, 1891": {"1"}, "General Clauses Act, 1897": {"6"}}
    got = ic.fetch(_ctx(statutes=lambda: (have, {})))
    prop = next(p for p in got.proposals if p["name"] == "indiacode-bankers-books-evidence-act-2026")
    assert [r["act"] for r in prop["records"] if r.get("status")] == ["Bankers Book Evidence Act, 1891"]


# ------------------------------------------------------------------------------------------------ text helpers
def test_html_to_text():
    assert html_to_text("<p>(1) First&nbsp;line<sup> 2 </sup></p><p>  (2)\tSecond   &amp; last<br/>tail</p>") == "(1) First line[2]\n(2) Second & last\ntail"
    assert html_to_text("") == "" and html_to_text(None) == ""
    assert html_to_text("<div>a</div><hr class='x'><li>b</li>") == "a\nb"


@pytest.mark.parametrize("text,want", [
    ("1. 1st day of October, 2026, vide Notifn. No. S.O. 5041 (E), dated 10th September, 2026", "2026-10-01"),
    ("dated 10th September, 2026", "2026-09-10"),
    ("on 1 July 2024", "2024-07-01"),
    ("22nd day of march 2025", "2025-03-22"),
    ("1st day of Octember, 2026", None),
    ("32nd day of October, 2026", None),
    ("October 1, 2026", None),
    ("", None),
    (None, None),
])
def test_iso_day(text, want):
    assert iso_day(text) == want


def test_iso_day_refuses_impossible_dates():
    assert iso_day("31st day of February, 2026") is None


def test_act_key_and_same_act():
    assert act_key("The Bankers’ Books Evidence Act, 2026") == act_key("Bankers Books Evidence Act, 2026") == "bankersbooksevidenceact2026"
    assert act_key("") == act_key(None) == ""
    assert same_act("Bankers' Books Evidence Act, 1891", "Bankers Book Evidence Act, 1891")
    assert same_act("Code of Criminal Procedure, 1973", "Code of Criminal Procedure Act, 1973")
    assert not same_act("Bankers' Books Evidence Act, 2026", "Bankers Book Evidence Act, 1891")      # another year
    assert not same_act("Finance Act, 2026", "Finance (No. 2) Act, 2026")
    assert not same_act("Representation of the People Act, 1950", "Representation of the People Act, 1951")


def test_same_act_tells_numbered_acts_of_one_year_apart():
    assert not same_act("Appropriation (No. 2) Act, 2026", "Appropriation (No. 3) Act, 2026")


# ------------------------------------------------------------------------------------------------ Supreme Court
S3_LIST = """<?xml version="1.0" encoding="UTF-8"?><ListBucketResult><Name>indian-supreme-court-judgments</Name><Contents>
<Key>metadata/parquet/year={y}/metadata.parquet</Key><LastModified>2026-11-2{d}T04:00:00.000Z</LastModified>
<ETag>&quot;{etag}&quot;</ETag><Size>12345</Size></Contents></ListBucketResult>"""


def test_sc_fingerprint_parses_the_s3_listing(monkeypatch):
    seen = []
    def fake(url, **kw):
        seen.append(url)
        y = 2025 if "year%3D2025" in url else 2026
        return S3_LIST.format(y=y, d=y - 2025, etag=f"abc{y}def-2").encode()
    monkeypatch.setattr(sources, "http_get", fake)
    src = SupremeCourtReports()
    monkeypatch.setattr(src, "years", lambda: [2025, 2026])
    fp = src.fingerprint()
    assert fp == {"2025": {"etag": "abc2025def-2", "modified": "2026-11-20T04:00:00.000Z"},
                  "2026": {"etag": "abc2026def-2", "modified": "2026-11-21T04:00:00.000Z"}}
    assert all("prefix=metadata/parquet/year%3D" in u for u in seen)
    assert src.describe(fp) == "2025: published 2026-11-20; 2026: published 2026-11-21"


def test_sc_fingerprint_with_an_empty_listing_is_an_error(monkeypatch):
    monkeypatch.setattr(sources, "http_get", lambda url, **kw: b"<ListBucketResult></ListBucketResult>")
    with pytest.raises(SourceError, match="lists no metadata"):
        SupremeCourtReports().fingerprint()


def _row(path, year, decided, scraped):
    return {"title": f"Test Party {path} v. State of Test", "judge": "A, B", "citation": f"[{year}] 1 S.C.R. 1", "case_id": None,
            "decision_date": decided, "disposal_nature": "Allowed", "path": path, "year": year, "scraped_at": scraped}


def test_sc_candidates_exclude_held_old_protected_and_considered(monkeypatch):
    rows = pd.DataFrame([
        _row("2026_1_1_10", 2026, "2026-01-20", "2026-02-01"),          # new: kept
        _row("2025_9_100_110", 2025, "2025-11-03", "2026-03-01"),       # last year's volume, published after the snapshot: kept
        _row("2026_1_11_20", 2026, "2026-01-21", "2026-02-01"),         # already held
        _row("2025_9_1_10", 2025, "2025-06-03", "2025-12-01"),          # scraped before the snapshot
        _row("2016_3_1_10", 2016, "2016-04-05", "2026-04-01"),          # the protected evaluation year
        _row("2017_1_1_10", 2017, "2016-12-20", "2026-04-01"),          # decided in 2016, reported in 2017: protected too
        _row("2026_1_31_40", 2026, "2026-02-02", "2026-02-05"),         # an earlier run already decided on it
    ])
    src = SupremeCourtReports()
    monkeypatch.setattr(src, "metadata", lambda year, etag, cache: rows[rows.year == year].assign(bucket_year=year).copy())
    ctx = _ctx(fingerprint={"2025": {"etag": "a"}, "2026": {"etag": "b"}}, live_hash={"case::sc::2026_1_11_20": "h"},
               state={"considered": ["2026_1_31_40"]})
    got = src.candidates(ctx)
    assert sorted(got.path) == ["2025_9_100_110", "2026_1_1_10"]
    assert list(got.path) == ["2025_9_100_110", "2026_1_1_10"]     # oldest decision first


def test_sc_candidates_held_check_is_case_insensitive(monkeypatch):
    rows = pd.DataFrame([_row("S_2026_1_1_10", 2026, "2026-01-20", "2026-02-01")])
    src = SupremeCourtReports()
    monkeypatch.setattr(src, "metadata", lambda year, etag, cache: rows.assign(bucket_year=year).copy())
    ctx = _ctx(fingerprint={"2026": {"etag": "b"}}, live_hash={"case::sc::s_2026_1_1_10": "h"})
    assert src.candidates(ctx).empty


def test_registry_and_get():
    assert [s.name for s in sources.REGISTRY] == ["sc_open_data", "india_code", "hf_statutes", "inbox"]
    assert sources.get("inbox").kind == "curated"
    with pytest.raises(KeyError, match="unknown source"):
        sources.get("nope")
    assert sources.StatuteDatasets().baseline() == sources.StatuteDatasets.BUILT_FROM
