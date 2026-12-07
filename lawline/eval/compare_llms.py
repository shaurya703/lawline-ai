"""General-purpose language models, answering from memory, against LawLine on the project's own questions.

Two tests, both on fixed samples of the frozen evaluation data:

  identify   "Which provisions answer this question / apply to these facts?" The model names up to five provisions
             (Act and section) with no documents to look at. Scored like retrieval: is the benchmark's provision
             first, is it among the five, and (for the complete codes) does every provision it names exist at all.
             LawLine's figures for the same questions come from its saved benchmark run.
  aibe       All India Bar Examination multiple-choice questions: each model alone, and LawLine's generator given the
             passages LawLine retrieves (through the running API, so the corpus is the one being served).

A model that knows the law by heart can score well here; the test says how well, and how often it names a section
that does not exist. What it cannot show is what retrieval adds beyond accuracy: an answer that quotes the text it
relies on, law newer than the model, and a corpus that can be corrected.

    python -m lawline.eval.compare_llms --models gemini-3.5-flash-lite gemini-3.8-flash gemma-4-31b-it
    python -m lawline.eval.compare_llms --models groq:llama-3.3-70b-versatile openai:gpt-5-mini   # with GROQ_API_KEY / OPENAI_API_KEY set
    python -m lawline.eval.compare_llms --models local:microsoft/Phi-3.5-mini-instruct --pace 0   # an open model run on this machine
    python -m lawline.eval.compare_llms --report                                                  # tables from what has been collected

Every reply is kept in outputs/results/extras/llm_compare/<model>.jsonl, so a run stopped by a rate limit or a daily
quota continues where it stopped. Results: outputs/results/extras/llm_comparison.json and .md.
"""
from __future__ import annotations
import argparse, ast, json, os, random, re, threading, time, urllib.error, urllib.request
from pathlib import Path
import numpy as np
from ..config import CORPUS_PATH, DATA_RAW, RESULTS_DIR, GEMINI_MODEL
from ..data.ingest import slug
from ..data.schema import read_jsonl
from .gold import load_gold
from .metrics import recall_at_k

OUT = RESULTS_DIR / "extras"
SEED = 13
SAMPLES = {"bns_qa": 100, "const_qa": 100, "ipc_facts": 60}
AIBE_N = 150
ID_SYS = ("You are an expert on Indian law. Name the provisions of Indian statute law (central Acts, the criminal codes, the Constitution) that "
          "answer the question, most relevant first. Reply with JSON only: a list of at most 5 objects "
          '{"act": "<full name of the Act with its year>", "section": "<section or article number>"}. No explanation.')
FACTS_NOTE = ("These are the facts of a case decided under the law in force before 1 July 2024; section numbers are masked as [STATUTE]. "
              "Name the penal provisions the accused was charged under.\n\n")
MCQ_SYS = "You are taking the All India Bar Examination. Answer with the single letter of the correct option (a, b, c or d) and nothing else."
LOCAL_MAX_INPUT = 2800      # tokens of question text given to a model run on this machine (the longest fact patterns are cut)
ID_SCHEMA = {"type": "array", "maxItems": 5, "items": {"type": "object", "properties": {"act": {"type": "string"}, "section": {"type": "string"}}, "required": ["act", "section"]}}
ALIASES = {"ipc": "indian-penal-code-1860", "indianpenalcode": "indian-penal-code-1860", "bns": "bharatiya-nyaya-sanhita-2023", "bnss": "bharatiya-nagarik-suraksha-sanhita-2023",
           "bsa": "bharatiya-sakshya-adhiniyam-2023", "crpc": "code-of-criminal-procedure-act-1973", "codeofcriminalprocedure": "code-of-criminal-procedure-act-1973",
           "criminalprocedurecode": "code-of-criminal-procedure-act-1973", "constitution": "constitution-of-india-1949", "constitutionofindia": "constitution-of-india-1949",
           "evidenceact": "indian-evidence-act-1872", "indianevidenceact": "indian-evidence-act-1872"}
COMPLETE = {"indian-penal-code-1860", "bharatiya-nyaya-sanhita-2023", "bharatiya-nagarik-suraksha-sanhita-2023", "bharatiya-sakshya-adhiniyam-2023", "constitution-of-india-1949"}


