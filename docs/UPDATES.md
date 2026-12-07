# Keeping the corpus current

What happens when the law changes: a new judgment is reported, Parliament passes an Act, a section is amended, an
Act is repealed. This document describes the mechanism (`lawline/updates/`), what was actually run with it, and its
limits. Commands are run from the repository root with the virtual environment active.

```
python -m lawline.updates status      # what is being served, each source, when it is next due
python -m lawline.updates check       # ask the sources whether anything changed (no documents are downloaded)
python -m lawline.updates run --due   # take in what changed, for the sources that are due
python -m lawline.updates drill       # rehearse a statute change end to end in a scratch directory
```

## The short answer

- **Judgments** are taken in automatically. A scheduled run asks the Supreme Court's open-data bucket whether new
  reports were published, fetches only the new ones, indexes them, checks that retrieval did not get worse, and
  starts serving them. Adding a judgment does not change what any provision says.
- **Statutes** are detected and prepared automatically and applied only after a person approves them. India Code
  (the Legislative Department's repository) is asked for the Acts of this year and last; an Act the corpus lacks is
  fetched section by section from the official text and written to a pending folder. `approve` moves it into the
  corpus's inbox with the approver's name and the time. Amendments to single sections, which reach the public as
  Gazette notifications, enter through the same inbox with the Gazette reference.
- **Repealed law is kept and labelled**, not deleted. An offence committed before 1 July 2024 is still tried under
  the Indian Penal Code. A register (`lawline/updates/act_status.json`) records which Acts and provisions are no
  longer in force, since when, and what replaced them; every passage shown to the user or handed to the language
  model carries that note.
- **The benchmark corpus stays frozen.** Updates are stored beside the base corpus, never written into it, so the
  published results stay true of the corpus they were measured on, and undoing an update is moving one pointer back
  (`rollback` also returns the sources and the register of notices to where they were before the undone run).

## How an update is stored

Nothing under `data/processed/` or `outputs/indices/` is rewritten. A run writes a *generation*:

```
data/updates/
  CURRENT                 the generation being served (absent: the base corpus alone)
  overlay/gen-0001/
    docs.jsonl            documents added since the base, and the current wording of amended ones
    chunks.jsonl          their chunks (the same chunker as the base)
    vectors.npy           embeddings of those chunks (the same encoder as the index being served)
    superseded.json       base documents hidden because a newer wording replaces them
    bm25/ kg/             BM25 and the knowledge graph rebuilt over base + updates
    manifest.json         counts, the base it was built on, the encoder, the run
    gate.json             the checks it passed
  history.jsonl           one line per run
  runs/<run>.json         the documents a run added or amended
  versions.jsonl          earlier wordings of amended provisions, with the dates they were current
  pending/                statute changes prepared by a source, waiting for a person
  state.json              per source: what was last taken in, when it was checked, its cadence
```

At start-up the retriever loads the base, removes the vectors and chunks of superseded documents, and appends the
generation's. BM25 and the graph are read from the generation, because their statistics (document frequencies,
average length, citation edges) depend on the whole collection and cannot be patched. A generation is applied only
to the base and encoder it was built for; on any mismatch the API serves the base and logs why.

Why it is built this way:

| Concern | Rewriting the corpus in place | Base + generation (what is built) |
|---|---|---|
| Cost of one update | re-embed 204,426 chunks: about 23 minutes | embed only the new chunks; BM25 and graph rebuild 12 s |
| Published results | describe a corpus that no longer exists | describe the base, which is unchanged |
| Undo | restore from a backup | `rollback`: one pointer moves |
| Hosted copies | every host must download everything again | hosts without updates keep serving the base |

The half-yearly step folds the generation into a new base (`compact` writes the merged corpus), followed by the
full rebuild and benchmark that produced v2. That is when the published numbers are re-measured and the corpus
version changes.

## Sources

| Source | What it gives | How a change is detected | Applied | Default cadence |
|---|---|---|---|---|
| `sc_open_data` | Supreme Court Reports, AWS Open Data (CC-BY-4.0) | ETag of this year's and last year's metadata file; new rows are those published after the mirror the base was built from (15 January 2026) | automatically | daily |
| `india_code` | Official text of central Acts, India Code REST API | the list of Acts of this year and last, with their last-modified times | after approval | weekly |
| `hf_statutes` | The two Hugging Face statute datasets used for part of the base | commit id of each dataset | after approval | monthly |
| `inbox` | Approved provisions and repeal notices in `data/inbox/` | the files present | automatically (they are already approved) | daily |

