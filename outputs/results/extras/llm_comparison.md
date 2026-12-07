General-purpose models answering from memory, and LawLine, on fixed samples of the project's evaluation data.

Provision identification: BNS-QA 100 questions, Constitution-QA 100, IPC fact patterns 60; "in five" = a benchmark provision is among the five named or retrieved.

| System | BNS first | BNS in five | Constitution first | Constitution in five | IPC facts recall@5 | Named provisions that do not exist | Bar exam (n) |
|---|---|---|---|---|---|---|---|
| LawLine (retrieval, saved benchmark run) | 0.420 | 0.710 | 0.740 | 0.930 | 0.318 | none: it returns stored text | n/a |
| gemini_2.5_flash | 0.190 | 0.230 | 0.870 | 0.910 | 0.413 | 3.1 % of 391 | 64.0 % (150) |
| gemini_3.1_flash_lite | 0.220 | 0.250 | 0.870 | 0.910 | 0.574 | 2.5 % of 512 | 70.0 % (150) |
| gemini_3.5_flash | 0.182 (n=11) | 0.636 (n=11) | 0.667 (n=3) | 1.000 (n=3) | 0.689 (n=3) | 2.3 % of 43 | 100.0 % (3) |
| gemini_3.5_flash_lite | 0.159 (n=63) | 0.159 (n=63) | 0.889 (n=63) | 0.937 (n=63) | 0.433 | 2.1 % of 284 | 52.4 % (63); with LawLine retrieval 54.0 % (63) |
| gemini_3.6_flash | 0.100 (n=10) | 0.600 (n=10) | 0.750 (n=4) | 1.000 (n=4) | 0.717 (n=4) | 2.4 % of 42 | 100.0 % (4) |
| gemma_4_31b_it | 0.175 (n=40) | 0.225 (n=40) | 0.800 (n=40) | 0.850 (n=40) | 0.464 (n=38) | 2.9 % of 209 | 63.4 % (41) |
