"""Where changes to the law come from.

A source answers two questions. `fingerprint()` is cheap (one or two small requests) and says whether anything
upstream differs from what was last taken in; it is what a daily check runs. `fetch()` does the work: it returns
the documents that are new or reworded, already in the corpus's document shape and cleaned by the same functions
that built the corpus, so an added judgment is indistinguishable in form from one that was there from the start.

  sc_open_data   Supreme Court Reports, AWS Open Data bucket (CC-BY-4.0). The bucket is refreshed in batches; the
                 base corpus was built from a mirror taken on 15 January 2026, so anything published later is new.
                 Taken in automatically: adding a judgment does not change what any provision says.
  india_code     India Code, the Legislative Department's repository of central Acts (REST API). Detects Acts of
                 the current and previous year that the corpus lacks and prepares their sections from the official
                 text. Prepared, not applied: see below.
  hf_statutes    The two Hugging Face datasets part of the statute text came from. A new commit is downloaded and
                 compared section by section with what is stored. Prepared, not applied.
  inbox          Statute text and repeal notices that a person has approved, in data/inbox/, each naming where it
                 was published. The only door through which statute text enters the corpus.

Statutes are never changed without a person. The two statute sources write a proposal to data/updates/pending/;
`python -m lawline.updates approve NAME --by WHO` moves it to the inbox with the approver's name and the time, and
the next run takes it in. A wrong judgment in the corpus is one bad search result; a wrong section is a wrong
statement of the law, so it gets a reader.
"""
from __future__ import annotations
import difflib, hashlib, html, json, re, shutil, subprocess, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable
from ..data.schema import Document
from . import store

USER_AGENT = "corpus-updater/1.0"


class SourceError(RuntimeError):
    """The source could not be read or what it holds is not usable. The run carries on with the other sources."""


