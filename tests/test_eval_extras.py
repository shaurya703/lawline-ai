"""Unit tests for the statistics and baseline helpers in lawline/eval/significance.py and baselines.py.
Tiny synthetic inputs only: no index, model or result file is read."""
import math
import numpy as np
import pytest

from lawline.eval import significance as S
from lawline.eval import baselines as Bl


# ---------------------------------------------------------------- McNemar
def test_mcnemar_matches_hand_computation():
    # 9 vs 4 discordant (the AIBE counts): 2 * P(X <= 4), X ~ Binomial(13, 0.5)
    expect = 2 * sum(math.comb(13, i) for i in range(5)) / 2 ** 13
    assert S.mcnemar_exact(9, 4) == pytest.approx(expect)
    assert S.mcnemar_exact(9, 4) == pytest.approx(0.2668, abs=1e-4)


def test_mcnemar_edge_cases():
    assert S.mcnemar_exact(0, 0) == 1.0
    assert S.mcnemar_exact(5, 5) == 1.0                 # symmetric: never above 1
    assert S.mcnemar_exact(4, 9) == S.mcnemar_exact(9, 4)
    assert S.mcnemar_exact(10, 0) == pytest.approx(2 / 2 ** 10)


def test_wilson_interval_contains_estimate():
    lo, hi = S.wilson(97, 150)
    assert lo < 97 / 150 < hi and 0 < lo and hi < 1
    assert S.wilson(0, 10)[0] == pytest.approx(0, abs=1e-12)


# ---------------------------------------------------------------- bootstrap
def test_bootstrap_constant_has_zero_width():
    r = S.bootstrap_ci(np.ones(50), b=500)
    assert r["mean"] == 1.0 and r["lo"] == 1.0 and r["hi"] == 1.0


def test_bootstrap_interval_brackets_mean_and_is_seeded():
    x = np.random.default_rng(0).random(200)
    a, b = S.bootstrap_ci(x, b=2000, seed=7), S.bootstrap_ci(x, b=2000, seed=7)
    assert a == b
    assert a["lo"] < a["mean"] < a["hi"]
    se = x.std(ddof=1) / math.sqrt(len(x))               # the percentile interval is close to +-1.96 SE here
    assert (a["hi"] - a["lo"]) == pytest.approx(2 * 1.96 * se, rel=0.15)


def test_macro_bootstrap_weights_strata_equally():
    # stratum A: 10 queries all 1; stratum B: 90 queries all 0. Macro = 0.5, micro = 0.1.
    x = np.array([1.0] * 10 + [0.0] * 90)
    strata = [np.arange(10), np.arange(10, 100)]
    assert S.bootstrap_ci(x, strata, b=200)["mean"] == pytest.approx(0.5)
    assert S.bootstrap_ci(x, strata, b=200, macro=False)["mean"] == pytest.approx(0.1)
    # each stratum is constant, so a stratified resample cannot move either average
    r = S.bootstrap_ci(x, strata, b=200)
    assert r["lo"] == pytest.approx(0.5) and r["hi"] == pytest.approx(0.5)


def test_paired_bootstrap_detects_clear_difference_and_not_noise():
    rng = np.random.default_rng(1)
    y = rng.integers(0, 2, 300).astype(float)
    x = y.copy(); x[:60] = 1.0                           # x is never worse and often better
    d = S.paired_bootstrap(x, y, b=2000)
    assert d["diff"] > 0 and d["lo"] > 0 and d["significant_at_0.05"] and d["p"] < 0.01
    same = S.paired_bootstrap(y, y, b=500)
    assert same["diff"] == 0 and not same["significant_at_0.05"] and same["p"] == 1.0


def test_per_query_metrics_match_metrics_module():
    gold = [{"qid": "q1", "relevant": ["a"]}, {"qid": "q2", "relevant": ["b", "c"]}]
    run = {"q1": ["x", "a"], "q2": ["c", "y", "z", "w", "b"]}
    v = S.per_query(run, gold)
    assert list(v["R@1"]) == [0.0, 0.5]
    assert list(v["R@5"]) == [1.0, 1.0]
    assert v["nDCG@10"][0] == pytest.approx(1 / math.log2(3))


def test_compose_routed_uses_word_count_threshold():
    long_q = " ".join(["w"] * (S.ROUTE_WORDS + 1)); short_q = " ".join(["w"] * S.ROUTE_WORDS)
    gold = [{"qid": "L", "query": long_q}, {"qid": "S", "query": short_q}]
    runs = {"dense": {"L": ["d1"], "S": ["d2"]}, "hyb": {"L": ["h1"], "S": ["h2"]}}
    assert S.compose_routed(runs, gold, "dense", "hyb") == {"L": ["d1"], "S": ["h2"]}


def test_summarise_latency_median_and_route_split():
    calls = [{"route": "question", "wall_ms": w, "timings_ms": {"rerank": w - 10, "route": 0.0}} for w in (100, 110, 120)]
    calls.append({"route": "narrative", "wall_ms": 20, "timings_ms": {"faiss": 3, "route": 1.0}})
    s = S.summarise_latency(calls)
    assert s["question"]["wall_ms"]["median"] == 110 and s["question"]["rerank"]["median"] == 100
    assert s["narrative"]["n"] == 1 and "rerank" not in s["narrative"]
    assert s["all"]["n"] == 4 and "route" not in s["all"]


# ---------------------------------------------------------------- baselines
def test_frequency_prior_order_and_ties():
    labels = ["b", "a", "a", "c", "b", "a", "d", "c"]
    assert Bl.frequency_prior(labels, 3) == ["a", "b", "c"]          # 3, 2, 2: tie broken by label
    assert Bl.frequency_prior(labels, 10) == ["a", "b", "c", "d"]


def test_score_and_unseen_slice():
    gold = [{"qid": "q1", "relevant": ["s1", "s9"]}, {"qid": "q2", "relevant": ["s2"]}]
    ranked = {"q1": ["s1", "x", "s9"], "q2": ["y", "z"]}
    sc = Bl.score(ranked, gold, ks=(1, 5))
    assert sc["R@1"] == pytest.approx((0.5 + 0) / 2) and sc["R@5"] == pytest.approx((1.0 + 0) / 2)
    u = Bl.unseen_slice(ranked, gold, seen={"s1", "s2"}, k=5)
    assert u == {"pairs": 1, "queries": 1, "hits@5": 1, "R@5": 1.0}
    assert Bl.unseen_slice(ranked, gold, seen={"s1", "s2", "s9"})["R@5"] is None


def test_closed_set_classifier_cannot_output_unseen_label():
    pytest.importorskip("sklearn")
    texts = ["theft of a phone from a shop", "stole a bicycle at night", "murder with a knife", "killed the victim with an axe"] * 3
    labels = ["379", "379", "302", "302"] * 3
    vec, clf = Bl.fit_tfidf_lr(texts, labels, max_features=1000, C=10.0)
    top = Bl.rank_tfidf_lr(vec, clf, ["someone stole my phone", "the accused killed him"], k=2)
    assert top[0][0] == "379" and top[1][0] == "302"
    gold = [{"qid": "q", "relevant": ["420"]}]
    assert Bl.unseen_slice({"q": top[0]}, gold, seen=set(labels))["R@5"] == 0.0   # 420 was never a class


def test_bail_pattern():
    assert Bl.BAIL_RE.search("petitioner is apprehending arrest")
    assert Bl.BAIL_RE.search("prayer for anticipatory bail")
    assert not Bl.BAIL_RE.search("appeal against conviction under the Penal Code")