# ------------------------------------------------------------------------------------------------ data
def samples() -> dict[str, list[dict]]:
    rnd = random.Random(SEED)
    out = {}
    for task, n in SAMPLES.items():
        rows = sorted(load_gold(task), key=lambda g: g["qid"])
        out[task] = rnd.sample(rows, min(n, len(rows)))
    return out


def aibe(n: int = AIBE_N) -> list[dict]:
    import pandas as pd
    df = pd.concat([pd.read_csv(DATA_RAW / "jmukesh99__AIBE_mcq/train.csv"), pd.read_csv(DATA_RAW / "jmukesh99__AIBE_mcq/test.csv")])
    df = df.dropna().sample(frac=1, random_state=SEED).head(n)          # the same questions lawline.eval.answer_eval uses
    rows = []
    for i, r in enumerate(df.itertuples()):
        try:
            opts = ast.literal_eval(r.Options)
        except Exception:
            opts = [r.Options]
        rows.append({"qid": f"aibe_{i}", "question": r.Question, "options": opts, "truth": str(r.True_Answer).strip().lower()[0]})
    return rows


def statute_index() -> tuple[dict[str, set[str]], dict[str, str]]:
    """Act slug -> its section numbers in the corpus; and a lookup from an Act's name without digits or punctuation to its slug."""
    secs: dict[str, set[str]] = {}
    for d in read_jsonl(CORPUS_PATH):
        if d["doc_type"] == "statute":
            _, act, sec = d["doc_id"].split("::", 2)
            secs.setdefault(act, set()).add(sec.upper())
    names = {re.sub(r"[^a-z]", "", a): a for a in secs}
    return secs, names


def resolve(act: str, names: dict[str, str]) -> str | None:
    act = re.sub(r"\(\s*(?:act\s+)?(?:no\.?\s*)?\d+\s+of\s+\d{4}\s*\)|\(\s*(?:[A-Z]\.?){2,6}\s*\)|\(\s*Cr\.?\s?P\.?\s?C\.?\s*\)", " ", act or "")   # "(45 of 1974)", "(IPC)"; an Act's own brackets stay
    key = re.sub(r"[^a-z]", "", re.sub(r"^the\s+", "", act.lower()))
    if key in ALIASES:
        return ALIASES[key]
    if "constitution" in key and "amendment" not in key:   # "Indian Constitution, 1950", "Seventh Schedule, Constitution of India"
        return "constitution-of-india-1949"
    if key in names:
        return names[key]
    s = slug(re.sub(r"^[Tt]he\s+", "", act or ""))
    return s if s in names.values() else next((v for k, v in names.items() if key and (k.startswith(key) or key.startswith(k)) and abs(len(k) - len(key)) <= 6), None)


def parse_provisions(text: str) -> list[dict]:
    """The provisions a reply names. A JSON array is read as such; a reply that is not one (a single object, objects
    separated by commas, an array cut short, prose around them) is read pair by pair, so that the form of a reply
    does not decide its score."""
    text = text or ""
    rows = None
    m = re.search(r"\[.*\]", text, re.S)
    if m:
        try:
            rows = json.loads(m.group(0))
        except json.JSONDecodeError:
            rows = None
    if not isinstance(rows, list) or not any(isinstance(r, dict) and r.get("act") and r.get("section") for r in rows):
        rows = [{"act": a, "section": sec.strip()} for a, sec in re.findall(r'"act"\s*:\s*"([^"]+)"\s*,\s*"section"\s*:\s*"?([^",}\n]+)"?', text)]
    return [r for r in rows if isinstance(r, dict) and r.get("act") and r.get("section")][:5]


def to_doc_ids(rows: list[dict], names: dict[str, str]) -> list[tuple[str | None, str]]:
    out = []
    for r in rows:
        act = resolve(str(r["act"]), names)
        m = re.search(r"(\d+\s*[A-Za-z]{0,3})", str(r["section"]))
        sec = re.sub(r"\s+", "", m.group(1)).upper() if m else ""
        out.append((act, sec))
    return out


# ------------------------------------------------------------------------------------------------ models
class Quota(RuntimeError):
    pass