def http_get(url: str, timeout: float = 60, tries: int = 3, accept: str | None = None) -> bytes:
    last: Exception | None = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **({"Accept": accept} if accept else {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise SourceError(f"{url}: HTTP {e.code}") from None
            last = e
        except Exception as e:                      # timeouts, resets, DNS
            last = e
        time.sleep(1.5 * (i + 1))
    raise SourceError(f"{url}: {last}")


@dataclass
class Context:
    """What a fetch may ask about the corpus as it is served now, and where it may keep downloads."""
    live_hash: dict[str, str]                    # doc_id -> wording hash, base corpus plus the generation being served
    live_source: dict[str, str]                  # doc_id -> source label
    state: dict                                  # this source's saved state
    fingerprint: dict                            # what fingerprint() just returned
    cache: Path
    max_new: int | None = None
    statutes: Callable[[], tuple[dict, dict]] | None = None     # () -> (Act -> section numbers held, Act -> its words), built on demand
    log: Callable[[str], None] = print


@dataclass
class Fetched:
    documents: list[Document] = field(default_factory=list)
    statuses: list[dict] = field(default_factory=list)          # in-force entries (curated source only)
    proposals: list[dict] = field(default_factory=list)         # statute changes prepared for a person to approve: {name, title, url, notes, records}
    state: dict = field(default_factory=dict)                   # merged into the source's saved state once the run is promoted
    skipped: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    done: Callable[[str], None] | None = None                   # called with the run id after promotion


class Source:
    name = ""; label = ""; kind = ""; cadence = "daily"; url = ""; licence = ""
    snapshot = ""                                # what date the text the base corpus took from this source describes

    def baseline(self) -> dict | None:
        """The fingerprint the base corpus corresponds to, when that is known. None = the first check always looks."""
        return None

    def fingerprint(self) -> dict:
        raise NotImplementedError

    def fetch(self, ctx: Context) -> Fetched:
        raise NotImplementedError

    def describe(self, fingerprint: dict | None) -> str:
        return ""


# ------------------------------------------------------------------------------------------------ Supreme Court
S3 = "https://indian-supreme-court-judgments.s3.amazonaws.com"
BASE_SNAPSHOT = "2026-01-15"      # day the mirror the base corpus was built from was taken; rows scraped later are new
BASE_LAST_YEAR = 2025             # last reporting year the base corpus samples
PROTECTED_YEAR = 2016             # the SCR 2016 judgments are an evaluation set; a second copy of one would count as a miss


def pdf_to_text(pdf: bytes) -> str:
    if not shutil.which("pdftotext"):
        raise SourceError("pdftotext (poppler) is needed to read judgment PDFs; install poppler and run again")
    p = subprocess.run(["pdftotext", "-enc", "UTF-8", "-nopgbrk", "-", "-"], input=pdf, capture_output=True, timeout=180)
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else ""


class SupremeCourtReports(Source):
    name = "sc_open_data"; label = "Supreme Court Reports (AWS Open Data)"; kind = "judgments"; cadence = "daily"
    url = "https://registry.opendata.aws/indian-supreme-court-judgments/"; licence = "CC-BY-4.0"
    snapshot = "reports published up to 15 January 2026"

    def years(self) -> list[int]:
        y = store.now().year
        return [y - 1, y]                        # reports of last year keep arriving for months

    def fingerprint(self) -> dict:
        out = {}
        for y in self.years():
            xml = http_get(f"{S3}/?list-type=2&prefix=metadata/parquet/year%3D{y}/", timeout=30).decode("utf-8", "replace")
            etag = re.search(r"<ETag>(?:&quot;|\")?([0-9a-fA-F-]+)", xml); when = re.search(r"<LastModified>([^<]+)</LastModified>", xml)
            if etag:
                out[str(y)] = {"etag": etag.group(1), "modified": when.group(1) if when else None}
        if not out:
            raise SourceError("the bucket lists no metadata for " + " or ".join(map(str, self.years())))
        return out

    def describe(self, fingerprint):
        return "; ".join(f"{y}: published {v.get('modified', '?')[:10]}" for y, v in sorted((fingerprint or {}).items()))

    def metadata(self, year: int, etag: str, cache: Path):
        import pandas as pd
        f = cache / "sc" / f"metadata-{year}-{etag}.parquet"
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(http_get(f"{S3}/metadata/parquet/year={year}/metadata.parquet"))
        md = pd.read_parquet(f)
        md["bucket_year"] = year                 # the partition a PDF is filed under
        return md

    def text(self, path: str, year: int, cache: Path) -> str:
        f = cache / "sc" / "text" / f"{path}.txt"
        if f.exists():
            return f.read_text(encoding="utf-8")
        try:
            raw = pdf_to_text(http_get(f"{S3}/data/pdf/year={year}/english/{path}_EN.pdf"))
        except SourceError:
            return ""
        if raw.strip():
            f.parent.mkdir(parents=True, exist_ok=True); f.write_text(raw, encoding="utf-8")
        return raw

    def candidates(self, ctx: Context):
        """Rows published since the base corpus was built that the corpus does not hold and no earlier run decided on."""
        import pandas as pd
        from ..data.expand import sc_frame
        considered = set(ctx.state.get("considered", []))
        frames = [self.metadata(int(y), fp["etag"], ctx.cache) for y, fp in sorted(ctx.fingerprint.items())]
        md = sc_frame(pd.concat(frames, ignore_index=True))
        scraped = md["scraped_at"].fillna("").astype(str) if "scraped_at" in md else pd.Series("", index=md.index)
        fresh = (md.vol_year > BASE_LAST_YEAR) | (scraped.str[:10] > BASE_SNAPSHOT)
        ids = "case::sc::" + md.path.str.lower()
        keep = fresh & ~ids.isin(ctx.live_hash.keys()) & ~md.path.isin(considered) & (md.dec_year != PROTECTED_YEAR) & (md.vol_year != PROTECTED_YEAR)
        return md[keep].sort_values(["date", "path"], na_position="last")

    def fetch(self, ctx: Context) -> Fetched:
        from ..data.expand import sc_document
        rows = self.candidates(ctx)
        total = len(rows)
        if ctx.max_new is not None:
            rows = rows.head(ctx.max_new)
        ctx.log(f"{self.name}: {total} judgments published since the corpus was built" + (f", taking {len(rows)}" if len(rows) < total else ""))
        recs = list(rows.itertuples(index=False))
        with ThreadPoolExecutor(4) as ex:
            texts = list(ex.map(lambda r: self.text(r.path, int(r.bucket_year), ctx.cache), recs))
        out = Fetched(skipped={"pdf_unavailable": 0, "too_short_or_unreadable": 0})
        decided = []
        for r, raw in zip(recs, texts):
            if not raw.strip():
                out.skipped["pdf_unavailable"] += 1          # not marked as decided: tried again next run
                continue
            decided.append(r.path)
            doc = sc_document(r, raw, "update")
            if doc is None:
                out.skipped["too_short_or_unreadable"] += 1
                continue
            doc.extra["source_url"] = f"{S3}/data/pdf/year={int(r.bucket_year)}/english/{r.path}_EN.pdf"
            out.documents.append(doc)
        out.state = {"considered": sorted(set(ctx.state.get("considered", [])) | set(decided)), "backlog": total - len(recs) + out.skipped["pdf_unavailable"]}
        return out


# ------------------------------------------------------------------------------------------------ statute datasets
KB_REPO = "GSMS-B/indian-legal-knowledge-base-json"
BNS_REPO = "GSMS-B/indian-legal-sections-bns-bnss-bsa-2023"
BNS_FILE = "bns_bnss_bsa_sections.json"


class StatuteDatasets(Source):
    name = "hf_statutes"; label = "Statute datasets (Hugging Face)"; kind = "statutes"; cadence = "monthly"
    url = "https://huggingface.co/datasets/" + KB_REPO; licence = "CC-BY-4.0"
    snapshot = "dataset commits of 29 June and 19 October 2026 (the bare-acts dump underneath them was scraped in January 2024)"
    # The commits the base corpus was built from: until one of them moves there is nothing to take in.
    BUILT_FROM = {KB_REPO: "9e4dfff228742ede45525d0520ca6a73e109a2ef", BNS_REPO: "b2680e920dc25fcc9aa504015cf0660256af2a6c"}

    def baseline(self):
        return dict(self.BUILT_FROM)

    def fingerprint(self) -> dict:
        out = {}
        for repo in self.BUILT_FROM:
            info = json.loads(http_get(f"https://huggingface.co/api/datasets/{repo}", timeout=30))
            if not info.get("sha"):
                raise SourceError(f"{repo}: no commit id in the reply")
            out[repo] = info["sha"]
        return out

    def describe(self, fingerprint):
        return "; ".join(f"{r.split('/')[-1]} @ {s[:8]}" for r, s in (fingerprint or {}).items())

    def download(self, repo: str, sha: str, cache: Path) -> Path:
        from huggingface_hub import snapshot_download
        d = cache / "hf" / f"{repo.replace('/', '__')}@{sha[:12]}"
        snapshot_download(repo, repo_type="dataset", revision=sha, local_dir=str(d),
                          allow_patterns=["raw_acts/*"] if repo == KB_REPO else [BNS_FILE])
        return d

    def fetch(self, ctx: Context) -> Fetched:
        from ..data import expand, ingest
        from .overlay import doc_hash
        known = ctx.state.get("fingerprint") or self.baseline()
        out = Fetched()
        def changed(doc: Document, source: str) -> bool:      # stored from this dataset before, and worded differently now
            return ctx.live_source.get(doc.doc_id) == source and ctx.live_hash[doc.doc_id] != doc_hash(doc.text)
        if ctx.fingerprint.get(KB_REPO) != known.get(KB_REPO):
            acts_dir = self.download(KB_REPO, ctx.fingerprint[KB_REPO], ctx.cache) / "raw_acts"
            have, words = ctx.statutes()
            added, info = expand.load_key_acts(have, words, acts_dir)
            fresh = [d for d in added if d.doc_id not in ctx.live_hash]
            again = expand.reparse_key_acts(list(have), acts_dir)
            amended = [d for d in again.values() if changed(d, expand.SRC_ACTS)]
            gone = sum(1 for i, s in ctx.live_source.items() if s == expand.SRC_ACTS and i not in again)
            supplied = sum(1 for s in ctx.live_source.values() if s == expand.SRC_ACTS)
            notes = [f"{len(fresh)} new sections, {len(amended)} reworded" + (f", {gone} no longer in the dataset (kept: a repeal is recorded only from a notice)" if gone else "")]
            if supplied and len(amended) / supplied > 0.2:
                notes.append(f"WARNING: {len(amended)} of the {supplied} sections taken from this dataset are reworded at once; that is more likely a change of formatting than of law")
            self._propose(out, KB_REPO, ctx.fingerprint[KB_REPO], fresh + amended, notes)
        if ctx.fingerprint.get(BNS_REPO) != known.get(BNS_REPO):
            f = self.download(BNS_REPO, ctx.fingerprint[BNS_REPO], ctx.cache) / BNS_FILE
            docs = ingest.load_bns_family(f)
            take = [d for d in docs if d.doc_id not in ctx.live_hash or changed(d, "GSMS-B/bns-bnss-bsa")]
            self._propose(out, BNS_REPO, ctx.fingerprint[BNS_REPO], take, [f"{len(take)} sections new or reworded"])
        return out

    @staticmethod
    def _propose(out: Fetched, repo: str, sha: str, docs: list[Document], notes: list[str]) -> None:
        out.notes.append(f"{repo}: " + "; ".join(notes))
        if docs:
            out.proposals.append({"name": f"hf-{repo.split('/')[-1]}-{sha[:8]}", "title": f"{len(docs)} sections from {repo}", "url": f"https://huggingface.co/datasets/{repo}/tree/{sha}",
                                  "notes": notes, "records": [{"act": d.act, "section": d.section, "title": d.title.split(" — ")[0].split(". ", 1)[-1], "text": d.text, "chapter": d.chapter,
                                                               "authority": f"{repo} @ {sha[:12]}", "authority_url": f"https://huggingface.co/datasets/{repo}/tree/{sha}", "source": "hf/statute-datasets"} for d in docs]})


# ------------------------------------------------------------------------------------------------ India Code
IC_API = "https://indiacode.gov.in/server/api"
IC_SITE = "https://indiacode.gov.in/handle/"
IC_ACTS = "69a0c1fb-7b22-4481-b16a-1dc59b5d02e6"          # collection "Acts" of the community CENTRAL
IC_SECTIONS = "9a5b5f4a-4ccf-4cef-9820-0d33f8a6707f"      # the scope section items are searched in
_MONTH = {m: i + 1 for i, m in enumerate("january february march april may june july august september october november december".split())}
_DAY = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?(?:\s+day\s+of)?\s+([A-Za-z]+),?\s+(\d{4})")


def html_to_text(s: str) -> str:
    s = re.sub(r"<sup>\s*(\d+)\s*</sup>", r"[\1]", s or "")      # footnote markers stay visible
    s = re.sub(r"<br\s*/?>|</p>|</div>|</li>|<hr[^>]*>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ")
    return "\n".join(ln for ln in (re.sub(r"[ \t]+", " ", x).strip() for x in s.split("\n")) if ln)


def iso_day(text: str | None) -> str | None:
    """'1st day of October, 2026' -> 2026-10-01 (the first date in the text)."""
    m = _DAY.search(text or "")
    if not m or m.group(2).lower() not in _MONTH:
        return None
    try:
        return date(int(m.group(3)), _MONTH[m.group(2).lower()], int(m.group(1))).isoformat()
    except ValueError:                           # 31 February: a misprint is not a date
        return None


def act_key(name: str) -> str:
    """How two spellings of an Act's name are compared: 'The Bankers’ Books Evidence Act, 2026' = 'Bankers Books Evidence Act, 2026'."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^the\s+", "", (name or "").lower()))


def same_act(a: str, b: str) -> bool:
    ka, kb = act_key(a), act_key(b)
    if re.findall(r"\d+", ka) != re.findall(r"\d+", kb):      # the year, and any "(No. 2)", must agree exactly
        return False
    return ka == kb or difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.93

class IndiaCode(Source):
    name = "india_code"; label = "India Code (official text of central Acts)"; kind = "statutes"; cadence = "weekly"
    url = "https://indiacode.gov.in/"; licence = "Government of India, public record"
    snapshot = "not used for the base corpus"

    def years(self) -> list[int]:
        y = store.now().year
        return [y - 1, y]                        # India Code loads an Act months after assent

    def _objects(self, query: str) -> list[dict]:
        out, page = [], 0
        while True:
            d = json.loads(http_get(f"{IC_API}/discover/search/objects?dsoType=ITEM&{query}&size=100&page={page}", accept="application/json"))
            sr = d["_embedded"]["searchResult"]
            out += [o["_embedded"]["indexableObject"] for o in sr.get("_embedded", {}).get("objects", [])]
            page += 1
            if page >= int(sr.get("page", {}).get("totalPages", 1)) or page >= 10:
                return out

    @staticmethod
    def _mv(obj: dict, key: str) -> str | None:
        v = obj.get("metadata", {}).get(key) or [{}]
        return v[0].get("value")

    def _act(self, o: dict, year=None) -> dict:
        return {"name": re.sub(r"^The\s+", "", (self._mv(o, "dc.title") or o.get("name") or "").strip()).replace("’", "'"), "handle": o.get("handle"),
                "act_id": self._mv(o, "dc.identifier.act_id"), "number": self._mv(o, "dc.identifier.act_number"), "year": year or self._mv(o, "dc.date.act_year"),
                "enacted": self._mv(o, "dc.date.enact_date"), "modified": (o.get("lastModified") or "")[:19],
                "preamble": html_to_text(self._mv(o, "dc.identifier.preamble_description") or "")}

    def acts(self, year: int) -> list[dict]:
        return [self._act(o, year) for o in self._objects(f"scope={IC_ACTS}&f.date_act_year={year},equals")]

    def find(self, act_name: str) -> dict | None:
        """The India Code entry of an Act the corpus holds, by its name (the same Act of the same year), or None."""
        title = re.sub(r",?\s*(1[89]|20)\d\d\s*$", "", act_name).strip()
        q = urllib.parse.quote(f'dc.title:"{title}"')
        hits = [self._act(o) for o in self._objects(f"scope={IC_ACTS}&query={q}")]
        return next((a for a in hits if a["act_id"] and same_act(a["name"], act_name)), None)

    def official_text(self, act_name: str, held: dict[str, str]) -> dict:
        """A proposal that replaces an Act's sections with the consolidated text India Code serves today. `held`:
        section number -> the text the corpus has. Every section the official text contains is included, so after
        approval the Act reads as India Code has it, amendments and all; the notes say how far the two differed."""
        act = self.find(act_name)
        if act is None:
            raise SourceError(f"India Code lists no Act that matches {act_name!r}")
        records, _ = self.sections(act)
        if not records:
            raise SourceError(f"India Code lists the {act['name']} without section text")
        def words(t: str) -> list[str]:
            return re.findall(r"[a-z0-9]+", re.sub(r"\[\d{1,3}\]|\d{1,3}\s*\[|\]|\*{2,}", " ", t).lower())
        fetched = store.iso()[:10]
        held_up = {k.upper(): v for k, v in held.items()}
        new, changed, same = [], [], 0
        for r in records:
            r.update(act=act_name, authority=f"India Code consolidated text of Act No. {act['number']} of {act['year']}, as served on {fetched}")
            old = held_up.get(r["section"].upper())
            if old is None:
                new.append(r["section"]); continue
            ratio = difflib.SequenceMatcher(None, words(old), words(r["text"]), autojunk=False).ratio()
            if ratio < 0.9:
                changed.append((round(ratio, 2), r["section"]))
            else:
                same += 1
        absent = sorted(set(held_up) - {r["section"].upper() for r in records})
        notes = [f"{len(records)} sections in the official text; the corpus holds {len(held)}",
                 f"{same} read essentially the same (differences of layout and footnote marks), {len(changed)} differ in substance or extent, {len(new)} are not in the corpus"]
        if changed:
            notes.append("most different: " + ", ".join(f"s.{s} ({int(r * 100)}% alike)" for r, s in sorted(changed)[:12]))
        if new:
            notes.append("not in the corpus: " + ", ".join("s." + s for s in new[:25]))
        if absent:
            notes.append("held by the corpus but absent from the official text (left as they are; check whether omitted or mislabelled): " + ", ".join("s." + s for s in absent[:25]))
        return {"name": "indiacode-text-" + re.sub(r"[^a-z0-9]+", "-", act_name.lower()).strip("-"), "title": f"{act_name}: official consolidated text",
                "url": IC_SITE + act["handle"], "notes": notes, "records": records}

    def fingerprint(self) -> dict:
        return {str(y): {a["handle"]: a["modified"] for a in self.acts(y) if a["handle"]} for y in self.years()}

    def describe(self, fingerprint):
        return "; ".join(f"{y}: {len(v)} Acts listed" for y, v in sorted((fingerprint or {}).items()))

    @staticmethod
    def commencement(footnote: str) -> tuple[str | None, bool]:
        """(the date the whole Act came into force, whether the footnote brings in only some provisions).
        "1st day of October, 2026, vide Notifn. ..." is one date for the Act. "31st day of December, 2025--- Ss. 1
        to 3, sub-sections (1), (2) ... vide notification ..." names provisions: the rest are not yet in force, so
        no single date describes the Act and none is returned."""
        if not footnote:
            return None, False
        lead = re.split(r"\bvide\b", footnote, maxsplit=1, flags=re.I)[0]          # what is said before the notification is cited
        partial = bool(re.search(r"\bSs?\.\s*\d|\bsections?\s+\d|sub-sections?|\bChapters?\b|\bParts?\s+[IVX]", lead, re.I)) or len(_DAY.findall(re.sub(r"dated[^;]*", "", footnote))) > 1
        return (None, True) if partial else (iso_day(lead), False)

    def sections(self, act: dict) -> tuple[list[dict], str | None]:
        """(records in the inbox's shape, commencement date if section 1's footnote states one for the whole Act)."""
        objs = self._objects(f"scope={IC_SECTIONS}&f.act_id={act['act_id']},equals&sort=dc.identifier.section_number,ASC")
        rows, commenced = [], None
        self.partly_commenced = False
        for o in objs:
            sec = (self._mv(o, "dc.identifier.section_number") or "").strip().rstrip(".")
            head = (self._mv(o, "dc.title") or "").strip().rstrip(".").replace("’", "'")
            body = html_to_text(self._mv(o, "dc.identifier.section_page_note") or "").replace("’", "'")
            foot = html_to_text(self._mv(o, "dc.identifier.section_footnote") or "")
            if not sec or not body:
                continue
            if sec == "1" and foot:
                commenced, self.partly_commenced = self.commencement(foot)
            rows.append({"act": act["name"], "section": sec, "title": head, "text": f"{sec}. {head}.—{body}" + (f"\n{foot}" if foot else ""),
                         "authority": f"Act No. {act['number']} of {act['year']} (India Code)", "authority_url": IC_SITE + act["handle"], "source": "indiacode/updates"})
        def order(r):
            m = re.match(r"(\d+)([A-Za-z]*)", r["section"]); return (int(m.group(1)), m.group(2)) if m else (10 ** 6, r["section"])
        return sorted(rows, key=order), commenced

    def fetch(self, ctx: Context) -> Fetched:
        have, _ = ctx.statutes()
        proposed = set(ctx.state.get("proposed", []))
        out = Fetched()
        acts = [a for y in self.years() for a in self.acts(y)]
        missing = [a for a in acts if a["handle"] and a["act_id"] and a["handle"] not in proposed and not any(same_act(a["name"], h) for h in have)]
        take = missing[:ctx.max_new] if ctx.max_new else missing
        ctx.log(f"{self.name}: {len(acts)} Acts of {' and '.join(map(str, self.years()))} listed, {len(missing)} not in the corpus" + (f", preparing {len(take)}" if len(take) < len(missing) else ""))
        done, no_text = [], []
        for a in take:
            time.sleep(1.0)                      # a handful of requests a week; no reason to hurry them
            try:
                records, commenced = self.sections(a)
            except SourceError as e:
                out.notes.append(f"{a['name']}: {e}"); continue
            if not records:
                no_text.append(a["name"]); continue            # listed, but its sections are not published yet: looked at again next time
            assent = re.search(r"\[\s*(\d{1,2}(?:st|nd|rd|th)? \w+,? \d{4})\.?\s*\]", a["preamble"])
            for r in records:
                r.update({k: v for k, v in (("effective_date", commenced), ("date_of_assent", iso_day(assent.group(1)) if assent else None)) if v})
            notes = [f"{len(records)} sections from the official text",
                     "commencement: " + (commenced or ("section 1's footnote brings only some provisions into force: fill in effective_date section by section before approving"
                                                        if self.partly_commenced else "not stated in section 1's footnote; fill in effective_date before approving"))]
            for r in list(records):              # a repeal clause naming an Act the corpus holds becomes a drafted notice
                if re.search(r"repeal", r["title"], re.I):
                    # Only the sentence that repeals: the savings clause that follows names other Acts (the General
                    # Clauses Act in nearly every one) without repealing them.
                    operative = " ".join(ln for ln in r["text"].split("\n") if re.search(r"(?:is|are)\s+hereby\s+repealed|shall\s+stand\s+repealed", ln))
                    # "Part XIV of the ... Act, except section 411A" repeals part of an Act; "on and from such date as
                    # the Central Government may appoint" repeals it later. Neither is "repealed on the commencement date".
                    in_part = bool(re.search(r"\bParts?\s+[IVXL]+\b|\bexcept\b|\bsections?\s+\d|\bChapters?\s+[IVXL\d]", operative))
                    deferred = bool(re.search(r"such date as", operative))
                    for old in re.findall(r"[Tt]he ([A-Z][A-Za-z'’ ()\-]+? Act, (?:1[89]|20)\d\d)", operative):
                        if act_key(old) == "generalclausesact1897":
                            continue
                        hit = next((h for h in have if same_act(old, h)), None)
                        if hit and not same_act(hit, a["name"]) and not any(x.get("status") and x["act"] == hit for x in records):
                            dated = commenced and not deferred
                            records.append({"status": "partly_repealed" if in_part else "repealed", "act": hit, "successor": a["name"], **({"effective_date": commenced} if dated else {}),
                                            "authority": f"section {r['section']} of the {a['name']} (India Code)", "authority_url": IC_SITE + a["handle"], "drafted": True,
                                            "basis": operative[:500]})
                            notes.append(f"section {r['section']} repeals the {hit}" + (" in part" if in_part else "") + ": a notice is drafted"
                                         + ("; the clause repeals only part of that Act, read it" if in_part else "")
                                         + ("; the repeal takes effect on a date to be notified, so no date is filled in" if deferred else "") + "; confirm it before approving")
            out.proposals.append({"name": "indiacode-" + re.sub(r"[^a-z0-9]+", "-", a["name"].lower()).strip("-"), "title": a["name"], "url": IC_SITE + a["handle"], "notes": notes, "records": records})
            done.append(a["handle"])
        if no_text:
            out.notes.append(f"listed without section text yet: {', '.join(no_text)}")
        out.state = {"proposed": sorted(proposed | set(done)), "backlog": len(missing) - len(take)}
        return out


# ------------------------------------------------------------------------------------------------ curated inbox
SRC_CURATED = "curated/gazette"
_CURATED_SOURCES = {"curated/gazette", "indiacode/updates", "hf/statute-datasets"}
_PASS_THROUGH = ("effective_date", "authority", "authority_url", "date_of_assent", "approved_by", "approved_at", "probes")
_STATES = {"repealed", "partly_repealed", "superseded", "struck_down", "read_down", "in_abeyance", "not_yet_in_force", "partly_in_force", "outdated_text", "in_force"}


class Inbox(Source):
    """JSON or JSON-lines files in data/inbox/. Each record is one provision as it now reads:

        {"act": "Bharatiya Nyaya Sanhita, 2023", "section": "103", "title": "Punishment for murder", "text": "103. ...",
         "effective_date": "2026-02-01", "authority": "Act No. 4 of 2026, Gazette of India Extraordinary Part II Sec. 1",
         "authority_url": "https://egazette.gov.in/..."}

    or one notice that a provision or a whole Act is no longer in force:

        {"status": "repealed", "act": "Indian Telegraph Act, 1885", "effective_date": "2025-06-26",
         "successor": "Telecommunications Act, 2023", "authority": "S.O. ...", "authority_url": "https://..."}

    `authority` is required: nothing enters the corpus through this door without saying where it was published."""
    name = "inbox"; label = "Approved statute changes (data/inbox)"; kind = "curated"; cadence = "daily"
    url = "https://egazette.gov.in/"; licence = "public record"
    snapshot = "each entry carries its own commencement date"

    def files(self) -> list[Path]:
        d = store.inbox()
        return sorted(p for p in d.iterdir() if p.is_file() and p.suffix in (".json", ".jsonl")) if d.exists() else []

    def baseline(self):
        return {}                               # an empty folder is "nothing new"

    def fingerprint(self) -> dict:
        return {p.name: hashlib.sha1(p.read_bytes()).hexdigest()[:16] for p in self.files()}

    def describe(self, fingerprint):
        n = len(fingerprint or {})
        return f"{n} file{'s' if n != 1 else ''} waiting" if n else "empty"

    @staticmethod
    def records(path: Path) -> list[dict]:
        text = path.read_text(encoding="utf-8")
        try:
            if path.suffix == ".jsonl":
                rows = [json.loads(line) for line in text.splitlines() if line.strip()]
            else:
                data = json.loads(text)
                rows = data if isinstance(data, list) else [data]
        except json.JSONDecodeError as e:
            raise SourceError(f"{path.name}: not valid JSON ({e})") from None
        if not all(isinstance(r, dict) for r in rows):
            raise SourceError(f"{path.name}: every record must be an object")
        return rows

    @staticmethod
    def parse(rec: dict, where: str) -> tuple[Document | None, dict | None]:
        from ..data.ingest import slug, extract_section_refs
        def need(*keys):
            missing = [k for k in keys if not str(rec.get(k) or "").strip()]
            if missing:
                raise SourceError(f"{where}: missing {', '.join(missing)}")
        need("act", "authority")
        when = str(rec.get("effective_date") or "")
        if when and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", when):
            raise SourceError(f"{where}: effective_date must be YYYY-MM-DD")
        act = str(rec["act"]).strip()
        if rec.get("status"):
            if rec["status"] not in _STATES:
                raise SourceError(f"{where}: status must be one of {', '.join(sorted(_STATES))}")
            return None, {k: rec[k] for k in ("act", "section", "status", "effective_date", "successor", "note", "authority", "authority_url", "approved_by", "approved_at") if rec.get(k)}
        need("section", "text")
        sec, text = str(rec["section"]).strip().rstrip("."), str(rec["text"]).strip()
        if len(text.split()) < 5:
            raise SourceError(f"{where}: the text of section {sec} is too short to be a provision")
        if not re.fullmatch(r"[0-9]+[A-Za-z]{0,3}", sec):
            raise SourceError(f"{where}: section must look like 103 or 498A")
        title = str(rec.get("title") or "").strip().rstrip(".")
        year = re.search(r"(1[89]\d\d|20\d\d)\s*$", act)
        extra = {k: rec[k] for k in _PASS_THROUGH if rec.get(k)}
        if "probes" in extra and not (isinstance(extra["probes"], list) and all(isinstance(q, str) and q.strip() for q in extra["probes"])):
            raise SourceError(f"{where}: probes must be a list of questions")
        return Document(doc_id=f"statute::{slug(act)}::{sec}", doc_type="statute", source=rec["source"] if rec.get("source") in _CURATED_SOURCES else SRC_CURATED,
                        title=f"{sec}. {title[:140]} — {act}" if title else f"Section {sec} — {act}", text=text, act=act, section=sec,
                        chapter=rec.get("chapter"), year=int(year.group(1)) if year else None,
                        cited_sections=extract_section_refs(text, act), extra=extra), None

    def fetch(self, ctx: Context) -> Fetched:
        out = Fetched()
        files = self.files()
        seen: dict[str, str] = {}
        for p in files:
            for i, rec in enumerate(self.records(p), 1):
                doc, status = self.parse(rec, f"{p.name} record {i}")
                if status:
                    out.statuses.append(status)
                elif doc.doc_id in seen:
                    raise SourceError(f"{p.name} record {i}: {doc.doc_id} is also given in {seen[doc.doc_id]}")
                else:
                    seen[doc.doc_id] = p.name; out.documents.append(doc)
        def done(run_id: str):                   # the files are kept, out of the way, as the record of what was applied
            dest = store.inbox() / "processed" / run_id
            dest.mkdir(parents=True, exist_ok=True)
            for p in files:
                if p.exists():
                    shutil.move(str(p), str(dest / p.name))
        out.done = done
        out.notes.append(f"{len(files)} file(s): {len(out.documents)} provisions, {len(out.statuses)} notices")
        return out


REGISTRY: list[Source] = [SupremeCourtReports(), IndiaCode(), StatuteDatasets(), Inbox()]


def get(name: str) -> Source:
    for s in REGISTRY:
        if s.name == name:
            return s
    raise KeyError(f"unknown source {name!r}; known: {', '.join(s.name for s in REGISTRY)}")
