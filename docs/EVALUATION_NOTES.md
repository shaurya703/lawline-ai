# Evaluation notes: evidence behind the published numbers

The published numbers do not change. This file adds the evidence around them: confidence intervals, baselines,
dataset facts and served latency. It also gives exact wording where the report, deck, paper or app say more than the
evidence supports. Every figure below comes from a file in the repository. To regenerate them:

```
python -m lawline.eval.significance                          # outputs/results/extras/significance.{json,md}
python -m lawline.eval.baselines                             # outputs/results/extras/ipc_baselines.json, claim_facts.json (about 8 min)
python -m lawline.eval.significance --latency http://localhost:8000   # outputs/results/extras/latency_live.json
python outputs/results/extras/served_vs_evaluated.py         # outputs/results/extras/served_vs_evaluated.json (needs the API)
```

None of these loads an index or a model. Report paths below are relative to `~/Documents/LawLine-Phase3/`:
`report-source/content_*.py` (report), `deck-source/build_deck.py` (deck) and `ieee-source/lawline_ieee.tex` (paper).
Line numbers are as of 6 December 2026.

Abbreviations: v1 is the first corpus (42,868 documents), v2 the expanded one (53,746). "ft" means the fine-tuned
encoder. Intervals are 95 % percentile intervals from 10,000 task-stratified bootstrap resamples, seed 13.

---

## 1. Fact-pattern queries are scored over statutes; unscoped long queries in the application return provisions and judgments alternately (finding 5)

**What is true.** Every IPC-Facts gold query has `meta.doc_types = ["statute"]` (`lawline/eval/gold.py:64`), and
`lawline/eval/run_ablation.py:46-57` restricts FAISS, BM25 and the graph to statutes for those queries. So every
published IPC-Facts row is scored over statutes only. In the application the scope is the user's choice. A narrative
of more than 100 words sent with the Statutes scope (as the benchmark sends it) returns provisions only: on 10 sampled
IPC narratives the served top 5 matched the evaluated top 5 on 9 of 10 (`extras/served_vs_evaluated.json`). Sent
with no scope, the narrative route (`lawline/retrieval/hybrid.py`, `retrieve`) ranks provisions and judgments
separately and returns them alternately, a provision first, because a long narrative may be a fact pattern or the
facts of a reported case: eight benchmark case-retrieval queries are longer than 100 words, and a statutes-only
default (tried on 6 December and withdrawn the same day) made the served system miss seven judgments it had found.
The whole benchmark sent through the live system after that correction scores macro Recall@5 0.695 on the updated
corpus (`extras/served_metrics.json`).

**Sentence to add** (report Section 8.9 after content_b.py:308; paper Section III after the routing sentence in :212;
Methodology.tsx:45 after "case-level split for the IPC fact patterns."):

> Fact-pattern queries are scored over statutes, because their target is the section that was applied; the
> benchmark sends them with that scope. In the application a narrative of more than 100 words with no scope chosen
> returns provisions and judgments alternately, and choosing the Statutes scope reproduces the benchmark setting.

**If asked.** "IPC-Facts asks which section applies, so its answers are statutes. The scope is part of the task
definition in gold.py. In the application a pasted fact pattern with no scope returns provisions and similar
judgments alternately, and with the Statutes scope it returns provisions only, as in the evaluation."

## 2. Closed-set baselines for IPC-Facts (finding 6)

**What is true** (`outputs/results/extras/ipc_baselines.json`, 500 gold queries, Recall@k defined as in `metrics.py`):

| System | R@1 | R@5 | R@10 |
|---|---|---|---|
| Frequency prior (always 302, 498A, 323, 307, 379, ...) | 0.107 | 0.370 | 0.539 |
| TF-IDF (1-2 grams) + logistic regression, 12,000 training facts | 0.356 | 0.677 | 0.788 |
| Dense, base encoder (saved run, statutes only) | 0.000 | 0.000 | 0.000 |
| Dense, fine-tuned encoder (saved run, statutes only) | 0.163 | 0.315 | 0.429 |

Label set: 235 sections occur as training labels, the gold set uses 111 distinct sections (2.58 per query), and 430 of
the 500 narratives (86 %) are bail, anticipatory-bail or apprehended-arrest orders (pattern `\bbail\b|anticipatory|apprehend`).