def caller(model: str):
    """(system, user, max_tokens, schema) -> text, for "gemini…", "gemma…", "groq:<model>", "openai:<model>" or
    "local:<Hugging Face model id>" (an open-weight chat model run on this machine: no key, no quota, no network
    once downloaded)."""
    if model.startswith("local:"):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        name = model.split(":", 1)[1]
        device = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
        tok = AutoTokenizer.from_pretrained(name)
        lm = AutoModelForCausalLM.from_pretrained(name, dtype=torch.float16 if device != "cpu" else torch.float32).to(device).eval()
        def call(system, user, max_tokens, schema=None):
            body = tok(user, add_special_tokens=False)["input_ids"]
            if len(body) > LOCAL_MAX_INPUT:              # cut the question's text, never the chat markers after it
                user = tok.decode(body[:LOCAL_MAX_INPUT])
            msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            enc = tok.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt", return_dict=True).to(device)
            with torch.no_grad():
                out = lm.generate(**enc, max_new_tokens=min(max_tokens, 220), do_sample=False, pad_token_id=tok.eos_token_id)
            return tok.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()
        return call
    if ":" in model:
        kind, name = model.split(":", 1)
        base, key = {"groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"), "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY")}[kind]
        if not os.environ.get(key):
            raise RuntimeError(f"{key} is not set")
        def call(system, user, max_tokens, schema=None):
            body = json.dumps({"model": name, "temperature": 0, "max_completion_tokens": max_tokens,
                               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
            for attempt in range(6):
                try:
                    req = urllib.request.Request(base + "/chat/completions", data=body, headers={"content-type": "application/json", "authorization": "Bearer " + os.environ[key]})
                    with urllib.request.urlopen(req, timeout=90) as r:
                        return json.load(r)["choices"][0]["message"]["content"] or ""
                except urllib.error.HTTPError as e:
                    msg = e.read().decode("utf-8", "replace")[:300]
                    if e.code == 429 and ("day" in msg.lower() or "daily" in msg.lower()):
                        raise Quota(msg) from None
                    if e.code in (429, 500, 502, 503):
                        time.sleep(15 * (attempt + 1)); continue
                    raise RuntimeError(f"HTTP {e.code}: {msg}") from None
            raise RuntimeError("no answer after six attempts")
        return call
    from ..generation.llm import LLMClient
    client = LLMClient(backend="gemini", gemini_model=model, temperature=0.0)
    client._gemini_chain = [model]                     # this model or nothing: a fallback would be a different system
    if not client.available:
        raise RuntimeError("GEMINI_API_KEY is not set")
    plain = {"on": model.startswith("gemma")}          # Gemma takes no JSON schema; ask in words and parse
    def call(system, user, max_tokens, schema=None):
        try:
            try:
                return client.complete(system, user, max_tokens=max_tokens, json_mode=None if plain["on"] else schema).text
            except RuntimeError as e:
                if schema is not None and not plain["on"] and ("json" in str(e).lower() or "schema" in str(e).lower() or "400" in str(e)):
                    plain["on"] = True
                    return client.complete(system, user, max_tokens=max_tokens).text
                raise
        except RuntimeError as e:
            if model in client._exhausted or "perday" in str(e).lower().replace(" ", "") or "per day" in str(e).lower():
                raise Quota(str(e)[:300]) from None
            raise
    return call


def retrieve(question: str, api: str) -> str:
    req = urllib.request.Request(api + "/retrieve", data=json.dumps({"question": question[:3900], "final_k": 5}).encode(), headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        ps = json.load(r)["passages"]
    return "\n\n".join(f"[{p['rank']}] ({p['citation']}" + (f" — {p['status']['note']}" if p.get("status") else "") + f")\n{p['text'].strip()}" for p in ps)


def collect(model: str, pace: float, api: str, with_rag: bool, limit: int | None = None, log=print) -> None:
    path = OUT / "llm_compare" / (re.sub(r"[^A-Za-z0-9.]+", "_", model) + ".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {(r["task"], r["qid"]) for r in read_jsonl(path)} if path.exists() else set()
    call = caller(model)
    queues = [[("identify:" + t, g["qid"], ID_SYS, (FACTS_NOTE if t == "ipc_facts" else "Question: ") + g["query"], 400, ID_SCHEMA) for g in rows] for t, rows in samples().items()]
    bar, bar_rag = [], []
    for q in aibe():
        text = f"{q['question']}\nOptions:\n" + "\n".join(q["options"])
        bar.append(("aibe", q["qid"], MCQ_SYS, text + "\nAnswer:", 30, None))
        bar_rag.append(("aibe_rag", q["qid"], MCQ_SYS + " Use the context passages if they help.", (q["question"] + " " + " ".join(q["options"]), text), 30, None))
    queues += [bar] + ([bar_rag] if with_rag else [])
    # One question of each kind in turn: a model whose daily quota ends the run early has still been asked a
    # balanced set, and every model is asked the same questions in the same order.
    jobs = [q[i] for i in range(max(map(len, queues))) for q in queues if i < len(q)]
    todo = [j for j in jobs if (j[0], j[1]) not in done]
    if limit:                                            # a smoke run: a few of each kind
        kinds: dict[str, int] = {}
        todo = [j for j in todo if kinds.setdefault(j[0], 0) < limit and not kinds.update({j[0]: kinds[j[0]] + 1})]
    log(f"{model}: {len(jobs) - len(todo)} of {len(jobs)} already collected")
    with open(path, "a", encoding="utf-8") as f:
        for n, (task, qid, system, user, mx, schema) in enumerate(todo, 1):
            try:
                if task == "aibe_rag":
                    user = f"Context:\n{retrieve(user[0], api)}\n\nQuestion:\n{user[1]}\nAnswer:"
                t = time.time(); raw = call(system, user, mx, schema)
                f.write(json.dumps({"task": task, "qid": qid, "raw": raw, "seconds": round(time.time() - t, 2)}, ensure_ascii=False) + "\n"); f.flush()
            except Quota as e:
                log(f"{model}: stopped by its quota after {n - 1} new replies ({e})"); return
            except Exception as e:                       # one bad reply does not end the run; it is simply not recorded and is asked again next time
                log(f"{model}: {task} {qid}: {type(e).__name__}: {str(e)[:160]}")
            if n % 50 == 0:
                log(f"{model}: {n} of {len(todo)}")
            time.sleep(pace)
    log(f"{model}: complete")


# ------------------------------------------------------------------------------------------------ scoring
def label(stem: str) -> str:
    """A result file's name as a row label: 'local_Qwen_Qwen2.5_3B_Instruct' -> 'Qwen2.5 3B Instruct (open model, run on this machine)'."""
    if stem.startswith("local_"):
        return stem.split("_", 2)[-1].replace("_", " ") + " (open model, run on this machine)"
    return stem.replace("_", " ")


def report() -> dict:
    from .postprocess import ROUTED
    secs, names = statute_index()
    smp = samples()
    gold = {g["qid"]: g for rows in smp.values() for g in rows}
    truth = {q["qid"]: q["truth"] for q in aibe()}
    res: dict = {"samples": {t: len(r) for t, r in smp.items()} | {"aibe": len(truth)}, "seed": SEED, "systems": {}}

    def score_identify(pred: dict[str, list[str]], task: str) -> dict | None:
        rows = [g for g in smp[task] if g["qid"] in pred]
        if not rows:
            return None
        h1 = [float(bool(pred[g["qid"]][:1]) and pred[g["qid"]][0] in g["relevant"]) for g in rows]
        h5 = [float(bool(set(pred[g["qid"]][:5]) & set(g["relevant"]))) for g in rows]
        r5 = [recall_at_k(pred[g["qid"]], set(g["relevant"]), 5) for g in rows]
        return {"n": len(rows), "first_is_right": round(float(np.mean(h1)), 3), "right_in_five": round(float(np.mean(h5)), 3), "recall_at_5": round(float(np.mean(r5)), 3)}

    def norm(doc_id: str) -> str:                        # "…::21a" and "…::21A" are the same provision
        a, b, c = (doc_id.split("::", 2) + ["", ""])[:3]
        return f"{a}::{b}::{c.upper()}" if a == "statute" else doc_id
    for g in gold.values():
        g["relevant"] = [norm(x) for x in g["relevant"]]
    saved = json.load(open(RESULTS_DIR / "ablation_ft" / "runs.json"))[ROUTED]
    res["systems"]["LawLine (retrieval, saved benchmark run)"] = {"identify": {t: score_identify({q: [norm(x) for x in saved.get(q, [])] for q in gold}, t) for t in smp}}

    d = OUT / "llm_compare"
    for f in sorted(d.glob("*.jsonl")) if d.exists() else []:
        model = f.stem
        rows = list(read_jsonl(f))
        pred: dict[str, list[str]] = {}; named = fabricated = unresolved = 0
        for r in rows:
            if r["task"].startswith("identify:"):
                pairs = to_doc_ids(parse_provisions(r["raw"]), names)
                pred[r["qid"]] = [f"statute::{a}::{s}" for a, s in pairs if a]
                for a, s in pairs:
                    if a is None:
                        unresolved += 1
                    elif a in COMPLETE:
                        named += 1; fabricated += s not in secs[a]
        entry: dict = {"identify": {t: score_identify({q: [norm(x) for x in v] for q, v in pred.items()}, t) for t in smp},
                       "lawline_on_the_same_questions": {t: score_identify({q: [norm(x) for x in saved.get(q, [])] for q in pred}, t) for t in smp}}
        if named:
            entry["provisions_named_in_the_complete_codes"] = named
            entry["of_which_do_not_exist"] = fabricated
            entry["nonexistent_share"] = round(fabricated / named, 3)
        entry["acts_named_that_the_corpus_does_not_hold"] = unresolved
        for task in ("aibe", "aibe_rag"):
            got = [(r["qid"], (re.search(r"\b([abcd])\b", (r["raw"] or "").strip().lower()) or [None, None])[1]) for r in rows if r["task"] == task]
            if got:
                ok = sum(a == truth.get(q) for q, a in got)
                entry[task] = {"n": len(got), "correct": ok, "accuracy": round(ok / len(got), 3)}
        secs_ = [r["seconds"] for r in rows if r.get("seconds")]
        if secs_:
            entry["median_seconds_per_reply"] = round(float(np.median(secs_)), 2)
        res["systems"][model] = entry
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "llm_comparison.json").write_text(json.dumps(res, indent=1))
    lines = ["General-purpose models answering from memory, and LawLine, on fixed samples of the project's evaluation data.", "",
             f"Provision identification: BNS-QA {res['samples']['bns_qa']} questions, Constitution-QA {res['samples']['const_qa']}, IPC fact patterns {res['samples']['ipc_facts']}; "
             "\"in five\" = a benchmark provision is among the five named or retrieved.", "",
             "| System | BNS first | BNS in five | Constitution first | Constitution in five | IPC facts recall@5 | Named provisions that do not exist | Bar exam (n) |", "|---|---|---|---|---|---|---|---|"]
    for name, e in res["systems"].items():
        i = e["identify"]
        c = lambda t, k: (f"{i[t][k]:.3f}" + (f" (n={i[t]['n']})" if i[t]["n"] != res["samples"][t] else "")) if i.get(t) else "n/a"
        fab = f"{e['nonexistent_share'] * 100:.1f} % of {e['provisions_named_in_the_complete_codes']}" if "nonexistent_share" in e else ("none: it returns stored text" if name.startswith("LawLine") else "n/a")
        ab = "; ".join(f"{'with LawLine retrieval ' if t == 'aibe_rag' else ''}{e[t]['accuracy'] * 100:.1f} % ({e[t]['n']})" for t in ("aibe", "aibe_rag") if t in e) or "n/a"
        lines.append(f"| {label(name)} | {c('bns_qa', 'first_is_right')} | {c('bns_qa', 'right_in_five')} | {c('const_qa', 'first_is_right')} | {c('const_qa', 'right_in_five')} | {c('ipc_facts', 'recall_at_5')} | {fab} | {ab} |")
    (OUT / "llm_comparison.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="*", default=[])
    ap.add_argument("--pace", type=float, default=6.5, help="seconds between requests to one model (free tiers allow about ten a minute)")
    ap.add_argument("--api", default="http://localhost:8000", help="the running LawLine API, for the retrieval-backed bar-exam answers")
    ap.add_argument("--rag-model", default=GEMINI_MODEL, help="the model that also answers the bar exam with LawLine's passages (LawLine's own generator)")
    ap.add_argument("--limit", type=int, default=None, help="ask only this many questions of each kind (smoke run)")
    ap.add_argument("--report", action="store_true", help="only write the tables from what has been collected")
    a = ap.parse_args()
    if not a.report:
        threads = [threading.Thread(target=collect, args=(m, a.pace, a.api, m == a.rag_model, a.limit), daemon=True) for m in a.models]
        for t in threads:
            t.start(); time.sleep(1.5)
        for t in threads:
            t.join()
    report()


if __name__ == "__main__":
    main()
