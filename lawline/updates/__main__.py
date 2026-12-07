"""python -m lawline.updates <command>

  status                      what is being served, each source, when it is next due
  check   [--source S] [--due] [--json]
                              ask the sources whether anything changed upstream (no downloads of documents)
  run     [--source S] [--due] [--max-new N] [--dry-run] [--no-gate] [--gate-n N]
                              take in what changed: fetch, diff, index, gate, promote
  pending                     statute changes a source has prepared and nobody has decided on
  approve NAME --by WHO       accept a proposal: it goes to the inbox and the next run takes it in
  reject  NAME [--reason R]   decline a proposal
  sync-act "ACT NAME"         compare one Act the corpus holds with India Code's consolidated text and prepare
                              the official text for approval (how amendments to an existing Act are taken in)
  history [-n 10]             past runs
  changes RUN_ID              the documents a run added or amended
  rollback [--to GEN|base]    serve the previous generation again
  cadence NAME [--source S]   daily | weekly | fortnightly | monthly | bimonthly | quarterly | halfyearly | manual
  compact [--out FILE]        write base + updates as one corpus file, the input of the next full rebuild
  drill                       rehearse an amendment end to end in a scratch directory (touches nothing live)
"""
from __future__ import annotations
import argparse, json, sys
from . import pipeline, store
from .sources import SourceError


def _when(ts: str | None) -> str:
    return ts.replace("T", " ").replace("Z", " UTC") if ts else "never"


def cmd_status(a) -> int:
    o = pipeline.overview()
    if a.json:
        print(json.dumps(o, indent=1)); return 0
    gen = o["generation"]
    print(f"base corpus {o['base_version']}" + (f" + updates {gen} (built {_when(o['updated_at'])})" if gen else ", no updates applied"))
    if gen:
        c, live = o["counts"], o["live"]
        print(f"  {c['added']:,} documents added, {c['amended']:,} amended; serving {live['documents']:,} documents in {live['chunks']:,} chunks")
    if not o["enabled"]:
        print("  LAWLINE_UPDATES is off: the API serves the base corpus alone")
    print()
    for s in o["sources"]:
        flag = "changes waiting" if s["pending"] else ("error: " + s["error"] if s["error"] else "up to date")
        print(f"{s['name']:<14} {s['cadence']:<11} checked {_when(s['last_checked'])}; next due {_when(s['next_due'])}; {flag}")
        if s["upstream"]:
            print(f"{'':<14} upstream: {s['upstream']}")
    if o["job"]:
        print(f"\nan update is running (pid {o['job'].get('pid')}, started {_when(o['job'].get('started'))})")
    return 0


def cmd_check(a) -> int:
    res = pipeline.check(a.source or None, due_only=a.due)
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        for name, r in res.items():
            what = "skipped (not due)" if r.get("skipped") else ("error: " + r["error"] if r.get("error") else ("CHANGED upstream" if r["changed"] else "unchanged"))
            print(f"{name:<14} {what}" + (f"   [{r['detail']}]" if r.get("detail") else ""))
    return 2 if any(r.get("error") for r in res.values()) else (10 if a.exit_code and any(r.get("changed") for r in res.values()) else 0)


def _print_run(r: dict) -> None:
    c = r.get("counts") or {}
    print(f"{r['run_id']}  {r['status']:<11} {r.get('trigger', ''):<8} +{c.get('added', 0)} added, ~{c.get('amended', 0)} amended, {c.get('notices', 0)} notices"
          + (f"  -> {r['generation']}" if r.get("generation") else ""))
    g = r.get("gate") or {}
    if g.get("base"):
        print(f"{'':<20} gate: macro R@5 {g['base']['macro_R@5']:.3f} -> {g['updated']['macro_R@5']:.3f} ({g['change']:+.3f}, limit -{g['tolerance']:.3f}) on {g['base']['queries']} queries; "
              f"{g['reachability']['found']}/{g['reachability']['checked']} new documents reachable; {'passed' if g['passed'] else 'FAILED: ' + str(g.get('reason'))}")
    if g.get("flipped"):
        print(f"{'':<20} benchmark queries now missed: {g['flipped']['lost']}, newly found: {g['flipped']['gained']}; probe questions: {g['probes']['asked'] - len(g['probes']['failed'])}/{g['probes']['asked']}")
    for pr in r.get("proposals", []):
        print(f"{'':<20} awaiting approval: {pr['name']}  ({pr['provisions']} provisions, {pr['notices']} notices)  {pr.get('url') or ''}")
    for name, s in (r.get("sources") or {}).items():
        if s.get("error"):
            print(f"{'':<20} {name}: {s['error']}")


def cmd_run(a) -> int:
    r = pipeline.run(a.source or None, due_only=a.due, max_new=a.max_new, dry_run=a.dry_run, gate=not a.no_gate,
                     gate_n=a.gate_n, trigger=a.trigger)
    _print_run(r)
    if a.dry_run and r.get("plan"):
        for c in r["plan"][:20]:
            print(f"   {c['kind']:<8} {c['citation'][:110]}")
    return 0 if r["status"] in ("promoted", "no_change", "dry_run", "awaiting_approval") else 1


def cmd_pending(a) -> int:
    rows = pipeline.pending()
    if a.json:
        print(json.dumps(rows, indent=1)); return 0
    for p in rows:
        print(f"{p['name']}\n   {p.get('title')}: {p['provisions']} provisions, {p['notices']} notices; prepared {_when(p.get('prepared'))} from {p.get('source')}\n   {p.get('url') or ''}")
        for n in p.get("notes", []):
            print(f"   - {n}")
    if not rows:
        print("nothing is waiting for approval")
    return 0


