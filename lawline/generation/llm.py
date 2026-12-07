"""LLM backends, in the order complete() tries them:

1. Groq, only when GROQ_API_KEY is set (backend="auto" or "groq");
2. Gemini, when GEMINI_API_KEY is set, walking its model chain (GEMINI_MODEL, then LAWLINE_GEMINI_FALLBACKS) past
   models that are overloaded or out of quota for the day.
backend="gemini" tries Gemini first. When every configured backend fails, complete() raises RuntimeError, and the
caller answers with extractive_answer(): the retrieved passages quoted without a written summary.

Interactive callers pass budget_s, a wall-clock limit for the whole call (HTTP time, back-off and fallbacks), so a
dead or rate-limited provider costs the user a bounded wait instead of the minute a free-tier retry hint can ask for.
"""
from __future__ import annotations
import os, re, threading, time
from dataclasses import dataclass
from ..config import GROQ_MODEL, GEMINI_MODEL

import logging; logging.getLogger("google_genai").setLevel(logging.ERROR)


@dataclass
class LLMResponse:
    text: str
    backend: str
    model: str
    latency_ms: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    errors: list = None


LLM_TIMEOUT_S = float(os.environ.get("LAWLINE_LLM_TIMEOUT_S", "60"))   # per HTTP call to a model
THINKING = ({"thinking_level": "minimal"}, {"thinking_budget": 0}, None)   # Gemini 3 takes a level, 2.5 a token budget, older models neither
GEMINI_FALLBACKS = [m for m in os.environ.get("LAWLINE_GEMINI_FALLBACKS", "gemini-3.1-flash-lite,gemini-2.5-flash,gemini-flash-lite-latest").split(",") if m]


MIN_CALL_S = 2.0          # with less than this left of a budget, another HTTP call is not started
_call = threading.local()  # the budget deadline of the complete() running on this thread (the client is shared across threads)


def _timeout_s() -> float:
    """HTTP timeout for the next model call: the client's own, or what is left of the caller's budget if less."""
    dl = getattr(_call, "deadline", None)
    return LLM_TIMEOUT_S if dl is None else max(1.0, min(LLM_TIMEOUT_S, dl - time.monotonic()))


def _budget_left() -> float | None:
    dl = getattr(_call, "deadline", None)
    return None if dl is None else dl - time.monotonic()


_HINT = re.compile(r"(?:retry(?:Delay|[ -]in)|try again in)\D*?((?:\d+(?:\.\d+)?(?:h|ms|m|s)?)+)")


def retry_hint(msg: str) -> float | None:
    """Seconds a rate-limit reply asks the caller to wait: Gemini's "retryDelay: '41s'", Groq's '4.47s', '520ms', '2m59.5s'."""
    m = _HINT.search(msg)
    if not m:
        return None
    return sum(float(n) * {"h": 3600, "m": 60, "ms": 0.001}.get(u, 1) for n, u in re.findall(r"(\d+(?:\.\d+)?)(h|ms|m|s)?", m.group(1)))