Cadences are per source and can be changed: `python -m lawline.updates cadence bimonthly --source india_code`
(daily, weekly, fortnightly, monthly, bimonthly = every two months, quarterly, halfyearly, manual).

Why these defaults, and what each costs on the 16 GB laptop the project runs on:

| Step | Cost | When |
|---|---|---|
| Check all sources | 4 to 6 small HTTP requests, a few seconds | daily |
| Take in new judgments | one PDF per judgment, about 18 chunks each at 150 chunks a second, plus 12 s to rebuild BM25 and the graph | when the check finds any; the bucket publishes in batches a few times a month |
| Gate | the 1,810 benchmark queries through the live retriever: a few minutes | every run that changes the corpus |
| Prepare a new Act | one request per Act, a few seconds | weekly; India Code loads an Act weeks to months after assent |
| Compaction | full re-embedding (23 minutes) and the full benchmark | half-yearly |

A daily statute check would find nothing on most days: Parliament passes thirty to forty Acts a year. The cadence
is a setting, not a property of the design.

Three ways to run on a schedule:

- `scripts/install_update_schedule.sh` installs a daily job on the machine that serves the corpus (a launchd agent
  on macOS, a crontab line on Linux); `--print` shows it without installing.
- `LAWLINE_UPDATES_AUTO=1` makes the API start the due run itself, as a separate process.
- `.github/workflows/law-updates.yml` checks the sources every day from GitHub and opens an issue when something
  changed, so a change is noticed even if the serving machine was off. It downloads no documents.

A running API notices a promotion or a rollback within twenty seconds and reloads the corpus without a restart;
requests already running finish on the corpus they started with.

## A statute change, step by step

```
python -m lawline.updates run --source india_code     # detects Acts the corpus lacks, prepares their sections
python -m lawline.updates pending                     # what is waiting, with the official link
python -m lawline.updates approve indiacode-bankers-books-evidence-act-2026 --by "Name"
python -m lawline.updates run --source inbox          # index, gate, serve
```

A prepared proposal is a JSON file in `data/updates/pending/`: one record per section (Act, section number,
heading, text, Act number and India Code link). The commencement date is filled in only when section 1's footnote
gives one date for the whole Act; where the footnote brings only some provisions into force, or gives none, it is
left blank with a note for the approver. When the operative sentence of a section headed "Repeal" names an Act the
corpus holds, a repeal notice for that Act is drafted in the same file: "partly repealed" when the sentence repeals
a Part or excepts sections, and without a date when the repeal is to take effect on a date still to be notified.
A drafted notice is a suggestion with the sentence it was drawn from beside it, for the approver to confirm.
The approver reads the file, corrects it if needed, and may attach questions to a provision (`"probes": [...]`):
the gate then requires each question to retrieve that provision.

An amendment to a single section is a record with the same Act and section number as the provision it replaces and
the new wording. The provision keeps its identifier; the previous wording moves to `versions.jsonl` with the date
it stopped being current, the application shows the two side by side, and retrieval returns only the new one.

An Act the corpus already holds is brought up to date as a whole:

```
python -m lawline.updates sync-act "Negotiable Instruments Act, 1881"
```

This finds the Act on India Code, fetches its consolidated text section by section, compares each section with the
corpus copy (ignoring layout and footnote marks), and prepares the official text as a proposal with a summary of
how far the two differ. After approval the Act reads as India Code has it, under the same identifiers, with every
replaced wording archived. This is how amendments to existing Acts are taken in when nobody filed them one by one,
and how a defect of the original snapshot is repaired from the official source.

Nothing enters through the inbox without `authority` (where it was published). Statutes are never changed
automatically: a wrong judgment in the corpus is one poor search result, a wrong section is a wrong statement of
the law.

## The gate

A generation is served only if all of these hold; otherwise it is kept aside as `gen-NNNN.rejected` and the
pointer does not move.

1. **Integrity.** The chunk list and the three indices describe the same collection; no identifier occurs twice;
   the new vectors are finite and unit length; no chunk of a superseded wording is still served.
