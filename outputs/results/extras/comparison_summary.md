# New measurements, December 2026

Every figure below was produced by a command in this repository from the frozen evaluation data. Nothing here replaces the
published benchmark figures (README, Results); these sit beside them and each is labelled with what it measures.

## 1. The benchmark through the live system

`python -m lawline.eval.served_metrics`: all 1,810 queries sent to the running API's `/retrieve`, scored on the ten passages it returns.
The published figure (macro Recall@5 0.694) is computed offline from ranked lists of thirty candidates; this is what a user of the deployed system gets.

| Corpus served | Documents | Recall@1 | Recall@5 | Recall@10 | MRR@10 | BNS-QA R@5 | Constitution-QA R@5 | IPC facts R@5 | SC cases R@5 |
|---|---|---|---|---|---|---|---|---|---|
| Base corpus v2 | 53,746 | 0.487 | 0.694 | 0.749 | 0.622 | 0.647 | 0.888 | 0.314 | 0.925 |
| Base + updates of 6 and 7 December 2026 (582 judgments, 839 new provisions, 169 corrected) | 55,167 | 0.482 | 0.695 | 0.747 | 0.618 | 0.653 | 0.888 | 0.314 | 0.923 |

Median response time of `/retrieve` in that run: BNS-QA 129 ms, Constitution-QA 143 ms, IPC facts 14 ms, SC cases 173 ms.

## 2. Other embedding models on the same benchmark

`python -m lawline.eval.compare_encoders`: each model embeds the same 204,426 chunks and answers the same 1,810 queries by dense retrieval alone,
scored as the dense rows of the published ablation are. The harness first replays the project's two encoders from their saved indices and reproduces the published dense rows exactly.

| Encoder | What it is | BNS-QA | Constitution-QA | IPC facts | SC cases | Macro R@5 | Macro R@1 |
|---|---|---|---|---|---|---|---|
| LawLine fine-tuned encoder | the project's fine-tuned bge-small (33 M parameters) | 0.653 | 0.848 | 0.315 | 0.775 | 0.648 | 0.421 |
| bge-base-en-v1.5 | general-purpose retrieval, 109 M parameters | 0.453 | 0.741 | 0.002 | 0.853 | 0.512 | 0.389 |
| e5-small-v2 | general-purpose retrieval, 33 M parameters | 0.395 | 0.775 | 0.000 | 0.867 | 0.509 | 0.356 |
| bge-small-en-v1.5, off the shelf | bge-small off the shelf (33 M parameters), the encoder the project started from | 0.293 | 0.734 | 0.000 | 0.862 | 0.472 | 0.358 |
| all-MiniLM-L6-v2 | general-purpose, 22 M parameters | 0.130 | 0.503 | 0.000 | 0.792 | 0.356 | 0.225 |
| InLegalBERT | BERT pre-trained on Indian legal text, 110 M parameters, mean-pooled (not trained for retrieval) | 0.050 | 0.185 | 0.000 | 0.413 | 0.162 | 0.088 |

These are single retrievers. The full LawLine system (fine-tuned dense + BM25 + knowledge graph, fused, re-ranked, routed) scores 0.694 offline.

## 3. General-purpose models answering from memory

`python -m lawline.eval.compare_llms`: each model is asked, with no documents, to name the provisions that answer a question (up to five, Act and section),
on fixed samples of the benchmark (BNS-QA 100, Constitution-QA 100, IPC fact patterns 60), and to answer 150 bar-examination questions.
LawLine's row is its saved benchmark run on the same questions. A model stopped by its free daily quota answered fewer questions; the number it answered is given, and the last
columns give LawLine's score on exactly those questions.

