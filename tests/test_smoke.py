"""Offline smoke tests — no network, no engine, no corpus data.

They guard the things that actually bit the v2 corpus: relocation damage
(absolute symlink, hardlinks degraded to copies), a stray README inside the
scanned fixture tree, a negative control that stops being negative under a
bigram-OR query model, and the "no data in git" rule.
"""
from __future__ import annotations

import json
import os
import py_compile
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))


def test_every_tool_compiles():
    for p in sorted(TOOLS.glob("*.py")):
        py_compile.compile(str(p), doraise=True)


def test_tools_have_no_machine_specific_paths():
    """A corpus tool must not hardcode /Users/... or /Volumes/... — the corpus
    is meant to be rebuilt anywhere (that drift is what broke the v2 symlink)."""
    bad = []
    for p in sorted(TOOLS.glob("*.py")):
        text = p.read_text(encoding="utf-8")
        for needle in ("/Users/", "/Volumes/", "/home/"):
            if needle in text:
                bad.append(f"{p.name}: {needle}")
    assert not bad, bad


def test_results_contain_metrics_not_data():
    """results/ must stay small: metrics json + the 18-row L2 term table."""
    for p in (ROOT / "results").rglob("*"):
        if not p.is_file():
            continue
        assert p.stat().st_size < 1_000_000, f"{p} looks like data ({p.stat().st_size} B)"
        if p.suffix == ".tsv":
            lines = p.read_text(encoding="utf-8").splitlines()
            assert len(lines) <= 25, f"{p} has {len(lines)} rows — that is corpus data"


def test_bench_files_whitelisted():
    """bench/ is the ONE committed data directory (the README's exception):
    corpus.tsv (MIRACL zh-mini first 6k, Apache-2.0, <= 3 MB) + the two
    term lists + the harness + its README. Anything else is corpus data
    that slipped in (R24 review 2.2)."""
    allowed = {"README.md", "run_bench.py", "terms.txt", "terms_l2.txt"}
    for p in (ROOT / "bench").rglob("*"):
        if not p.is_file():
            continue
        rel = str(p.relative_to(ROOT / "bench"))
        if rel == "corpus.tsv":
            assert p.stat().st_size <= 3_000_000, \
                f"corpus.tsv grew to {p.stat().st_size} B — that is no longer the 6k subset"
            continue
        assert rel in allowed, f"bench/{rel} is not whitelisted — corpus data?"


def test_verify_help_runs():
    r = subprocess.run([sys.executable, str(TOOLS / "verify.py"), "--help"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "--repair" in r.stdout


def test_negative_controls_are_model_independent():
    import l1_patch as l1

    assert len(l1.MISS_QUERIES_STRICT) == 20
    for lang, pool in l1.MISS_QUERIES_NL.items():
        assert len(pool) == 20, (lang, len(pool))
    # the strict pool must not contain CJK: a CJK query is bigram-OR matched, so
    # any common bigram would make it a non-negative control.
    def has_cjk(s: str) -> bool:
        return any(0x3400 <= ord(c) <= 0x9FFF or 0x3040 <= ord(c) <= 0x30FF for c in s)
    assert not any(has_cjk(q) for q in l1.MISS_QUERIES_STRICT)


def test_write_expect_miss_writes_both_controls(tmp_path):
    import l1_patch as l1

    ddir = tmp_path / "beir-scifact"
    ddir.mkdir()
    (ddir / "dataset.json").write_text(json.dumps({"name": "beir-scifact", "files": {}}),
                                       encoding="utf-8")
    n = l1.write_expect_miss(str(ddir), "beir-scifact")
    assert n == 20
    strict = (ddir / "expect_miss.tsv").read_text(encoding="utf-8").splitlines()
    nl = (ddir / "expect_miss_nl.tsv").read_text(encoding="utf-8").splitlines()
    assert len(strict) == 20 and len(nl) == 20
    assert all(line.startswith("miss-") for line in strict)
    assert all(line.startswith("miss-nl-") for line in nl)
    dj = json.loads((ddir / "dataset.json").read_text(encoding="utf-8"))
    assert dj["files"]["expect_miss_nl"] == "expect_miss_nl.tsv"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="L0 audio/video fixtures need ffmpeg")
def test_l0_build_is_relocatable(tmp_path):
    """Rebuild L0 and assert the three properties a copy must preserve."""
    pytest.importorskip("PIL")
    pytest.importorskip("numpy")
    out = tmp_path / "L0_formats"
    r = subprocess.run([sys.executable, str(TOOLS / "make_l0.py"), "--out", str(out),
                        "--engine", str(tmp_path / "no-engine")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]

    files_root = out / "files"
    exp = set(json.loads((out / "expectations.json").read_text(encoding="utf-8"))["files"])
    actual = {os.path.relpath(os.path.join(dp, x), files_root)
              for dp, _dn, fn in os.walk(files_root) for x in fn}
    assert exp == actual, {"missing": sorted(exp - actual)[:5], "extra": sorted(actual - exp)[:5]}
    assert not (files_root / "README.md").exists(), "the human README must live outside files/"

    dups = files_root / "patho" / "dups"
    link = dups / "base_symlink.md"
    assert link.is_symlink()
    assert not os.path.isabs(os.readlink(link)), "absolute symlink breaks on relocation"
    assert link.exists()
    assert os.stat(dups / "base_hardlink.md").st_ino == os.stat(dups / "base.md").st_ino
    assert (dups / "base_copy.md").read_bytes() == (dups / "base.md").read_bytes()
    assert os.stat(dups / "base_copy.md").st_ino != os.stat(dups / "base.md").st_ino