2. **No regression.** The 1,810 frozen benchmark queries are run through the retriever exactly as it serves, once
   on the base and once with the generation. Macro Recall@5 may not fall by more than 0.02, and the queries that
   changed from found to missed, or the reverse, are recorded by identifier. The two figures are comparable with
   each other (same queries, same code, same settings). They are not the published benchmark figure, which is
   computed offline from longer ranked lists.
3. **Reachability.** A sample of the added documents must each be retrieved by a query made from its own heading.
   This shows they were indexed by every retriever; it does not measure quality.
4. **Probes.** Questions the approver attached to a provision must retrieve it.

New judgments compete with the documents the benchmark asks for, so a small drop is expected; the tolerance is how
much is accepted without a person looking. What the gate cannot do is judge whether the text of a new provision is
correct: that is what the approval step and the official source are for.

## What was run

These are real runs on the project laptop on 6 December 2026, not a simulation. The run log is
`data/updates/history.jsonl` on that machine (a copy is in `outputs/results/extras/updates_rehearsal/`); the
application's Law updates page shows the same records.

**Judgments.** The base corpus holds Supreme Court reports published up to 15 January 2026. The check found that the
bucket's 2025 file had been republished on 11 April 2026 and its 2026 file on 28 November 2026. The run found 582
reports published after the base was built (319 of the 2025 volumes, all 263 of 2026), fetched their PDFs, and kept
all 582. They became 10,140 chunks; only those were embedded. The whole run, including both passes of the gate,
took 10 minutes 52 seconds.

| Gate (1,810 benchmark queries, served path) | Base corpus | With the update |
|---|---|---|
| BNS-QA Recall@5 | 0.647 | 0.655 |
| Constitution-QA | 0.888 | 0.888 |
| IPC fact patterns | 0.314 | 0.314 |
| Supreme Court case retrieval | 0.915 | 0.913 |
| Macro | 0.691 | 0.693 |

8 queries that were answered are now missed and 12 that were missed are now answered; 40 of 40
sampled new judgments were retrievable by their own title. The gate passed and the generation was promoted. The API,
which was running, reloaded onto it by itself. (The gate's base figure, 0.691, is measured through the live system
and is close to the published offline 0.694, which is some evidence that what is served is what was evaluated.)

**Statutes.** The same day, the India Code source listed 20 central Acts of 2025 and 2026, none of which the corpus
held, and prepared all of them for approval: 823 sections, with one commencement date for the Act where section
1's footnote states one (18 of the 20; the National Sports Governance Act, 2025 is in force only in part and the
Repealing and Amending Act, 2025 states no date, so the approver sets those), and 13 drafted repeal
notices for Acts the corpus does hold (for example the Bankers' Books Evidence Act, 2026, in force from 1 October
2026, which repeals the 1891 Act of that name; the Immigration and Foreigners Act, 2025, which repeals four Acts;
the Merchant Shipping Act, 2025). They waited in `data/updates/pending/` for a person to approve, which happened the next day (below).