| System | BNS: right provision first | BNS: in five | Constitution: first | Constitution: in five | IPC facts: recall@5 | Named provisions that do not exist | Bar exam |
|---|---|---|---|---|---|---|---|
| LawLine (retrieval, saved benchmark run) | 0.420 | 0.710 | 0.740 | 0.930 | 0.318 | none (it returns stored text) | n/a |
| gemini 2.5 flash | 0.190 | 0.230 | 0.870 | 0.910 | 0.413 | 3.1 % of 391 | alone 64.0 % (n=150) |
| gemini 3.1 flash lite | 0.220 | 0.250 | 0.870 | 0.910 | 0.574 | 2.5 % of 512 | alone 70.0 % (n=150) |
| gemini 3.5 flash | 0.182 (n=11) | 0.636 (n=11) | 0.667 (n=3) | 1.000 (n=3) | 0.689 (n=3) | 2.3 % of 43 | alone 100.0 % (n=3) |
| gemini 3.5 flash lite | 0.159 (n=63) | 0.159 (n=63) | 0.889 (n=63) | 0.937 (n=63) | 0.433 | 2.1 % of 284 | alone 52.4 % (n=63); with LawLine passages 54.0 % (n=63) |
| gemini 3.6 flash | 0.100 (n=10) | 0.600 (n=10) | 0.750 (n=4) | 1.000 (n=4) | 0.717 (n=4) | 2.4 % of 42 | alone 100.0 % (n=4) |
| gemma 4 31b it | 0.175 (n=40) | 0.225 (n=40) | 0.800 (n=40) | 0.850 (n=40) | 0.464 (n=38) | 2.9 % of 210 | alone 63.4 % (n=41) |
| Qwen2.5 3B Instruct (open model, run on this machine) | 0.000 | 0.000 | 0.110 | 0.120 | 0.017 | 5.7 % of 53 | alone 44.0 % (n=150) |
| Phi 3.5 mini instruct (open model, run on this machine) | 0.000 | 0.000 | 0.370 | 0.400 | 0.065 | 14.7 % of 258 | alone 42.7 % (n=150) |

LawLine on exactly the questions each model answered (right provision in five for BNS and Constitution, recall@5 for IPC facts):

- against gemini 2.5 flash: BNS 0.710, Constitution 0.930, IPC facts 0.318
- against gemini 3.1 flash lite: BNS 0.710, Constitution 0.930, IPC facts 0.318
- against gemini 3.5 flash: BNS 0.636 (n=11), Constitution 0.667 (n=3), IPC facts 0.333 (n=3)
- against gemini 3.5 flash lite: BNS 0.683 (n=63), Constitution 0.937 (n=63), IPC facts 0.318
- against gemini 3.6 flash: BNS 0.600 (n=10), Constitution 0.750 (n=4), IPC facts 0.375 (n=4)
- against gemma 4 31b it: BNS 0.675 (n=40), Constitution 0.950 (n=40), IPC facts 0.268 (n=38)
- against Qwen2.5 3B Instruct (open model, run on this machine): BNS 0.710, Constitution 0.930, IPC facts 0.318
- against Phi 3.5 mini instruct (open model, run on this machine): BNS 0.710, Constitution 0.930, IPC facts 0.318

How to read it. The models had no access to any text; LawLine retrieved from its corpus. "Do not exist" counts named provisions of the five complete codes
(IPC, BNS, BNSS, BSA, Constitution) whose section number is not in that code. The hosted models are those reachable with the project's one free-tier key;
two small open models were run on the project laptop (`--models local:<Hugging Face id>`), with the same prompts and no quota. Hosted models of other
vendors need their own keys (`--models groq:… openai:…`). A reply that is a single object, or objects without the enclosing list, is read pair by pair,
so the form of a reply does not decide its score.

## 4. Evidence around the published figures

- Confidence intervals and significance tests for the published rows: `significance.md` (10,000 task-stratified bootstrap resamples).
- Closed-set baselines on the IPC fact-pattern task (500 queries): frequency prior R@5 0.370; TF-IDF + logistic regression R@5 0.677; dense, base encoder (saved run) R@5 0.000; dense, fine-tuned encoder (saved run) R@5 0.315.

## 5. The update runs

2026-12-06: 582 Supreme Court judgments added; gate on 1,810 queries, as measured that day: macro Recall@5 0.691 on the base, 0.693 with the update (+0.002, limit -0.020); 8 queries lost, 12 gained; 40 of 40 sampled new documents reachable.

2026-12-07: 839 provisions added from 22 statute proposals a person approved, 169 replaced by their official wording; gate on 1,810 queries, as measured that day: macro Recall@5 0.694 on the base, 0.695 with the update (+0.001, limit -0.020); 8 queries lost, 11 gained; 40 of 40 sampled new documents reachable.

The gate of 6 December was measured before a later correction to how long queries with no scope are handled (docs/EVALUATION_NOTES.md, section 1);
the gate of 7 December and the table in section 1 are after it.

