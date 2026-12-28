#!/usr/bin/env python3
"""tools/run_eval.py — retrieval metrics over a corpus + queries + qrels.

    python tools/run_eval.py --corpus DIR --queries queries.tsv
        --qrels qrels.tsv [--db PATH] [--limit 100] [--max-queries N]
        [--run run.tsv] [--baseline prev.json] [--miss-file F] [--json]

--corpus takes a materialized doc tree (one .md per doc) OR a dataset
directory containing corpus.tsv — the latter is auto-materialized under
--work (scanning a dataset dir directly would index manifest rows, not
documents, and score 0 silently). The output JSON records corpus_type
plus provenance (engine_rev / generated_at / inputs_sha256), matching
tools/eval_ae.py's fields.

The engine is imported in-process; the checkout resolves as
$AE_ENGINE > the sibling ../asset-engine directory. (The CLI-driven
sibling is tools/eval_ae.py — same metrics, any engine that answers
"search this corpus" through the ae binary.)

Docid mapping: every hit asset maps through ALL of its locations (sha256
dedup can hide a docid behind a non-primary location) and the basename
is unquoted (`1182414%231.md` -> `1182414#1`).

Metrics: graded nDCG@10 (2^g-1), Recall@10, Recall@100, MRR@10, the
top-5 usable rate (the slot-hit shape: a query's positives reachable
without scrolling), the zero-row MISJUDGE rate (queries WITH positives
returning 0 rows — the expensive agent failure: it goes to fetch
externally what the library holds), and p50/p95 latency.

Corpora + licensing: README.md + DATA_LICENSES.md. `gen_corpus.py`
makes a deterministic synthetic set (CI + smoke); miracl-zh-mini
(Apache-2.0) and beir-scifact (CC-BY-SA) are the public sets;
cmteb-t2retrieval is the local latency profile.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # repo root
ENGINE = Path(os.environ.get("AE_ENGINE") or ROOT.parent / "asset-engine")
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(ROOT / "tools"))


def file_sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def engine_rev() -> str | None:
    """The engine checkout's git HEAD, -dirty when the working tree has
    changes (a score is only comparable against a labeled revision)."""
    try:
        head = subprocess.run(
            ["git", "-C", str(ENGINE), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10)
        if head.returncode != 0:
            return None
        dirty = subprocess.run(
            ["git", "-C", str(ENGINE), "status", "--porcelain"],
            capture_output=True, text=True, timeout=20).stdout.strip()
        return head.stdout.strip() + ("-dirty" if dirty else "")
    except Exception:
        return None

try:
    from asset_engine import cli as cli_mod        # noqa: E402
    from asset_engine import search as search_mod  # noqa: E402
except ImportError:
    raise SystemExit(
        f"run_eval.py imports asset_engine in-process — put an "
        f"asset-engine checkout at {ENGINE} or set $AE_ENGINE "
        f"(the CLI-driven sibling that needs no checkout: tools/eval_ae.py)")


def read_tsv(path: Path, cols: int) -> list[list[str]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        p = line.split("\t")
        if len(p) >= cols:
            rows.append(p[:cols])
    return rows


def dcg(gains: list[int]) -> float:
    return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(gains))


def docids_of(conn, asset_id: int) -> list[str]:
    """Every location's docid for one asset (dedup-safe mapping)."""
    out = []
    for r in conn.execute(
            "SELECT path FROM locations WHERE asset_id=?", (asset_id,)):
        name = Path(r["path"]).name
        stem = name[:-3] if name.endswith(".md") else name
        out.append(urllib.parse.unquote(stem))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True,
                    help="a materialized doc tree (one .md per doc), or a "
                         "dataset directory containing corpus.tsv — the "
                         "latter is auto-materialized under --work (a "
                         "dataset dir scanned directly would index manifest "
                         "rows, not documents, and score 0 silently)")
    ap.add_argument("--queries", required=True)
    ap.add_argument("--qrels", required=True)
    ap.add_argument("--db", default=None,
                    help="reuse a scanned db (default: build under --work)")
    ap.add_argument("--work", default="/tmp/ae_eval")
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--max-queries", type=int, default=0)
    ap.add_argument("--run", default=None, help="TREC run file out")
    ap.add_argument("--out", default=None, help="metrics json out")
    ap.add_argument("--baseline", default=None,
                    help="previous metrics json — print the diff")
    ap.add_argument("--miss-file", default=None,
                    help="expect_miss.tsv (miss-N<TAB>query) — strict "
                    "negative control: every query must return 0 rows "
                    "under ANY tokenization (runic/cuneiform/impossible "
                    "bigrams). The _nl variants are NOT strict — a "
                    "bigram-OR engine hits common bigrams there by "
                    "design (a model signal, not a corpus defect)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    qrels: dict[str, dict[str, int]] = {}
    for qid, _it, docid, grade in read_tsv(Path(args.qrels), 4):
        qrels.setdefault(qid, {})[docid] = int(float(grade))
    queries = [(qid, text) for qid, text in read_tsv(Path(args.queries), 2)
               if qid in qrels]
    if args.max_queries:
        queries = queries[:args.max_queries]

    # ---- corpus type: doc tree, or dataset dir (auto-materialize)
    corpus_root = Path(args.corpus).resolve()
    corpus_type = "doc-tree"
    if (corpus_root / "corpus.tsv").is_file():
        corpus_type = "dataset-dir (auto-materialized)"
        mat = Path(args.work) / "corpus"
        from materialize_docs import materialize_corpus
        n_docs, docs_dir = materialize_corpus(
            str(corpus_root / "corpus.tsv"), str(mat))
        corpus_root = Path(docs_dir).resolve()

    # ---- the db
    from asset_engine import db as dbmod
    if args.db:
        conn = dbmod.connect(args.db)
        built = False
    else:
        work = Path(args.work)
        work.mkdir(parents=True, exist_ok=True)
        dbp = work / "eval.db"
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(dbp) + suffix)
            if p.exists():
                p.unlink()
        conn = dbmod.init_db(dbp)
        conn.execute("INSERT INTO roots(name, path, label) "
                     "VALUES('eval', ?, ?)",
                     (str(corpus_root), str(corpus_root)))
        conn.commit()
        from asset_engine import scan as scan_mod
        scan_mod.scan(conn)
        built = True

    # ---- run
    ndcg, rec10, rec100, mrr10, usable = [], [], [], [], []
    zero = 0
    ms_list: list[float] = []
    run_lines: list[str] = []
    for qid, qtext in queries:
        rel = qrels[qid]
        positives = {d for d, g in rel.items() if g > 0}
        t0 = time.monotonic()
        resp = search_mod.search_response(conn, query=qtext,
                                          limit=args.limit)
        ms_list.append((time.monotonic() - t0) * 1000.0)
        ranked: list[str] = []
        ranked_asset: list[int] = []
        seen: set[int] = set()
        for r in resp["rows"]:
            for d in docids_of(conn, r["asset_id"]):
                if d not in seen:
                    seen.add(d)
                    ranked.append(d)
                    ranked_asset.append(r["asset_id"])
        if not ranked and positives:
            zero += 1
        if positives:
            gains = [rel.get(d, 0) for d in ranked[:10]]
            ideal = sorted((g for g in rel.values() if g > 0),
                           reverse=True)[:10]
            idcg = dcg(ideal)
            ndcg.append(dcg(gains) / idcg if idcg else 0.0)
            rec10.append(len(set(ranked[:10]) & positives) / len(positives))
            rec100.append(len(set(ranked[:100]) & positives) / len(positives))
            m = 0.0
            for i, d in enumerate(ranked[:10], 1):
                if d in positives:
                    m = 1.0 / i
                    break
            mrr10.append(m)
            usable.append(1.0 if set(ranked[:5]) & positives else 0.0)
        for rank, (d, aid) in enumerate(
                zip(ranked[:args.limit], ranked_asset[:args.limit]), 1):
            score = next((r.get("score") or 0.0 for r in resp["rows"]
                          if r["asset_id"] == aid), 0.0)
            run_lines.append(f"{qid}\tQ0\t{d}\t{rank}\t{-(score or 0):.6f}\tae")

    # Strict negative control (corpus v2 L1): the miss queries carry no
    # qrels — they measure whether the tokenizer admits impossible text
    miss_total = miss_hits = 0
    if args.miss_file:
        for line in Path(args.miss_file).read_text(
                encoding="utf-8").splitlines():
            f = line.split("\t")
            if len(f) < 2 or not f[1].strip():
                continue
            miss_total += 1
            r = search_mod.search_response(conn, query=f[1], limit=10)
            if r["rows"]:
                miss_hits += 1

    # Only queries WITH positives enter the metric means (the BEIR
    # convention); zero_rows counts against them
    n_eval = len(ndcg)

    def pct(v, q):
        s = sorted(v)
        return round(s[min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))], 1)

    metrics = {
        "corpus": str(corpus_root),
        "corpus_type": corpus_type,
        "queries_evaluated": n_eval,
        "nDCG@10": round(sum(ndcg) / n_eval, 4) if n_eval else 0.0,
        "Recall@10": round(sum(rec10) / n_eval, 4) if n_eval else 0.0,
        "Recall@100": round(sum(rec100) / n_eval, 4) if n_eval else 0.0,
        "MRR@10": round(sum(mrr10) / n_eval, 4) if n_eval else 0.0,
        "top5_usable_rate": round(sum(usable) / n_eval, 4) if n_eval else 0.0,
        "zero_rows": zero,
        "zero_row_rate": round(zero / n_eval, 4) if n_eval else 0.0,
        "p50_ms": pct(ms_list, 0.5),
        "p95_ms": pct(ms_list, 0.95),
    }
    if miss_total:
        metrics["miss_total"] = miss_total
        metrics["miss_wrong_hits"] = miss_hits
        metrics["miss_zero_row_rate"] = round(
            (miss_total - miss_hits) / miss_total, 4)

    # provenance — a score is only comparable if the engine revision AND
    # the exact inputs are recorded (matches tools/eval_ae.py's fields)
    metrics["engine_rev"] = engine_rev()
    metrics["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    src_corpus = (Path(args.corpus) / "corpus.tsv"
                  if corpus_type.startswith("dataset") else None)
    metrics["inputs_sha256"] = {
        os.path.basename(p): file_sha256(p)
        for p in (src_corpus, args.queries, args.qrels, args.miss_file)
        if p
    }
    if args.run:
        Path(args.run).write_text("\n".join(run_lines) + "\n",
                                  encoding="utf-8")
    out_path = Path(args.out) if args.out else None
    if out_path:
        out_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    if built:
        conn.close()

    if args.baseline:
        base = json.loads(Path(args.baseline).read_text())
        print(f"{'metric':22s} {'baseline':>10s} {'now':>10s}  delta",
              file=sys.stderr)
        for k in metrics:
            if isinstance(metrics[k], (int, float)) and k in base:
                d = metrics[k] - base[k]
                print(f"{k:22s} {base[k]:>10} {metrics[k]:>10}  {d:+}",
                      file=sys.stderr)
    if args.json:
        print(json.dumps(metrics, ensure_ascii=False, indent=1))
    else:
        print(json.dumps(metrics, ensure_ascii=False, indent=1),
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())