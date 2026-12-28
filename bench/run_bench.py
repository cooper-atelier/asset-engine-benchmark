#!/usr/bin/env python3
"""bench/run_bench.py — the CJK retrieval latency benchmark.

Five modes over the same corpus + term list:

  engine   — the asset-engine search path (v5 bigram body index)
  like     — the same db with both bigram indexes DROPped: the LIKE
             tier only (the pre-v5 shape)
  fts61    — raw fts5/unicode61 over title+text (the whole-run
             tokenizer — what the engine's assets_fts does before the
             bigram layers)
  trigram  — raw fts5/trigram (the alternative CJK fix; <3-char terms
             cannot match)
  grep     — grep -rlF per term (the shell baseline)

Usage:
  python bench/run_bench.py [--corpus bench/corpus.tsv]
      [--terms bench/terms.txt] [--mode engine] [--work /tmp/ae_bench]
      [--db PATH] [--engine PATH] [--limit 20] [--json] [--rebuild]

The engine modes import asset_engine in-process (init + root add +
scan, then search_response per term with the stats out-param); the
engine checkout resolves as --engine > $AE_ENGINE > the sibling
../asset-engine directory. The raw modes build their own sqlite in
--work and need no engine. Everything is rebuilt under --work unless
--rebuild is absent and the db exists.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def engine_root(cli: str | None = None) -> Path:
    """--engine > $AE_ENGINE > the sibling checkout (../asset-engine)."""
    return Path(cli or os.environ.get("AE_ENGINE")
                or HERE.parent.parent / "asset-engine")


def machine_info() -> str:
    """arch + CPU brand — a p95 is only comparable against a labeled
    machine (the R24 review: 481 vs 562 ms across two M4 Pros)."""
    import platform
    brand = ""
    try:
        r = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            brand = r.stdout.strip()
    except Exception:
        pass
    if not brand:
        try:
            brand = platform.processor() or ""
        except Exception:
            pass
    return f"{platform.machine()} {brand}".strip()


def engine_rev() -> str | None:
    """The engine checkout's git HEAD, -dirty when uncommitted."""
    repo = engine_root()
    try:
        head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10)
        if head.returncode != 0:
            return None
        dirty = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True, text=True, timeout=20).stdout.strip()
        return head.stdout.strip() + ("-dirty" if dirty else "")
    except Exception:
        return None


def read_corpus(path: Path) -> list[tuple[str, str, str]]:
    docs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        p = line.split("\t")
        if len(p) >= 3:
            docs.append((p[0], p[1], p[2]))
    return docs


def read_terms(path: Path) -> list[str]:
    return [t for t in path.read_text(encoding="utf-8").split() if t]


def materialize(docs, work: Path) -> Path:
    d = work / "docs"
    if d.exists():
        return d
    d.mkdir(parents=True)
    for docid, _title, text in docs:
        name = docid.replace("/", "_").replace("#", "_") + ".md"
        (d / name).write_text(text, encoding="utf-8")
    return d