The unseen slice is small. Only 10 of the 111 gold sections never appear among the 12,000 training labels (IPC 122,
162, 187, 287, 312, 415, 463, 486, 495, 499). They occur in 11 queries, and no query has only unseen sections. On
those 11 (query, section) pairs, the prior and the classifier score 0 by construction. The fine-tuned dense retriever
finds 1 in the top 5 (R@5 0.091) and 2 in the top 10. Against the encoder's own training data (the 7,000 IPC pairs in
the triplet file), 16 sections are unseen (18 pairs): dense R@5 0.056, classifier 0.

**What it implies.** On this task a bag-of-words classifier beats the fine-tuned retriever by a wide margin, and the
frequency prior also beats it at R@5. The task is close to closed-set classification over a skewed label set. The
retriever's advantage is structural: it ranks 39,383 provisions of 1,031 Acts and can return a section or Act that
never appeared in training. On this benchmark that advantage is real but tiny (1 of 11 unseen pairs).

**Replacement sentences.**
- Paper :27 (abstract). Current: "Fine-tuning a 33M-parameter encoder for one epoch on a laptop lifts
  fact-pattern-to-section retrieval from 0.000 to 0.315." Replace with: "Fine-tuning a 33M-parameter encoder for one
  epoch on a laptop lifts open-domain fact-pattern-to-section retrieval from 0.000 to 0.315; a closed-set TF-IDF
  classifier over the 235 sections seen in training reaches 0.677 on the same queries, but cannot return a section it
  was not trained on."
- Report content_c.py:405-409 (after "...(Recall@10 0.413)."), add: "Two closed-set baselines put this in context: always
  answering the five most frequent training sections gives Recall@5 0.370, and TF-IDF with logistic regression trained
  on the 12,000 training facts gives 0.677 (Recall@1 0.356). Both choose among the 235 sections seen in training; the
  retriever ranks all provisions in the corpus."
- Add both baselines as new rows under the fine-tuning table (report and paper). The frozen rows stay.

**If asked.** "Yes, a classifier does better on this benchmark: 0.677 against 0.315. It is a 235-way closed-set
model, and 86 % of the test narratives are bail orders with a skewed label set. The retriever answers over every
provision of 1,031 Acts with no fixed label list, which is what a legal assistant needs. On the 10 gold sections
never seen in training the classifier scores 0 by construction. The retriever finds 1 of 11, so I do not claim
much there. A classifier vote added to the narrative route is the obvious next step."

## 3. "Sections the model never saw" holds for BNS-QA only (finding 24)

**What is true** (`extras/claim_facts.json` → `train_gold_overlap`):

| Task | Distinct gold docs | Also training positives | Queries with a seen answer | Split |
|---|---|---|---|---|
| BNS-QA | 105 | 0 | 0 of 600 | by section |
| IPC-Facts | 111 | 101 | 500 of 500 (489 with all answers seen) | by case |
| Const-QA | 113 | 43 | 60 of 124 | random; 16 near-duplicate questions (Jaccard ≥ 0.7), 1 exact |
| SC-Case | 586 | 0 | 0 of 586 | no training data |

The 36 BNS questions with a near-duplicate in training (2 exact) have different target sections, because the split
is by section. They are generic phrasings, not leakage.

**Replacement sentences.**
- Report content_c.py:405-406. Current: "The gains are on sections and cases that the model never saw: BNS-QA rises
  from 0.410 to 0.680, Const-QA from 0.790 to 0.899, and IPC-Facts from 0.000 to 0.325 (Recall@10 0.413)." Replace
  with: "BNS-QA, whose test sections never occur in training, rises from 0.410 to 0.680; IPC-Facts, evaluated on
  held-out cases whose sections were seen in training, rises from 0.000 to 0.325 (Recall@10 0.413); Const-QA, a random
  split in which 43 of the 113 test articles were also training targets, rises from 0.790 to 0.899." (These are v1
  numbers, which is correct for that v1 table. The paper and README use v2: IPC 0.315, BNS 0.653. That is why 0.325
  and 0.315 both appear.)
- README results block and its generator `lawline/eval/export_facts.py` (done on 6 December 2026). Was: "... and BNS-QA from 0.29 to 0.65 on
  unseen sections." Replace with: "Fine-tuning lifts IPC fact-pattern→section retrieval from 0.00 to 0.315 R@5 on
  held-out cases, and BNS-QA from 0.29 to 0.65 on held-out sections."
- frontend/src/pages/Landing.tsx:19. Replace ", on sections the model never saw." with "; the BNS test sections were
  held out of training, the IPC test cases were held out but their sections were not."