def cmd_approve(a) -> int:
    r = pipeline.approve(a.name, a.by)
    print(f"approved by {r['approved_by']}: {r['records']} records moved to the inbox; `python -m lawline.updates run --source inbox` takes them in")
    return 0


def cmd_sync_act(a) -> int:
    r = pipeline.sync_act(a.act)
    print(f"prepared {r['name']}: {r['provisions']} sections  {r['url']}")
    for n in r["notes"]:
        print(f"   - {n}")
    print(f"review data/updates/pending/{r['name']}.json, then: python -m lawline.updates approve {r['name']} --by NAME")
    return 0


def cmd_reject(a) -> int:
    pipeline.reject(a.name, a.by or "", a.reason or "")
    print(f"rejected {a.name}")
    return 0


def cmd_history(a) -> int:
    rows = store.runs(a.n)
    if a.json:
        print(json.dumps(rows, indent=1)); return 0
    for r in rows:
        _print_run(r)
    if not rows:
        print("no runs yet")
    return 0


def cmd_changes(a) -> int:
    rows = store.run_changes(a.run_id)
    for c in rows:
        print(f"{c['kind']:<8} {c['citation'][:120]}" + (f"   [{c['effective_date']}]" if c.get("effective_date") else ""))
    print(f"{len(rows)} changes")
    return 0


def cmd_rollback(a) -> int:
    r = pipeline.rollback(a.to)
    print(f"now serving {r['generation'] or 'the base corpus'} (undone: {r['undone']})")
    return 0


def cmd_cadence(a) -> int:
    for name, c in pipeline.set_cadence(a.name, a.source or None).items():
        print(f"{name:<14} {c}")
    return 0


def cmd_compact(a) -> int:
    from ..config import CORPUS_PATH, DATA_PROCESSED
    from ..data.schema import read_jsonl, write_jsonl
    from .overlay import Overlay
    ov = Overlay.resolve("auto")
    if ov is None:
        print("no updates are applied; the base corpus is already the whole corpus"); return 0
    out = a.out or str(DATA_PROCESSED / "corpus_next.jsonl")
    gone = ov.superseded()
    def rows():
        for d in read_jsonl(CORPUS_PATH):
            if d["doc_id"] not in gone:
                yield json.dumps(d, ensure_ascii=False)
        for d in ov.docs():
            yield json.dumps(d, ensure_ascii=False)
    n = write_jsonl(out, rows())
    print(f"{n:,} documents written to {out}\n"
          "Next: replace data/processed/corpus.jsonl with it, bump CORPUS_VERSION in lawline/config.py, then rebuild and\n"
          "re-measure as in the README (scripts/build_indices.py, lawline.eval.run_ablation, export_facts), and clear data/updates/.")
    return 0


def cmd_drill(a) -> int:
    from .drill import drill
    return drill(quick=not a.full_gate)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lawline.updates", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    def src(p):
        p.add_argument("--source", action="append", help="limit to this source (repeatable): sc_open_data, india_code, hf_statutes, inbox")
    p = sub.add_parser("status"); p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_status)
    p = sub.add_parser("check"); src(p); p.add_argument("--due", action="store_true", help="only sources whose cadence says they are due")
    p.add_argument("--json", action="store_true"); p.add_argument("--exit-code", action="store_true", help="exit 10 when something changed"); p.set_defaults(f=cmd_check)
    p = sub.add_parser("run"); src(p); p.add_argument("--due", action="store_true"); p.add_argument("--max-new", type=int)
    p.add_argument("--dry-run", action="store_true"); p.add_argument("--no-gate", action="store_true")
    p.add_argument("--gate-n", type=int, default=None, help="gate on a sample of this many benchmark queries instead of all 1,810")
    p.add_argument("--trigger", default="manual", choices=["manual", "schedule", "api"]); p.set_defaults(f=cmd_run)
    p = sub.add_parser("pending"); p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_pending)
    p = sub.add_parser("approve"); p.add_argument("name"); p.add_argument("--by", required=True, help="who approves"); p.set_defaults(f=cmd_approve)
    p = sub.add_parser("reject"); p.add_argument("name"); p.add_argument("--by"); p.add_argument("--reason"); p.set_defaults(f=cmd_reject)
    p = sub.add_parser("sync-act"); p.add_argument("act", help="the Act's name as the corpus has it, e.g. \"Negotiable Instruments Act, 1881\""); p.set_defaults(f=cmd_sync_act)
    p = sub.add_parser("history"); p.add_argument("-n", type=int, default=10); p.add_argument("--json", action="store_true"); p.set_defaults(f=cmd_history)
    p = sub.add_parser("changes"); p.add_argument("run_id"); p.set_defaults(f=cmd_changes)
    p = sub.add_parser("rollback"); p.add_argument("--to"); p.set_defaults(f=cmd_rollback)
    p = sub.add_parser("cadence"); p.add_argument("name", choices=list(store.CADENCES)); src(p); p.set_defaults(f=cmd_cadence)
    p = sub.add_parser("compact"); p.add_argument("--out"); p.set_defaults(f=cmd_compact)
    p = sub.add_parser("drill"); p.add_argument("--full-gate", action="store_true"); p.set_defaults(f=cmd_drill)
    a = ap.parse_args(argv)
    try:
        return a.f(a)
    except store.Busy as e:
        print(f"{e}; try again when it has finished", file=sys.stderr); return 3
    except (ValueError, FileNotFoundError, KeyError, SourceError) as e:
        print(f"error: {e}", file=sys.stderr); return 1


if __name__ == "__main__":
    sys.exit(main())
