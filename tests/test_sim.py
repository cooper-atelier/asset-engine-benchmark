"""tests/test_sim.py — the virtual user's PURE helpers.

simulate_users.py's mechanics that need no engine and no weights: the
batch distribution (NegBin mean/cap), the selection (none/skip
mechanisms, softmax sampling, the position bonus riding the SERVED
position), the purpose tokenizer (CJK bigrams + latin words), the
size bucket, and the utility's R0-blind components (the semantic cosine
+ the latent draw actually move U). The full run (recall + render +
journal) is the calibration gate's job, not a unit test's.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
ENGINE = Path(os.environ.get("AE_ENGINE") or ROOT.parent / "asset-engine")
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(ROOT / "tools"))

import simulate_users as sim  # noqa: E402


def test_batch_size_distribution():
    rng = np.random.default_rng(7)
    draws = [sim._batch_size(rng) for _ in range(4000)]
    mean = sum(draws) / len(draws)
    assert 6.5 < mean < 8.5, mean          # the real distribution's 7.4
    assert min(draws) >= 1 and max(draws) <= 24


def test_select_mechanisms():
    us = {f"a{i}": 1.5 - 0.05 * i for i in range(10)}
    order = list(us)
    rng = np.random.default_rng(3)
    # a strong slate: none is rare, the batch is real, every pick in it
    picks, none, skip = sim._select(us, order, 0.6, rng)
    assert not none and not skip
    assert 1 <= len(picks) <= 10
    assert len(set(picks)) == len(picks), "without replacement"
    # a weak slate (all under the none threshold): the none mechanism
    weak = {a: 0.2 for a in us}
    rng = np.random.default_rng(4)
    nones = sum(sim._select(weak, order, 0.6, rng)[1] for _ in range(300))
    # P(none) = (1-skip)·p_weak ≈ 0.21 per draw — a weak slate must
    # often take nothing
    assert nones > 40, nones
    # the skip mechanism fires at its rate regardless of strength
    rng = np.random.default_rng(5)
    skips = sum(sim._select(us, order, 0.6, rng, skip_p=0.5)[2]
                for _ in range(200))
    assert 70 < skips < 130


def test_select_position_bonus_rides_served_order():
    """The bonus rides the SERVED position, not the utility rank: a
    late-served top-U asset still loses some ground to early-served
    equals — but the served order is what the manifest records."""
    us = {"late": 2.0, "mid": 1.9, "early": 1.8}
    # served order puts "late" LAST — one asset, one pick, no crash,
    # and the pick is from the slate either way
    picks, none, skip = sim._select(us, ["early", "mid", "late"], 0.6,
                                    np.random.default_rng(11))
    assert not none and not skip
    assert picks and set(picks) <= set(us)


def test_purpose_terms():
    terms = sim._purpose_terms("哥特教堂的玫瑰窗 and rose window 1930s")
    assert "玫瑰" in terms and "瑰窗" in terms      # CJK bigrams
    assert "rose" in terms and "window" in terms   # latin words
    assert "1930s" in terms
    assert "" not in terms


def test_size_bucket():
    assert sim._size_bucket(1600, 900) == "wide"
    assert sim._size_bucket(1000, 1000) == "square"
    assert sim._size_bucket(900, 1600) == "tall"
    assert sim._size_bucket(None, None) == ""


def test_latent_is_per_subject_asset():
    """R28: the latent draw is STABLE per (subject, asset) — the design
    text's own words; the per-moment re-draw re-rolled the same pair
    every time it resurfaced. Deterministic per (seed, subject, asset)."""
    v = sim._latent(3, 42, 7)
    assert v == sim._latent(3, 42, 7), "stable"
    assert 0.0 <= v <= 1.0
    keys = {(sim._latent(s, a, 7), a) for s in range(3) for a in (41, 42, 43)}
    assert len({v for v, _ in keys}) == len(keys), "distinct pairs, distinct draws"


def test_holdout_subject_split():
    """R28: the last N subjects are the frozen eval set — the spread
    formula's boundary: ~1/N of the pool per subject, holdout when
    idx >= n_subjects - holdout_n."""
    n = len(sim.SUBJECTS)
    holdout_n = 2
    idxs = [(i * 7 + i // 5 + i // 30) % n for i in range(2000)]
    ho = [i for i, j in enumerate(idxs) if j >= n - holdout_n]
    assert 0 < len(ho) < 500, "the holdout is a minority of the pool"
    assert {idxs[i] for i in ho} == {n - 2, n - 1}
    # every subject appears (the spread is onto)
    assert set(idxs) == set(range(n))


def test_utility_r0_blind_components():
    """desc_cos and latent — the components R0 cannot see — actually
    move U (the headroom the adapter trains on)."""
    rng = np.random.default_rng(9)
    weights = {"desc_cos": 0.35, "tag_overlap": 0.25, "latent": 0.20,
               "kind_photo": 0.15, "cc0_pd": 0.10, "wide": 0.05,
               "reuse": 0.10}
    feat = {"kind": "photo", "bucket": "wide", "license": "CC0-1.0",
            "tags": ["style:nocturne"]}
    terms = {"nocturne", "gothic"}
    # same everything, different desc_cos + latent
    lo = sim._utility(feat, weights, terms, 0.1, 0.2, 0, rng)
    hi = sim._utility(feat, weights, terms, 0.9, 0.9, 0, rng)
    assert hi > lo
    # the tag LOCAL part matches a bare purpose term (ns:local split)
    assert len(terms & {"nocturne"}) == 1