- frontend/src/pages/Analytics.tsx:131. Replace ", on sections held out of training." with ". BNS test sections were
  held out of training; IPC test cases were held out, their sections were not."
- Report content_a.py:71 and paper :27/:39 ("leakage-controlled splits", "documented leakage controls"): change to
  "splits by section (BNS-QA) and by case (IPC-Facts); Const-QA is a random split".

**If asked.** "Only BNS-QA is split by section. IPC-Facts is split by case: the test narratives are new, but 101 of
their 111 sections were training labels. The paper says 'held-out cases' there, and the report sentence is being
corrected to match."

## 4. RQ1: what fusion and the graph contribute, with intervals (finding 12)

**What is true** (`extras/significance.md`, paired, macro R@5, A minus B):

| Comparison | Difference [95 % CI] | Significant |
|---|---|---|
| v2 base: hybrid (3) vs dense only | +0.108 [+0.088, +0.128] | yes |
| v2 base: hybrid (3) vs BM25 only | +0.053 [+0.033, +0.072] | yes |
| v2 base: adding the graph | +0.039 [+0.027, +0.051] | yes |
| v2 ft: hybrid (3) vs dense only | +0.027 [+0.010, +0.045] | yes (but IPC −0.124) |
| v2 ft: adding the graph | −0.004 [−0.013, +0.007] | no |
| v1 ft: hybrid (3) vs dense only (0.700 vs 0.709) | −0.008 [−0.022, +0.006] | no |
| v1 ft: adding the graph (0.700 vs 0.706) | −0.006 [−0.014, +0.004] | no |
| v2 ft: routed (0.694) vs dense only (0.648) | +0.046 [+0.029, +0.064] | yes |

The v1 base-encoder rows (0.559 → 0.610 → 0.625) cannot be bootstrapped because no v1 base runs were saved. The v2 base
rows show the same pattern.

**Replacement sentences.**
- Report content_c.py:665-667 (RQ1). Current: "Each retriever contributes. Fusion of dense and lexical retrieval beats
  either alone, the graph adds a further gain on statute questions and is the only component that bridges vocabulary
  gaps, and macro Recall@5 rises from 0.559 for BM25 to 0.625 for the reranked hybrid with the base encoder." Replace
  with: "With the base encoder each retriever contributes: macro Recall@5 rises from 0.559 for BM25 to 0.610 for the
  three-way hybrid and 0.625 with reranking, and on the second corpus the graph adds a significant 3.9 points. With the
  fine-tuned encoder, dense retrieval alone is as good as the hybrid (0.709 against 0.700 on the first corpus, a
  difference within noise) and the graph is neutral on the macro score; its value is in vocabulary-gap questions and
  the old-to-new code mapping, which the benchmark hardly contains. The routed system is 4.6 points above dense-only
  retrieval on the second corpus (95 % CI 2.9 to 6.4)."
- Report content_c.py:624 (Discussion row). Change the Obtained cell to "With the base encoder, yes (0.610 against 0.559
  and 0.541); with the fine-tuned encoder, no: dense alone 0.709 against 0.700" and the Comment to "Partial; fusion
  matters for questions (SC-Case 0.775 to 0.935 on v2), not for the macro score".

**If asked, "why not dense only?"** "On the shipped v2 configuration the routed system beats dense-only by 4.6 points
(CI 2.9 to 6.4), almost all of it on SC-Case, where BM25 fusion adds 15 points. The graph adds nothing measurable to
the macro score with the fine-tuned encoder. It stays because it is the only component that maps 'anticipatory bail' to
s. 438 CrPC and s. 482 BNSS, and the old codes to the new ones."

## 5. Composite figures: "0.706 without re-ranker" and the "balanced pool" (findings 13, 44)

**What is true** (`extras/significance.json` → `composites`):
- No saved metrics.csv has a "routed without re-ranker" row. Composed per query from
  `outputs/results/ablation_ft/runs.json` (narratives over 100 words take `faiss`, the rest take `faiss+bm25+kg`), it is
  **0.7055**. That is exactly how the published routed row (0.6939) is built from the same file
  (`lawline/eval/postprocess.py`), so it is as much a measurement as 0.694. Recombining per-task rows instead gives
  0.7061. Both round to 0.706.
- The difference is not significant on R@5: routed with minus without re-ranker = −0.012 [−0.026, +0.003], p = 0.12. It
  is significant on R@1 (−0.041 [−0.065, −0.017]) and nDCG@10 (−0.023 [−0.036, −0.010]). The re-ranker lowers
  precision at the top, so "no significant loss" is true only for R@5.
