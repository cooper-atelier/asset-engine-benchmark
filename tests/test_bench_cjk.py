"""tests/test_bench_cjk.py — the small bench slice.

bench/run_bench.py is the full harness (the committed 6k public corpus
+ the T2Retrieval latency profile, five modes). This is the slice that
runs wherever an asset-engine checkout resolves ($AE_ENGINE > the
sibling ../asset-engine): the committed corpus, the 20 committed
terms, engine mode. The real regression catcher is `like_scan == 0` —
a query path that slid back to corpus-scale LIKE scans reports it per
term; the p95 budget is the review's acceptance number with CI's
headroom. Without an engine checkout the module skips (the upstream CI
runs engine-free by design).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENGINE = Path(os.environ.get("AE_ENGINE") or ROOT.parent / "asset-engine")
sys.path.insert(0, str(ENGINE))
pytest.importorskip("asset_engine", reason=f"no engine checkout at {ENGINE}")

from asset_engine import db as dbmod       # noqa: E402
from asset_engine import scan as scan_mod  # noqa: E402
from asset_engine import search as search_mod  # noqa: E402

BENCH = ROOT / "bench"


def _pct(values, q):
    s = sorted(values)
    return s[min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))]


@pytest.fixture(scope="module")
def bench_env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("bench")
    docs_dir = tmp / "docs"
    docs_dir.mkdir()
    for line in (BENCH / "corpus.tsv").read_text(encoding="utf-8").splitlines():
        p = line.split("\t")
        if len(p) >= 3:
            (docs_dir / (p[0].replace("/", "_").replace("#", "_") + ".md")).write_text(
                p[2], encoding="utf-8")
    conn = dbmod.init_db(tmp / "bench.db")
    conn.execute("INSERT INTO roots(name, path, label) VALUES('bench', ?, ?)",
                 (str(docs_dir), str(docs_dir)))
    conn.commit()
    scan_mod.scan(conn)
    yield conn, docs_dir
    conn.close()


def test_bench_cjk_engine(bench_env):
    conn, _ = bench_env
    terms = (BENCH / "terms.txt").read_text(encoding="utf-8").split()
    assert len(terms) == 20
    ms_list, zero, like_scan = [], 0, 0
    for t in terms:
        stats: dict = {}
        t0 = time.monotonic()
        resp = search_mod.search_response(conn, query=t, limit=20, stats=stats)
        ms_list.append((time.monotonic() - t0) * 1000.0)
        if not resp["rows"]:
            zero += 1
        if stats.get("like_scan"):
            like_scan += 1
    p50, p95 = _pct(ms_list, 0.5), _pct(ms_list, 0.95)
    # 600 ms = the review's acceptance number with cross-machine headroom
    # (the same commit measured 481 and 562 ms p95 on two M4 Pros)
    assert p95 < 600, f"p95 {p95:.0f} ms over the 600 ms budget"
    assert like_scan == 0, "a term fell back to the LIKE tier"
    assert zero == 0, "the corpus should cover every term"


def test_backtest_probe_slice(bench_env, tmp_path):
    """The ladder backtest's probe half over a one-moment journal: the
    tool runs against an engine checkout, reports the moment, and the
    paired half stays off (it wants the model + a DB copy)."""
    conn, docs_dir = bench_env
    import asset_engine.session as sess_mod
    s = sess_mod.open_session(conn, project=str(docs_dir), purpose="椭圆")
    rows = search_mod.search(conn, query="椭圆", limit=1)
    assert rows, "the corpus should hold 椭圆"
    sess_mod.record_event(conn, "extract", asset_id=rows[0]["asset_id"],
                          session=s["session_uid"], purpose_note="椭圆")
    # Q3: an INHERITED purpose creates no moment — a second session's
    # bare extract (which inherits + flags) must not add one
    s2 = sess_mod.open_session(conn, project=str(docs_dir), purpose="椭圆",
                               allow_multiple=True)
    sess_mod.record_event(conn, "extract", asset_id=rows[0]["asset_id"],
                          session=s2["session_uid"])
    conn.commit()          # record_event never commits — the caller does
    dbp = conn.execute("PRAGMA database_list").fetchone()[2]
    out = tmp_path / "bt.json"
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "backtest_recommend.py"),
         "--db", dbp, "--no-paired",
         "--engine", str(ENGINE), "--out", str(out)],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["probe"]["moments"] == 1
    assert d["probe"]["acceptances"] == 1
    assert d["probe"]["coverage_pct"] in (0.0, 100.0)
    assert d["paired"] is None, "--no-paired"
    assert d["engine_rev"], "provenance: the engine revision is labeled"