def _engine_db(work: Path, docs_dir: Path, dbpath: Path, rebuild: bool,
               root: Path):
    if not (root / "asset_engine").is_dir():
        raise SystemExit(
            f"engine mode needs an asset-engine checkout at {root} "
            f"(--engine / $AE_ENGINE / sibling ../asset-engine)")
    sys.path.insert(0, str(root))
    from asset_engine import cli as cli_mod
    from asset_engine import db as dbmod
    if rebuild and dbpath.exists():
        dbpath.unlink()
        for suffix in ("-wal", "-shm"):
            p = Path(str(dbpath) + suffix)
            if p.exists():
                p.unlink()
    conn = dbmod.init_db(dbpath)
    if not conn.execute("SELECT 1 FROM roots WHERE name='bench'").fetchone():
        conn.execute("INSERT INTO roots(name, path, label) "
                     "VALUES('bench', ?, ?)",
                     (str(docs_dir), str(docs_dir)))
    conn.commit()
    from asset_engine import scan as scan_mod
    scan_mod.scan(conn)
    return conn


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def run_terms(label: str, mode: str, terms: list[str], limit: int,
              query_fn) -> dict:
    ms_list, zero = [], 0
    like_scan = 0
    rows_total = 0
    for t in terms:
        t0 = time.monotonic()
        rows, extra = query_fn(t)
        ms_list.append((time.monotonic() - t0) * 1000.0)
        if not rows:
            zero += 1
        rows_total += len(rows)
        if extra.get("like_scan"):
            like_scan += 1
    out = {
        "mode": mode, "label": label, "terms": len(terms),
        "p50_ms": round(pct(ms_list, 0.5), 1),
        "p95_ms": round(pct(ms_list, 0.95), 1),
        "max_ms": round(max(ms_list), 1) if ms_list else 0.0,
        "zero_rows": zero, "rows_total": rows_total,
        "like_scan_terms": like_scan,
        "per_term_ms": [round(x, 1) for x in ms_list],
    }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=str(HERE / "corpus.tsv"))
    ap.add_argument("--terms", default=None,
                    help="term file (default bench/terms.txt; with "
                        "--ground-truth and no --terms, the truth table's "
                        "own query column is used — the default terms only "
                        "overlap it at 2 of 18)")
    ap.add_argument("--mode", default="engine",
                    choices=["engine", "like", "fts61", "trigram", "grep",
                             "all"])
    ap.add_argument("--work", default="/tmp/ae_bench")
    ap.add_argument("--db", default=None)
    ap.add_argument("--engine", default=None,
                    help="asset-engine checkout for the engine/like modes "
                    "(--engine > $AE_ENGINE > ../asset-engine)")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--ground-truth", default=None,
                    help="TSV (qid, query, hit_docs, ...) — per-term "
                        "full-set hit-count comparison against the engine "
                        "(corpus v2 L2_scale/queries_hot.tsv shape). With "
                        "no --terms, the terms ARE the truth table's query "
                        "column (bench/terms_l2.txt is that set)")
    args = ap.parse_args()

    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    docs = read_corpus(Path(args.corpus))
    if args.ground_truth and not args.terms:
        terms = [l.split("\t")[1] for l in
                 Path(args.ground_truth).read_text(
                     encoding="utf-8").splitlines()[1:]
                 if len(l.split("\t")) >= 2 and l.split("\t")[1].strip()]
    else:
        terms = read_terms(Path(args.terms or (HERE / "terms.txt")))
    docs_dir = materialize(docs, work)
    print(f"corpus: {len(docs)} docs -> {docs_dir} | {len(terms)} terms",
          file=sys.stderr)

    results = []
    modes = (["engine", "like", "fts61", "trigram", "grep"]
             if args.mode == "all" else [args.mode])

    # ---- engine / like (one db; like drops the indexes in place)
    if "engine" in modes or "like" in modes:
        dbpath = Path(args.db) if args.db else work / "engine.db"
        conn = _engine_db(work, docs_dir, dbpath, args.rebuild,
                          engine_root(args.engine))
        from asset_engine import search as search_mod

        def engine_query(t):
            stats: dict = {}
            resp = search_mod.search_response(conn, query=t,
                                              limit=args.limit, stats=stats)
            return resp["rows"], stats

        if "engine" in modes:
            results.append(run_terms("engine", "engine", terms, args.limit,
                                     engine_query))
            if args.ground_truth:
                # Separate pass — the hit counts scan the full hit set
                # and must not pollute the latency numbers
                gt: dict[str, int] = {}
                for line in Path(args.ground_truth).read_text(
                        encoding="utf-8").splitlines():
                    f = line.split("\t")
                    if len(f) >= 3 and f[2].isdigit():
                        gt[f[1]] = int(f[2])
                checks = []
                for t in terms:
                    if t in gt:
                        n = search_mod._hit_count(conn, None, query=t)
                        checks.append({"term": t, "gt": gt[t], "ae": n,
                                       "match": n == gt[t]})
                mism = [c for c in checks if not c["match"]]
                results[-1]["ground_truth"] = checks
                results[-1]["gt_mismatches"] = len(mism)
                print(f"ground truth: {len(checks)} terms, "
                      f"{len(mism)} mismatch", file=sys.stderr)
                for c in mism[:10]:
                    print(f"  {c['term']}: gt={c['gt']} ae={c['ae']}",
                          file=sys.stderr)
        if "like" in modes:
            # the LIKE tier only: both bigram indexes dropped — the
            # pre-v5 shape (membership falls back to path/body LIKE)
            conn.execute("DROP TABLE IF EXISTS assets_body_fts")
            conn.execute("DROP TABLE IF EXISTS assets_desc_fts")
            conn.commit()
            results.append(run_terms("like", "like", terms, args.limit,
                                     engine_query))
        conn.close()

    # ---- raw fts5 modes
    for mode in ("fts61", "trigram"):
        if mode not in modes:
            continue
        rp = work / f"{mode}.db"
        if args.rebuild and rp.exists():
            rp.unlink()
        if not rp.exists():
            con = sqlite3.connect(rp)
            tok = ("unicode61" if mode == "fts61" else "trigram")
            con.execute(f"CREATE VIRTUAL TABLE docs USING fts5("
                        f"docid UNINDEXED, title, text, tokenize='{tok}')")
            con.executemany("INSERT INTO docs(docid, title, text) VALUES (?,?,?)",
                            docs)
            con.commit()
        else:
            con = sqlite3.connect(rp)

        def raw_query(t, con=con, mode=mode):
            expr = f'"{t}"*' if mode == "fts61" else f'"{t}"'
            try:
                rows = con.execute(
                    "SELECT docid FROM docs WHERE docs MATCH ? LIMIT ?",
                    (expr, args.limit)).fetchall()
            except sqlite3.Error:
                rows = []
            return rows, {}

        results.append(run_terms(mode, mode, terms, args.limit, raw_query))
        con.close()

    # ---- grep
    if "grep" in modes:
        ms_list, zero, rows_total = [], 0, 0
        for t in terms:
            t0 = time.monotonic()
            r = subprocess.run(["grep", "-rlF", "--", t, str(docs_dir)],
                               capture_output=True)
            ms_list.append((time.monotonic() - t0) * 1000.0)
            n = len(r.stdout.splitlines())
            if not n:
                zero += 1
            rows_total += min(n, args.limit)
        results.append({
            "mode": "grep", "label": "grep", "terms": len(terms),
            "p50_ms": round(pct(ms_list, 0.5), 1),
            "p95_ms": round(pct(ms_list, 0.95), 1),
            "max_ms": round(max(ms_list), 1),
            "zero_rows": zero, "rows_total": rows_total,
            "like_scan_terms": 0, "per_term_ms": [round(x, 1) for x in ms_list],
        })

    mach, rev = machine_info(), engine_rev()
    for r in results:
        r["machine"] = mach
        r["engine_rev"] = rev
        print(f"{r['mode']:8s} p50 {r['p50_ms']:>8.1f} ms | p95 "
              f"{r['p95_ms']:>8.1f} ms | max {r['max_ms']:>8.1f} ms | "
              f"zero {r['zero_rows']}/{r['terms']} | like-scan "
              f"{r['like_scan_terms']}", file=sys.stderr)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    else:
        (work / "last_bench.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=1),
            encoding="utf-8")
        print(f"-> {work / 'last_bench.json'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())