- Balanced pool: `outputs/results/experiments/balanced_ft/metrics.csv` holds only the unrouted rows 0.6245 (15 per type)
  and 0.6181 (30 per type). That file is the source of the paper's 0.624 and 0.618. The report and deck figures 0.695
  and 0.689 are task-wise recombinations (balanced row for BNS, Const and SC; routed row for IPC): 0.6957 and 0.6893.
  No runs.json was saved, so they cannot be composed per query.

**Replacement sentences.**
- Report content_c.py:568-570. Current: "...would score about 0.706 macro Recall@5 against 0.694. This was measured and
  is not the shipped configuration, which keeps the reranker; changing the default is left as future work." Replace
  with: "...scores 0.706 macro Recall@5 against 0.694, composed per query from the saved runs in the same way as the
  routed row. The difference is not significant for Recall@5 (95 % CI −2.6 to +0.3 points) but the reranker does lower
  Recall@1 and nDCG@10; the shipped configuration keeps it, and changing the default is left as future work."
- Report content_c.py:561-562. Current: "With 15 candidates of each type the routed system scores 0.695 against 0.694,
  and with 30 of each 0.689." Replace with: "Combining the per-task results of that run with the routed IPC-Facts
  result gives about 0.695 with 15 candidates of each type and 0.689 with 30, against 0.694 (the unrouted runs score
  0.624 and 0.618 against 0.623)."
- Paper :212. Current: "Combining the per-task rows of Table~\ref{tab:pertask}, routing without the cross-encoder would
  score about 0.706; we report this as an estimate, not a measured run, and keep the cross-encoder in the released
  system." Replace with: "Composed per query from the same saved runs as the routed row, routing without the
  cross-encoder scores 0.706; the difference in R@5 is not significant (95\% CI $-0.026$ to $+0.003$), although the
  cross-encoder lowers R@1 and nDCG@10, and the released system keeps it."
- Deck :611 cell "about 0.706" becomes "0.706"; :623 "would score about 0.706 against 0.694" becomes "scores 0.706
  against 0.694 (difference within noise)"; :619 "moves Recall@5 from 0.694 to 0.695 (30 of each: 0.689)" becomes "gives
  about 0.695 (30 of each: 0.689), combined task by task"; :626 and :726 "measured, not shipped" becomes "composed from
  the saved runs, not shipped".
- Report content_c.py:703: "would score about 0.706" becomes "scores 0.706 (not significantly different in Recall@5)".

**If asked, "why ship a component that lowers recall?"** "On Recall@5 the loss is 1.2 points and not significant. On
Recall@1 and nDCG the reranker does cost 2 to 4 points on v2, so the honest position is that the generic reranker no
longer earns its place on the expanded corpus. Taking questions off it is the first item of future work. I kept it
because it was the evaluated configuration and the answer evaluation was run with it."

## 6. Significance of the headline results (finding 43)

**What is true** (`extras/significance.md`):
- Shipped routed system, v2: macro R@5 **0.694 [0.675, 0.713]**, R@1 0.490, nDCG@10 0.637. Micro (per query) R@5 0.662.
- Significant: routed vs dense-only +0.046, vs BM25 +0.167, vs unrouted hybrid with reranker +0.071 (the routing gain),
  fine-tuned vs base routed +0.100 [+0.089, +0.111], fine-tuned vs base dense +0.175.
- Not significant: the graph with the fine-tuned encoder; the reranker in the routed system on R@5; hybrid vs dense on v1.
- Not computable: the v1 headline 0.725 and v1 reranked rows. Only metrics.csv was kept for v1
  (`outputs/results/v1/ablation_ft`). The v1 non-reranked rows are recomputed from `ablation_ft_legalce/runs.json`,
  whose non-reranked runs match the published v1 rows exactly (v1 dense 0.709 [0.689, 0.727]).
- Caveat: BNS-QA has 600 queries but only 105 sections (about 6 per section), so a per-query bootstrap is slightly
  optimistic for that task. Const-QA has 124 queries, so its intervals are wide (dense 0.848 [0.786, 0.903]).

**Sentence to add** (report Chapter 10 under the v2 table; paper Section V):

> 95 % bootstrap intervals (10,000 task-stratified resamples): routed system 0.694 [0.675, 0.713]; its gains over
> dense-only (+0.046), BM25 (+0.167) and the base-encoder pipeline (+0.100) are significant, while the graph's
> contribution with the fine-tuned encoder and the re-ranker's effect on Recall@5 are not.