**Amendments to Acts already held.** `sync-act` was run on two Acts. For the Negotiable Instruments Act, 1881 the
official text has 155 sections: 107 read essentially as the corpus copy does, 47 differ in substance, and one is
missing from the corpus. Section 138 is among the 47: the corpus copy, from the January 2024 dump, still gives
imprisonment of up to one year for a dishonoured cheque, and the official text gives two years. For the Right to
Information Act, 2005 the official text has 31 sections against the 16 the corpus held; 12 of those 16 differ from
the official text (6 of them because the source dump stored a section's text under another number) and 15 sections
are missing. Both proposals were approved the next day (below). Before that, in a scratch copy of the update state (records:
`outputs/results/extras/updates_rehearsal/`) they
were approved and taken in together with the Bankers' Books Evidence Act, 2026: 169 provisions amended and 32
added, 259 chunks embedded, the three indices consistent at 204,452 chunks, the gate unchanged at 0.703 on a
400-query sample with no query lost or gained; afterwards the question "punishment for dishonour of a cheque"
returns section 138 in its official wording first, and the earlier wording is in the archive.

**Rehearsal.** `python -m lawline.updates drill` (output of 6 December in the same folder) takes the Bankers' Books Evidence Act, 2026 through the whole
statute path in a scratch directory: approval, indexing, the gate, the question "How is an entry in a banker's book
proved in court?" before and after, an amendment to one of its sections (invented text, marked as such), the
archived previous wording, and two rollbacks. It leaves the live state untouched.

**Approval, 7 December 2026.** A member of the team approved all 22 proposals after reading each drafted repeal
notice against its clause, as the proposals ask. That reading changed five notices. Three had been drafted as "partly
repealed" (two for the Merchant Shipping Act, 1958 and one for the Coasting Vessels Act, 1838): section 324 of the
Merchant Shipping Act, 2025 and section 42 of the Coastal Shipping Act, 2025 together repeal the 1958 Act wholly, and
section 324 repeals the 1838 Act wholly, so they were set to "repealed", which the curated register already recorded.
The notice for the Mahatma Gandhi National Rural Employment Guarantee Act, 2005 was withdrawn, because section 37 of
the 2025 Act repeals it from a date the Central Government is to appoint and the text gives none. A "partly in force"
notice was added for the National Sports Governance Act, 2025 from the footnote to its section 1. The run took 7 minutes
21 seconds: 839 provisions added (823 of the 20 new Acts, 15 of the Right to Information Act, 1 of the Negotiable
Instruments Act), 169 replaced by their official wording, 13 notices, 1,392 chunks embedded. The gate on all 1,810
queries moved from 0.694 to 0.695 (8 queries lost, 11 gained; 40 of 40 sampled new provisions retrievable by their own
title), the generation was promoted as gen-0002 and the running API reloaded onto it. It serves 55,167 documents in
215,725 chunks. Record: `outputs/results/extras/updates_rehearsal/live-run-history-2026-12-07.jsonl`. The approver was a
student, not a lawyer. One thing the run left behind: the curated register flags section 138 of the Negotiable
Instruments Act as an "older wording", which stopped being true once the official text was served. An `in_force` notice
withdraws such a flag; it was prepared as a proposal, approved the same day and taken in by a run that carried only
that notice. Such a run promotes no generation, so the running API also watches the register's file and refreshes its
labels when a notice is filed or withdrawn. The register as served lists 89 entries.

**Register.** 88 entries record Acts and provisions that are not in force: the three criminal-law Acts replaced on
1 July 2024, the Income-Tax Act, 1961 (1 April 2026), 29 entries for the labour Acts absorbed by the four labour codes (21
November 2025), shipping, ports and other Acts replaced in 2025 and 2026, older repeals such as the Prevention of
Terrorism Act, 2002, and four provisions struck down, read down or kept in abeyance by the Supreme Court (IPC 497,
377 and 124A; section 66A of the Information Technology Act). A date is given only where an official source or the
Act's own text states it.

## Limits

- The statute text of the base corpus is consolidated text as the source datasets held it, and those were scraped
  at different times (the largest, the bare-acts dump, in January 2024). Amendments made after a source's snapshot
  and before this mechanism existed are not in the base unless the Act was replaced since. The register marks
  repealed Acts; it does not list every amended section.
- India Code is detected and read through its REST API. The site was migrated in 2026 and its metadata is uneven
  (some Acts are listed without section text and are picked up later; enactment dates in the metadata can differ
  from the Act's preamble). The adapter takes the commencement date only from section 1's footnote and leaves it
  blank otherwise, for the approver to fill in.
- Amendments to existing sections are not watched for automatically. An Act is re-synchronised with India Code on
  request (`sync-act`), one Act at a time, or a single amendment is entered through the inbox from the Gazette.
  Checking every one of the 1,031 Acts on a schedule would be about a thousand requests a pass and is not built.
- `sync-act` replaces an Act's text with the consolidated official text; it does not say which amending Act changed
  which section or when. The archived wording shows what changed, not why.
- Only the Supreme Court's reported judgments are followed. The High Court open-data bucket is refreshed daily and
  holds millions of mostly short orders; following it needs a selection rule per court and is not built.
- The fine-tuned encoder was trained once, on the first corpus. Updates are embedded with it as it is; retraining
  belongs to the half-yearly rebuild.
- The register of repealed law covers the Acts in the corpus that were checked against a source (see the file);
  an Act absent from it is not thereby certified to be in force.
- The hosted copies (Streamlit Cloud, the Hugging Face assets) serve the base corpus. A generation lives on the
  machine that ran the update until it is published with the assets.