class LLMClient:
    def __init__(self, backend: str = "auto", temperature: float = 0.1, max_tokens: int = 700, gemini_model: str = GEMINI_MODEL,
                 max_wait_s: float | None = None):
        self.backend = backend
        self.max_wait_s = max_wait_s           # total back-off budget per complete(); None waits as long as the hints ask
        self.gemini_model = gemini_model
        self._gemini_chain = [gemini_model] + [m for m in GEMINI_FALLBACKS if m != gemini_model]
        self._exhausted: set[str] = set()      # models whose per-day quota is gone for this session
        self._thinking: dict[str, int] = {}    # model -> index into THINKING of the form it accepts
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._groq = self._gemini = None
        if os.getenv("GROQ_API_KEY") and backend in ("auto", "groq"):
            try:
                from groq import Groq
                self._groq = Groq(api_key=os.getenv("GROQ_API_KEY"), timeout=LLM_TIMEOUT_S, max_retries=0)
            except Exception:
                self._groq = None
        if os.getenv("GEMINI_API_KEY") and backend in ("auto", "gemini"):
            try:
                from google import genai
                self._gemini = genai.Client(api_key=os.getenv("GEMINI_API_KEY"), http_options={"timeout": int(LLM_TIMEOUT_S * 1000)})
            except Exception:
                self._gemini = None

    @property
    def available(self) -> list[str]:
        return [n for n, c in (("groq", self._groq), ("gemini", self._gemini)) if c]

    def _call_groq(self, system: str, user: str, max_tokens: int | None = None, json_mode: str | dict | None = None) -> LLMResponse:
        t = time.perf_counter()
        kind = json_mode.get("type") if isinstance(json_mode, dict) else json_mode
        extra = {"response_format": {"type": "json_object"}} if kind == "object" else {}   # Groq's JSON mode is object-only
        if _budget_left() is not None:
            extra["timeout"] = _timeout_s()
        r = self._groq.chat.completions.create(
            model=GROQ_MODEL, temperature=self.temperature, max_tokens=max_tokens or self.max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], **extra)
        u = getattr(r, "usage", None)
        return LLMResponse(r.choices[0].message.content.strip(), "groq", GROQ_MODEL, (time.perf_counter() - t) * 1000,
                           getattr(u, "prompt_tokens", None), getattr(u, "completion_tokens", None))

    def _generate(self, model: str, contents: str, config: dict):
        """One Gemini call with thinking turned as far down as the model allows, so the output budget goes to the answer.
        The models in the fallback chain differ in how that is said; the form a model accepts is remembered."""
        i = self._thinking.get(model, 0)
        while True:
            cfg = config if THINKING[i] is None else {**config, "thinking_config": THINKING[i]}
            try:
                return self._gemini.models.generate_content(model=model, contents=contents, config=cfg)
            except Exception as e:
                if i + 1 == len(THINKING) or getattr(e, "code", None) != 400 or "thinking" not in str(e).lower():
                    raise
                i += 1; self._thinking[model] = i

    def _call_gemini(self, system: str, user: str, max_tokens: int | None = None, json_mode: str | dict | None = None) -> LLMResponse:
        t = time.perf_counter()
        last = None
        config = {"temperature": self.temperature, "max_output_tokens": max_tokens or self.max_tokens}
        if json_mode:
            config["response_mime_type"] = "application/json"
        if isinstance(json_mode, dict):                  # a schema constrains decoding, so the reply always has that shape
            config["response_json_schema"] = json_mode
        for model in self._gemini_chain:
            if model in self._exhausted:
                continue
            left = _budget_left()
            if left is not None:
                if left < MIN_CALL_S:                    # the caller's budget is spent: do not start another model
                    raise RuntimeError(f"time budget spent before {model} could be tried: {last}")
                config = {**config, "http_options": {"timeout": int(_timeout_s() * 1000)}}
            try:
                r = self._generate(model, f"{system}\n\n{user}", config)
                if not getattr(r, "text", None):
                    raise RuntimeError(f"{model}: empty response")
                break
            except Exception as e:                       # per-day quota -> move down the chain; per-minute -> let caller back off
                last = e
                if "PerDay" in str(e) or "per day" in str(e).lower():
                    self._exhausted.add(model); continue
                if getattr(e, "code", None) in (503, 504):   # this model is overloaded right now: the next one may not be
                    continue
                raise
        else:
            raise RuntimeError(f"no Gemini model answered: {last}")
        self.gemini_model = model
        return LLMResponse(r.text.strip(), "gemini", model, (time.perf_counter() - t) * 1000,
                           getattr(getattr(r, "usage_metadata", None), "prompt_token_count", None),
                           getattr(getattr(r, "usage_metadata", None), "candidates_token_count", None))

    def complete(self, system: str, user: str, retries: int = 5, max_tokens: int | None = None,
                 json_mode: str | dict | None = None, budget_s: float | None = None) -> LLMResponse:
        """max_tokens overrides the client default for this call only (the client is shared across request threads).
        json_mode asks the backend for JSON instead of free text: "object" or "array" for valid syntax, or a JSON
        schema for a reply of exactly that shape (enforced by Gemini; Groq only guarantees syntax).
        budget_s bounds the whole call in wall-clock seconds: each HTTP call gets at most what is left, no back-off
        sleeps past it, and no new attempt starts with less than MIN_CALL_S left. None keeps the client's behaviour
        (max_wait_s bounds only the back-off), which offline scripts rely on."""
        now = time.monotonic()
        budget_deadline = None if budget_s is None else now + budget_s
        deadline = None if self.max_wait_s is None else now + self.max_wait_s
        if budget_deadline is not None:
            deadline = budget_deadline if deadline is None else min(deadline, budget_deadline)
        _call.deadline = budget_deadline
        try:
            return self._complete(system, user, retries, max_tokens, json_mode, deadline, budget_deadline)
        finally:
            _call.deadline = None

    def _complete(self, system, user, retries, max_tokens, json_mode, deadline, budget_deadline) -> LLMResponse:
        errors = []
        order = [("groq", self._call_groq), ("gemini", self._call_gemini)]
        if self.backend == "gemini":
            order.reverse()
        for name, fn in order:
            if getattr(self, f"_{name}") is None:
                continue
            for attempt in range(retries + 1):
                if budget_deadline is not None and budget_deadline - time.monotonic() < MIN_CALL_S:
                    errors.append(f"{name}: time budget spent")
                    break
                try:
                    resp = fn(system, user, max_tokens, json_mode)
                    resp.errors = list(errors)
                    return resp
                except Exception as e:   # rate limits, network, auth
                    errors.append(f"{name}: {e}")
                    msg = str(e); low = msg.lower()
                    status = getattr(e, "status_code", None) or getattr(e, "code", None)
                    status = status if isinstance(status, int) else None
                    # Gemini reports a bad or expired key as 400, so match its wording as well as the status
                    if status in (401, 403) or "invalid api key" in low or "api key expired" in low or "api key not valid" in low:
                        setattr(self, f"_{name}", None)      # disable dead backend for the rest of the session
                        break
                    # the request itself is wrong or too large, so retrying cannot help; except Groq's JSON mode,
                    # which answers 400 when the model wrote invalid JSON and usually succeeds on the next try
                    if status in (400, 404, 413, 422) and "json_validate_failed" not in msg:
                        break
                    if status == 429 or "RESOURCE_EXHAUSTED" in msg:
                        hint = retry_hint(msg)
                        wait = min(90, hint + 2 if hint is not None else 15.0 * (attempt + 1))
                    else:
                        wait = 1.5 * (attempt + 1)
                    if attempt == retries or (deadline is not None and time.monotonic() + wait > deadline):
                        break                                # interactive caller: try the next backend instead of sleeping
                    time.sleep(wait)
        raise RuntimeError("All LLM backends failed: " + " | ".join(errors[-3:]))


def _clip(text: str, n: int = 400) -> str:
    text = " ".join(text.split())
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    return cut + " ..."


def extractive_answer(passages, why: str = "no language model is configured", covered: bool = True) -> str:
    """Deterministic answer when no model writes one: the top passages quoted, with the reason stated first.
    covered=False says that retrieval found nothing that looks relevant, so the passages are not presented as the
    answer. A passage whose provision is not in force carries that note, since no model is there to say it."""
    from ..updates.status import context_tag
    if not passages:
        return (f"No written answer is available ({why}), and LawLine found no passages for this question in its sources. "
                "This is legal information, not legal advice.")
    if covered:
        head = f"No written answer is available ({why}). These are the passages LawLine retrieved for the question, quoted from the source:"
    else:
        head = (f"No written answer is available ({why}). LawLine's sources do not appear to cover this question; "
                "the closest passages found are quoted below, but they may not answer it:")
    lines = [head]
    for p in passages[:3]:
        lines.append(f"[{p.rank}] {p.chunk.citation}{context_tag(p.chunk)}: {_clip(p.chunk.text)}")
    lines.append("Open a passage for its full text. This is legal information, not legal advice.")
    return "\n\n".join(lines)