## 7. Bar Exam and judged answers (findings 14, 45, 53)

**What is true.**
- AIBE (`outputs/results/answer_eval/aibe.csv`, n = 150): closed-book 97, with retrieval 102. Both right 93, both wrong
  44, retrieval fixed 9, broke 4. **Exact McNemar p = 0.267.** Wilson intervals 56.7-71.9 % and 60.2-74.9 %.
- Judged sample (`grounded.csv`): 30 questions sent, 24 scored (6 failed on rate limits), 20 BNS and 4 Constitution.
  Fully correct 16 vs 13 (discordant 6 vs 3, McNemar p = 0.51). Mean correctness 1.54 vs 1.46.
- The judge prompt (`lawline/eval/answer_eval.py:22-28`) shows the two answers in a fixed order and labels them
  closed-book and with context, so the judge is not blinded. Faithfulness is judged against the passages for the
  grounded answer and against the reference for the closed-book answer, so 2.00 vs 1.54 compares two different
  standards. Generator gemini-3.5-flash-lite, judge gemini-3.1-flash-lite (same vendor). Run on v1, through
  `engine.ask` with the strict SYSTEM_PROMPT, not the Counsel chat prompt.

**Replacement sentences.**
- Report content_front.py:37-39 (abstract). Current: "Grounding raises All India Bar Examination accuracy from 64.7% to
  68.0% and judged faithfulness to 2.0 out of 2, with no fabricated citations." Replace with: "Grounding raises All
  India Bar Examination accuracy from 64.7% to 68.0% (150 questions; not statistically significant, McNemar p = 0.27),
  and in a 24-answer judged sample every grounded answer was supported by its passages, with no fabricated citations."
- Report content_c.py:670-671 (RQ3). Current: "**RQ3.** Grounding improves answers. Accuracy ... from 1.54 to 2.00, with no
  fabricated citation." Replace with: "**RQ3.** Grounding makes answers traceable; its effect on accuracy is small. Bar
  Exam accuracy rises from 64.7% to 68.0%, 9 questions fixed and 4 broken, which is not significant (McNemar p = 0.27).
  In a judged sample of 24 answers, the grounded answer cited the gold provision in 75% of cases and no answer cited a
  passage that did not exist. Faithfulness is judged against the passages for grounded answers and against the
  reference for closed-book answers, so 2.00 and 1.54 are not directly comparable."
- Report content_c.py:629 (Discussion row): Comment "As expected; small judged sample" becomes "Direction as expected;
  not significant (p = 0.27); judged sample n = 24".
- Report content_a.py:341 (NFR3): "0% fabricated; faithfulness 2.0 of 2" becomes "0% fabricated in a 24-answer judged
  sample (v1, LLM judge)".
- Deck :98 caption becomes "Judged faithfulness, no invented citations (n = 24, LLM judge, v1)"; :567 "takes judged
  faithfulness to full marks" becomes "(9 questions fixed, 4 broken; not significant, p = 0.27); in 24 judged answers
  none cited a missing passage"; :719 "(faithfulness 2.0 / 2)" becomes "(24 judged answers, gold provision cited in 75 %)".
- Paper :44 and Methodology.tsx:45 and Analytics.tsx:162: "an independent judge model" becomes "a different Gemini
  model as judge (not blinded to condition)".
- README.md:94. Current: "Grounding raises AIBE accuracy from 64.7 % to 68.0 % (n = 150) and judged faithfulness to
  2.0/2 with 75 % of answers citing the gold provision (measured on v1, not re-run on v2)." Replace with: "Grounding
  raises AIBE accuracy from 64.7 % to 68.0 % (n = 150; McNemar p = 0.27, not significant). In a judged sample of 24
  answers (v1, LLM judge), grounded answers were fully faithful to their passages and 75 % cited the gold provision."

**If asked.** "No, 3.3 points on 150 questions is not significant: 9 fixed, 4 broken, p = 0.27. What retrieval
measurably adds is traceability. Three quarters of judged answers cite the gold provision, and none cites a passage
that does not exist. The judged sample is 24 answers, graded by a different Gemini model that was not blinded, on the
first corpus. I present it as indicative only."

## 8. Routing threshold against the benchmark's own lengths (finding 33)

**What is true** (`extras/claim_facts.json` → `lengths`, words counted with `str.split()` as the router does):

