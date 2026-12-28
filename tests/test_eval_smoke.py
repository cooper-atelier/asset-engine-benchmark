"""tests/test_eval_smoke.py — the in-process harness smoke.

tools/gen_corpus.py (deterministic) -> tools/run_eval.py (scan +
search + metrics) on a 60-doc/8-query set. The thresholds carry
margin: the set exists to prove the harness runs end to end and
catches a catastrophic recall regression, not to pin exact numbers
(the real sets — miracl-zh-mini, beir-scifact, the T2 latency
profile — are rebuilt per the README).

Needs an asset-engine checkout ($AE_ENGINE > ../asset-engine) — the
module skips without one; the engine-free sibling is tools/eval_ae.py
driving the ae binary (that is the recorded-results path).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENGINE = Path(os.environ.get("AE_ENGINE") or ROOT.parent / "asset-engine")
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(ROOT / "tools"))
pytest.importorskip("asset_engine", reason=f"no engine checkout at {ENGINE}")

import gen_corpus  # noqa: E402
import run_eval    # noqa: E402


def test_eval_smoke(tmp_path, capsys):
    corpus = tmp_path / "corpus"
    q = tmp_path / "queries.tsv"
    qr = tmp_path / "qrels.tsv"
    out = tmp_path / "metrics.json"
    runf = tmp_path / "run.tsv"
    assert gen_corpus.main(["--out", str(corpus), "--queries", str(q),
                            "--qrels", str(qr), "--docs", "60",
                            "--queries-n", "8", "--seed", "7"]) == 0
    assert q.read_text().count("\n") == 8
    assert run_eval.main(["--corpus", str(corpus), "--queries", str(q),
                          "--qrels", str(qr), "--work", str(tmp_path / "w"),
                          "--out", str(out), "--run", str(runf)]) == 0
    m = json.loads(out.read_text())
    assert m["queries_evaluated"] == 8
    assert m["nDCG@10"] > 0.3
    assert m["MRR@10"] > 0.4
    assert m["top5_usable_rate"] >= 0.5
    assert m["zero_row_rate"] <= 0.25
    assert m["p50_ms"] is not None and m["p95_ms"] >= m["p50_ms"]
    # the run file: qid Q0 docid rank score tag
    lines = runf.read_text().splitlines()
    assert lines and lines[0].split("\t")[1] == "Q0"
    assert len(lines) <= 8 * 100


def test_eval_miss_file(tmp_path, capsys):
    """--miss-file: the strict negative control (L1 expect_miss shape) —
    impossible text must return 0 rows under ANY tokenization."""
    corpus = tmp_path / "corpus"
    q = tmp_path / "queries.tsv"
    qr = tmp_path / "qrels.tsv"
    out = tmp_path / "metrics.json"
    missf = tmp_path / "miss.tsv"
    assert gen_corpus.main(["--out", str(corpus), "--queries", str(q),
                            "--qrels", str(qr), "--docs", "60",
                            "--queries-n", "8", "--seed", "7"]) == 0
    missf.write_text("miss-0\tᚠᚢᚦᚨᚱᚲ ᚲᚨᚾ\nmiss-1\t𒀀𒀁𒀂 𒀃𒀄\n"
                     "miss-2\tzxqvw\n", encoding="utf-8")
    assert run_eval.main(["--corpus", str(corpus), "--queries", str(q),
                          "--qrels", str(qr), "--work", str(tmp_path / "w"),
                          "--out", str(out), "--miss-file",
                          str(missf)]) == 0
    capsys.readouterr()
    m = json.loads(out.read_text())
    assert m["miss_total"] == 3
    assert m["miss_wrong_hits"] == 0
    assert m["miss_zero_row_rate"] == 1.0