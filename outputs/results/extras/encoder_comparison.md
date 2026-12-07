Dense retrieval alone on the LawLine benchmark: 1,810 queries over 204,426 chunks, Recall@5 at document level.

| Encoder | BNS-QA | Constitution-QA | IPC facts | SC cases | Macro R@5 | Macro R@1 | Macro nDCG@10 |
|---|---|---|---|---|---|---|---|
| LawLine fine-tuned encoder | 0.653 | 0.848 | 0.315 | 0.775 | 0.648 | 0.421 | 0.580 |
| bge-base-en-v1.5 | 0.453 | 0.741 | 0.002 | 0.853 | 0.512 | 0.389 | 0.480 |
| e5-small-v2 | 0.395 | 0.775 | 0.000 | 0.867 | 0.509 | 0.356 | 0.456 |
| bge-small-en-v1.5 (off the shelf) | 0.293 | 0.734 | 0.000 | 0.862 | 0.472 | 0.358 | 0.441 |
| all-MiniLM-L6-v2 | 0.130 | 0.503 | 0.000 | 0.792 | 0.356 | 0.225 | 0.311 |
| InLegalBERT | 0.050 | 0.185 | 0.000 | 0.413 | 0.162 | 0.088 | 0.135 |

What each encoder is:

- faiss_ft: the project's fine-tuned bge-small (33 M parameters)
- bge-base-en-v1.5: general-purpose retrieval, 109 M parameters
- e5-small-v2: general-purpose retrieval, 33 M parameters
- faiss_base: bge-small off the shelf (33 M parameters), the encoder the project started from
- all-MiniLM-L6-v2: general-purpose, 22 M parameters
- InLegalBERT: BERT pre-trained on Indian legal text, 110 M parameters, mean-pooled (not trained for retrieval)