| Task | Min | p5 | Median | p95 | Max | > 40 words | > 100 words (narrative route) |
|---|---|---|---|---|---|---|---|
| BNS-QA | 7 | 9 | 18 | 40 | 59 | 29 | 0 |
| Const-QA | 5 | 8 | 14 | 22 | 32 | 0 | 0 |
| IPC-Facts | 62 | 115 | 206.5 | 305 | 322 | 500 | 487 (13 take the question route) |
| SC-Case | 40 | 57 | 73 | 94 | 116 | 584 | 8 |

So the 40-word graph slot never applies to SC-Case and misses 29 BNS questions. The published routed numbers already
include the 13 IPC and 8 SC queries that land on the other side of the threshold.

**Replacement sentences.**
- Report content_b.py:306-307. Current: "The two kinds of query separate cleanly by length. Questions in the benchmark have
  at most 40 words, and fact narratives have at least 115 words at the fifth percentile." Replace with: "The two kinds
  of query differ sharply in length. Benchmark questions have a 95th percentile of 40 words and a maximum of 59; fact
  narratives have a fifth percentile of 115 words. Thirteen of the 500 narratives have 100 words or fewer and 8 of the
  586 case summaries have more, and the routed results include these cases."
- Paper :212. Current: "Because query types separate cleanly by length (questions are at most 40 words, fact
  narratives at least 115 words at the 5th percentile)," Replace with: "Because query types differ sharply in length
  (questions: 95th percentile 40 words, maximum 59; fact narratives: 5th percentile 115 words; 21 of 1,810 queries fall
  on the other side of the 100-word threshold, and the results include them),".
- docs/REPORT_PHASE3_CHAPTERS.md:91: same correction.

## 9. Served latency (finding 46)

**What is true** (`extras/latency_live.json`, 6 December 2026, 60 `POST /retrieve` calls with `use_llm: false` on the
running API: 57 BNS and Constitution questions and 3 IPC narratives. The first call is warm-up and excluded. Load
average about 2-4 on 10 cores.)

| Stage (question route, n = 56) | Median | p95 |
|---|---|---|
| Query embedding | 6.0 ms | 6.8 ms |
| FAISS | 4.4 ms | 4.7 ms |
| BM25 | 4.4 ms | 9.3 ms |
| Graph | 0.4 ms | 2.1 ms |
| Re-ranking 30 candidates | 117.9 ms | 163.0 ms |
| End to end, client wall time | 139.9 ms | 182.0 ms |

Narrative route (n = 3, no BM25, graph or reranker): median 21 ms end to end. The warm-up call took 357 ms (embedding
114 ms).

**How this differs from the offline figures** (`outputs/results/ablation_ft/latency.json`, used in the report and
paper). The offline numbers are per stage, timed inside the batch ablation. They exclude HTTP and JSON serialisation,
passage assembly and status metadata, fusion and the graph slot, and the first-request warm-up. BM25 and graph times
come from the cached first pass. Re-ranking is reported per pair (4.87 ms median), and the "about 0.15 s" is that
figure times 30, not a measured call. The live end-to-end median (0.14 s) agrees with the paper's "about 15 ms of
retrieval and about 0.15 s of re-ranking". `answer_eval/summary.json` records `mean_retrieval_ms` 2,975. That was v1,
before BM25 moved to an inverted index (BM25 median then 731 ms, content_c.py:491) and while the graph still
compiled its patterns per query, inside a rate-limited answer loop. The file does not record the exact cause.

**Replacement sentences.**
- Deck :562: "Retrieval, one live question | about 0.15 s | not measured" becomes "Retrieval, one live question (56 calls)
  | 0.14 s | 0.18 s".
- Report content_c.py:592-594: "(0.13 to 0.17 s over five questions once the service has answered a first request)"
  becomes "(median 0.14 s, 95th percentile 0.18 s over 56 questions after one warm-up request; narratives, which skip
  the reranker, 0.02 s)".
- Paper :230, after "dominates.", add: "Measured end to end over HTTP on the running service, a question takes a median
  of 0.14~s (95th percentile 0.18~s) after one warm-up request."

**If asked.** "Stage timings were measured in batch. End to end on the live service, a question takes 0.14 s median
and 0.18 s at p95, almost all of it in the cross-encoder. The first request after start-up is slower, so the demo is
warmed with a few queries. The 3 s in the answer-evaluation file is from the first corpus, before BM25 moved to an
inverted index."

## 10. Training reproducibility (finding 66)

