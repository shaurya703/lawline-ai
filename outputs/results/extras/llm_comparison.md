General-purpose models answering from memory, and LawLine, on fixed samples of the project's evaluation data.

Provision identification: BNS-QA 100 questions, Constitution-QA 100, IPC fact patterns 60; "in five" = a benchmark provision is among the five named or retrieved.

| System | BNS first | BNS in five | Constitution first | Constitution in five | IPC facts recall@5 | Named provisions that do not exist | Bar exam (n) |
|---|---|---|---|---|---|---|---|
| LawLine (retrieval, saved benchmark run) | 0.420 | 0.710 | 0.740 | 0.930 | 0.318 | none: it returns stored text | n/a |
| gemini 2.5 flash | 0.190 | 0.230 | 0.870 | 0.910 | 0.413 | 3.1 % of 391 | 64.0 % (150) |
| gemini 3.1 flash lite | 0.220 | 0.250 | 0.870 | 0.910 | 0.574 | 2.5 % of 512 | 70.0 % (150) |
| gemini 3.5 flash | 0.182 (n=11) | 0.636 (n=11) | 0.667 (n=3) | 1.000 (n=3) | 0.689 (n=3) | 2.3 % of 43 | 100.0 % (3) |
| gemini 3.5 flash lite | 0.159 (n=63) | 0.159 (n=63) | 0.889 (n=63) | 0.937 (n=63) | 0.433 | 2.1 % of 284 | 52.4 % (63); with LawLine retrieval 54.0 % (63) |
| gemini 3.6 flash | 0.100 (n=10) | 0.600 (n=10) | 0.750 (n=4) | 1.000 (n=4) | 0.717 (n=4) | 2.4 % of 42 | 100.0 % (4) |
| gemma 4 31b it | 0.175 (n=40) | 0.225 (n=40) | 0.800 (n=40) | 0.850 (n=40) | 0.464 (n=38) | 2.9 % of 210 | 63.4 % (41) |
| Qwen2.5 3B Instruct (open model, run on this machine) | 0.000 | 0.000 | 0.110 | 0.120 | 0.017 | 5.7 % of 53 | 44.0 % (150) |
| Phi 3.5 mini instruct (open model, run on this machine) | 0.000 | 0.000 | 0.370 | 0.400 | 0.065 | 14.7 % of 258 | 42.7 % (150) |