**What is true.** `outputs/train.log` shows `train examples: 13016`, `trainable params: 10.8M / 33.4M` and 813 steps
in 1,971 s. It shows no "mined hard negatives" or "task mix" line, so the run used `--from-prepared` with the existing
`data/processed/train_triplets.parquet`. 813 = 13,016 // 16 steps for one epoch, which confirms batch 16 and 1 epoch.
10.8M trainable parameters matches freezing the embeddings and 6 of 12 layers. The learning rate (5e-5), sequence length
(128) and device (cpu) come from `train_meta.json`, which says it was reconstructed from the log. The log itself does
not print them, so they cannot be confirmed from it. The bare command `python -m lawline.training.train_biencoder`
(which the README gave until 6 December 2026) uses the defaults in `train_biencoder.py:65-74`: epochs 2, batch 32, lr 3e-5, seq-len 256,
freeze-layers 0. It also re-mines negatives against today's `faiss_base`, which is the v2 index, not the v1 index the
shipped triplets were mined from. **The documented command does not reproduce the shipped encoder.**

The command that matches the shipped run:

```
python -m lawline.training.train_biencoder --from-prepared --epochs 1 --batch 16 --lr 5e-5 --seq-len 128 --freeze-layers 6 --device cpu
```

Even this reproduces the settings, not the weights bit for bit: CPU thread scheduling makes the result nondeterministic.

The README (Quick start) now gives this command. The defaults in train_biencoder.py were left alone, because changing
them would change what the bare command does for anyone who already uses it.

## 11. Hard negatives (finding 42)

**What is true** (`extras/claim_facts.json` → `hard_negatives`; 12,936 of 13,016 negatives matched to a document
by text hash, the rest typed by their header):

| Anchors | n | Negative is a judgment | From the Hanno training cases (`case::hc::`) | Negative contains the anchor's first 120 characters |
|---|---|---|---|---|
| Fact narratives (> 100 words) | 6,849 | 6,848 | 6,844 | 1,345 (19.6 %); 1,148 with a stricter 200-character normalised match |
| Questions | 6,167 | 1,582 (25.7 %) | 809 | 7 |

The mining (`train_biencoder.py:49-54`) keeps the first FAISS hit whose document differs from the positive, with no
document-type or self-match check. The 6,000 Hanno training cases are in the corpus, so for about one narrative in five
the "wrong" document is the narrative's own judgment.

**What it implies.** For fact patterns, the encoder learned to push a narrative away from case law, and in a fifth of
cases away from its own text. This plausibly explains part of the SC-Case dense regression (v2 0.862 to 0.775,
fine-tuned vs base −0.087 [−0.116, −0.058]). The cause has not been demonstrated: no retraining was run.

**Limitation sentence** (report Limitations list after content_c.py:640; paper Section VI):

> Hard negatives were not filtered by document type or for self-matches: almost every negative for a fact narrative
> is a judgment, and 20 % are the narrative's own source judgment; this is a likely contributor to the SC-Case
> regression of the fine-tuned encoder and is untested.

## 12. Macro against micro, and the IPC task's shape (finding 79)

**What is true.** Micro (per-query) R@5 of the routed system is 0.662 against macro 0.694 (`extras/significance.md`).
BM25 alone scores 0.983 on SC-Case. 430 of 500 IPC narratives are bail-type orders. Masking: 497 of 500 narratives
carry the mask token. 8 name one of their own gold sections after "section", "s." or "u/s", and 11 contain a gold number
as a bare token (some of which may be dates or case numbers) (`extras/claim_facts.json` → `ipc_masking`).

**Replacement.** Report content_b.py:338: "section numbers masked" becomes "section numbers masked (8 of 500 still name
a gold section)". Add to the results paragraph: "Averaged per query instead of per task, Recall@5 is 0.662."

**If asked.** "IPC-Facts measures statute identification from High Court bail and appeal narratives, mostly Patna. It
does not measure general fact patterns. I show the per-task table first for that reason."

## 13. Served against evaluated system, and the graph slot (finding 81)

**What is true** (`extras/served_vs_evaluated.json`, 50 seeded gold queries on the running API): BNS (20) and
Constitution (20) served R@5 equals the evaluated R@5 on every query (0.35 and 0.825 both ways). The graph slot fired
on 5 BNS questions without changing any query's recall. The top-5 document sets matched exactly on 8 of 20 in each
task (mean overlap 4 of 5). Part of the difference is that the service returns 5 passages, which may share a
document, while the evaluation counts 5 distinct documents. The service also now carries the update overlay
(gen-0001). IPC (10): 9 of 10 identical, one recall difference (served 0.37 against 0.39 evaluated). The graph slot
has not been re-measured on v2 from saved runs: the runs keep document lists, not graph scores.

**If asked.** "For questions, served and evaluated recall agreed on all 40 spot-checked queries. The slot changes at
most the fifth passage. It was neutral on v1 (0.725 to 0.724), and on v2 it fired on 5 of 20 BNS questions without
changing recall."

## 14. Count drift (finding 88)

Facts from the repository:
- Report Table 8.1 (content_b.py:254-261): the rows sum to **42,778** but the total says 42,776. With 442 IPC sections
  (the count with operative text, `docs/DATA_SOURCES.md:9`) the rows sum to 42,776. `outputs/results/v1/corpus_stats.json`
  records 42,868 documents and 36,272 statutes. That implies 534 IPC sections, although its own `ipc` field says 536.
  The abstract (content_front.py:38) says 42,868. The deck (:538) says 42,776. Which count the v1 evaluation ran on is
  not recorded in the v1 meta files. The lead should choose one count and footnote the other: "442 IPC sections with
  operative text; 92 general-part sections were added later, giving 534".
- Chunk-sweep sub-corpus: `outputs/results/chunk_sweep_meta.json` has 3,195 documents. Report content_c.py:446 says
  3,500; the paper says 3,195. Use 3,195.
- BM25 before the inverted index: report content_c.py:148 and :500 and deck :122 say 372 ms; paper :100 says about
  340 ms. Use one figure.
- `docs/REPORT_PHASE3_CHAPTERS.md:3` says "v2: 54,072 documents"; `data/processed/corpus_stats.json` has 53,746.
- `docs/TESTING_AND_VV.md:46` says 22 routes; report and deck say 23. Not re-counted here.

## 15. Related benchmarks the panel will know (finding 89)

Checked on the web on 6 December 2026:
- **AILA 2019** (FIRE 2019, Kolkata) had a precedent task and a statute task. The statute task ranks 197 statutes
  (sections of Indian Acts) for 50 queries (10 train, 40 test). Data: zenodo.org/records/4063986; overview arXiv 2105.11347.
  AILA 2020 also ran at FIRE; its details were not re-checked here.
- **IL-TUR** (Joshi et al., ACL 2024, pages 11460-11499) is an eight-task benchmark for Indian legal text understanding.
  The repository records it as gated and CC BY-NC-SA (`docs/DATA_SOURCES.md:143`).
- **ILSI / LeSICiN** (Paul, Goyal and Ghosh, AAAI 2022) is about 66K Indian case documents labelled with IPC sections,
  covering 100 IPC sections. The Hanno-Labs dataset card says only that its narratives are "drawn from Indian High Court
  judgments" (the preview rows are from the Patna High Court) and does not mention ILSI. **Whether IPC-Facts derives
  from ILSI could not be confirmed**, so do not claim it either way.

**Sentence to add** (report literature review, before content_a.py:119; paper related work):

> FIRE's AILA track (2019) evaluated statute retrieval for Indian law over 197 IPC-era sections with 50 queries, ILSI
> (AAAI 2022) frames IPC section identification from case facts as classification over 100 sections, and IL-TUR (ACL
> 2024) collects eight Indian legal tasks under a non-commercial licence. None covers both the repealed and the 2023
> criminal codes, which is the gap this benchmark addresses.

Replace content_a.py:119 "No public benchmark covered Indian statute retrieval across the old and new codes" with "No
public benchmark covered Indian statute retrieval across both the old and the new criminal codes (AILA and ILSI
predate the 2023 codes; IL-TUR is non-commercial)".

## 16. Reproducing the answer-quality figures (added 7 December 2026)

The answer-quality figures (`outputs/results/answer_eval`) were measured before 6 December 2026 with the prompt as it
then was. Since then the strict prompt has a sixth rule (say when a cited provision is not in force), every passage
from a repealed Act carries a "NOT IN FORCE" note in the context, and a year after the current one is no longer
printed in a citation. A rerun of `lawline.eval.answer_eval` with the current code therefore measures the current
prompt and cannot reproduce the saved figures exactly. They remain what they were: measurements of the first corpus
with the earlier prompt, labelled as such wherever they are shown. The bar-exam comparison in
`extras/llm_comparison.json` is a new measurement with the current code on the served corpus.
