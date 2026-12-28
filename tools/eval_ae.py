#!/usr/bin/env python3
"""用 asset-engine 跑一个 L1 数据集，输出与 `eval_retrieval.py` 同口径的指标：
  nDCG@10 / Recall@10 / Recall@100 / MRR@10
  + zero_row_rate（有正例的 query 中返回 0 行的比例）
  + zero_row_wrong_claim（0 行里 hint 说 "corpus lacks / fetch externally" 的比例）
  + latency p50/p95（每次 ae 子进程调用的墙钟；含 ~0.15–0.3 s 进程启动开销）
  + TREC run 文件

要点（来自 benchmark-corpus-assessment.md）：
  * docid 映射：unquote(basename(filename)) → docid；
  * 同一 asset 的「全部 locations」映射到同一个 asset（sha256 去重后一个 asset 可能有多个 docid）；
  * 可用 --split dev（qids_dev.txt）做调参，--split holdout 做最终报告。

用法:
  python3 tools/eval_ae.py --dataset datasets/miracl-zh-mini \
      --queries datasets/miracl-zh-mini/queries_kw.tsv \
      --qrels   datasets/miracl-zh-mini/qrels_dev.tsv \
      --split dev --limit-queries 100 \
      --ae /tmp/asset-engine/.venv/bin/ae --out /tmp/eval_miracl_zh.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.parse


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def engine_rev(ae: str, override: str | None = None) -> str | None:
    """Label the engine build a score belongs to: --engine-rev > $AE_REV >
    git HEAD of the checkout that owns the `ae` binary (marked -dirty when the
    working tree has changes — an uncommitted engine must not look like a
    release)."""
    if override:
        return override
    if os.environ.get("AE_REV"):
        return os.environ["AE_REV"]
    try:
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(ae))))
        head = subprocess.run(["git", "-C", repo, "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=10)
        if head.returncode != 0:
            return None
        dirty = subprocess.run(["git", "-C", repo, "status", "--porcelain"],
                               capture_output=True, text=True, timeout=20).stdout.strip()
        return head.stdout.strip() + ("-dirty" if dirty else "")
    except Exception:
        return None


def write_tsv(rows, path, cols):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\t".join(cols) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) for c in cols) + "\n")


def materialize(corpus_path: str, docs_dir: str, manifest_path: str | None = None):
    os.makedirs(docs_dir, exist_ok=True)
    n = 0
    man = open(manifest_path, "w", encoding="utf-8") if manifest_path else None
    if man:
        man.write("docid\tfilename\tdocid_urlencoded\n")
    for line in open(corpus_path, encoding="utf-8"):
        p = line.rstrip("\n").split("\t")
        if len(p) < 3:
            continue
        docid, title, text = p[0], p[1], p[2]
        enc = urllib.parse.quote(docid, safe="")
        fn = enc + ".md"
        sub = os.path.join(docs_dir, fn[0].lower() if fn[0].isalnum() else "_")
        os.makedirs(sub, exist_ok=True)
        with open(os.path.join(sub, fn), "w", encoding="utf-8") as g:
            if title:
                g.write(f"# {title}\n\n")
            g.write(text + "\n")
        if man:
            man.write(f"{docid}\t{fn}\t{enc}\n")
        n += 1
    if man:
        man.close()
    return n


def read_qrels(path: str):
    qr = {}
    for line in open(path, encoding="utf-8"):
        p = line.rstrip("\n").split("\t")
        if len(p) == 4:
            qr.setdefault(p[0], {})[p[2]] = int(float(p[3]))
    return qr


def dcg(gains):
    return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(gains))


def evaluate(run, qrels):
    ndcg, rec10, rec100, mrr = [], [], [], []
    for qid, rel in qrels.items():
        pos = {d for d, g in rel.items() if g > 0}
        if not pos:
            continue
        ranked = run.get(qid, [])
        g = [rel.get(d, 0) for d in ranked[:10]]
        ideal = sorted([x for x in rel.values() if x > 0], reverse=True)[:10]
        idcg = dcg(ideal)
        ndcg.append(dcg(g) / idcg if idcg > 0 else 0.0)
        rec10.append(len(set(ranked[:10]) & pos) / len(pos))
        rec100.append(len(set(ranked[:100]) & pos) / len(pos))
        m = 0.0
        for i, d in enumerate(ranked[:10], 1):
            if d in pos:
                m = 1.0 / i; break
        mrr.append(m)
    n = len(ndcg)
    return {"queries_evaluated": n,
            "nDCG@10": round(sum(ndcg) / n, 4) if n else 0,
            "Recall@10": round(sum(rec10) / n, 4) if n else 0,
            "Recall@100": round(sum(rec100) / n, 4) if n else 0,
            "MRR@10": round(sum(mrr) / n, 4) if n else 0}


def run_ae(ae_bin, db, args, timeout=120):
    t0 = time.time()
    p = subprocess.run([ae_bin, "--db", db] + args, capture_output=True, text=True, timeout=timeout)
    dt = time.time() - t0
    return p, dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True, help="目录，内有 corpus.tsv")
    ap.add_argument("--queries", default=None, help="默认 <dataset>/queries.tsv")
    ap.add_argument("--qrels", default=None, help="默认 <dataset>/qrels.tsv")
    ap.add_argument("--split", default=None, help="dev | holdout | 空=全部")
    ap.add_argument("--miss-file", default=None, help="expect_miss.tsv（可选，统计 expect_miss 的 0 行率）")
    ap.add_argument("--ae", default=os.environ.get("AE_BIN", "ae"))
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--limit-queries", type=int, default=0)
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--run", default=None)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--skip-materialize", action="store_true")
    ap.add_argument("--search-arg", action="append", default=[], metavar="ARG",
                    help="extra arg passed to every `ae search` (repeatable; write "
                         "--search-arg=--any so argparse does not eat it) — scores "
                         "query-model variants on the same qrels")
    ap.add_argument("--engine-rev", default=None,
                    help="engine revision label for the result (default: $AE_REV, else "
                         "git HEAD of the ae checkout, marked -dirty when modified)")
    ap.add_argument("--skip-input-hash", action="store_true",
                    help="skip the sha256 of corpus/queries/qrels (they are large; the "
                         "hashes make a score comparable across corpus updates)")
    args = ap.parse_args()

    ds = os.path.abspath(args.dataset)
    name = os.path.basename(ds.rstrip("/"))
    queries_path = args.queries or os.path.join(ds, "queries.tsv")
    qrels_path = args.qrels or os.path.join(ds, "qrels.tsv")
    work = args.workdir or f"/tmp/ae_eval_{name}"
    if not args.skip_materialize:
        if os.path.exists(work):
            shutil.rmtree(work)
        os.makedirs(work, exist_ok=True)
        docs_dir = os.path.join(work, "docs")
        t0 = time.time()
        n_docs = materialize(os.path.join(ds, "corpus.tsv"), docs_dir, os.path.join(work, "docid_map.tsv"))
        t_mat = time.time() - t0
    else:
        docs_dir = os.path.join(work, "docs"); n_docs = None; t_mat = 0.0
    db = os.path.join(work, "ae.db")

    p, dt_scan = run_ae(args.ae, db, ["init", "--no-save-config"], timeout=120) if not os.path.exists(db) else (None, 0.0)
    if p is not None and p.returncode != 0:
        print("init failed:", p.stderr[-500:]); return 1
    p, _ = run_ae(args.ae, db, ["root", "add", "corpus", docs_dir], timeout=120)
    p, _ = run_ae(args.ae, db, ["root", "list"], timeout=120)
    if "corpus" not in (p.stdout or ""):
        p2, _ = run_ae(args.ae, db, ["root", "add", "corpus", docs_dir], timeout=120)
    t0 = time.time()
    p, dt_scan = run_ae(args.ae, db, ["scan", "--all", "--json"], timeout=3600)
    dt_scan = time.time() - t0

    # asset -> docids（全部 locations）
    con = sqlite3.connect(db)
    asset2docs = {}
    for aid, pth in con.execute("SELECT asset_id, path FROM locations"):
        base = os.path.basename(pth)
        if base.endswith(".md"):
            docid = urllib.parse.unquote(base[:-3])
            asset2docs.setdefault(aid, []).append(docid)
    con.close()

    qrels = read_qrels(qrels_path)
    if args.split:
        keep = set(open(os.path.join(ds, f"qids_{args.split}.txt"), encoding="utf-8").read().split())
        qrels = {q: v for q, v in qrels.items() if q in keep}
    queries = []
    for line in open(queries_path, encoding="utf-8"):
        p2 = line.rstrip("\n").split("\t", 1)
        if len(p2) == 2 and p2[0] in qrels:
            queries.append((p2[0], p2[1]))
    if args.limit_queries:
        queries = queries[: args.limit_queries]
    qrels_all_n = len(qrels)
    qrels = {q: qrels[q] for q, _ in queries}
    print(f"[{name}] docs={n_docs} queries={len(queries)} materialize={t_mat:.1f}s scan={dt_scan:.1f}s")

    run, lat, zero, wrong = {}, [], 0, 0
    run_lines = []
    t_start = time.time()
    extra = list(args.search_arg or [])
    for qi, (qid, qtext) in enumerate(queries, 1):
        p3, dt = run_ae(args.ae, db, ["search", "--query", qtext, "--limit", str(args.limit), "--json"] + extra,
                        timeout=180)
        lat.append(dt)
        try:
            d = json.loads(p3.stdout)
        except Exception:
            d = {"rows": [], "hints": []}
        rows = d.get("rows") or []
        if not rows:
            zero += 1
            h = " ".join(d.get("hints") or [])
            if ("corpus lacks" in h) or ("fetch externally" in h):
                wrong += 1
        docids = []
        seen = set()
        for r in rows:
            for doc in asset2docs.get(r.get("asset_id"), []):
                if doc not in seen:
                    seen.add(doc); docids.append(doc)
        run[qid] = docids[: args.limit]
        for rank, doc in enumerate(docids[: args.limit], 1):
            run_lines.append(f"{qid}\tQ0\t{doc}\t{rank}\t1.0\tae")
        if qi % 100 == 0:
            print(f"    {qi}/{len(queries)} queries, {time.time()-t_start:.0f}s", flush=True)

    metrics = evaluate(run, qrels)
    lat_sorted = sorted(lat)
    n = len(lat_sorted)
    metrics.update({
        "zero_rows": zero,
        "zero_row_rate": round(zero / max(1, len(queries)), 4),
        "zero_row_wrong_claim": wrong,
        "zero_row_wrong_claim_rate": round(wrong / max(1, len(queries)), 4),
        "latency_p50": round(lat_sorted[n // 2], 3) if n else None,
        "latency_p95": round(lat_sorted[min(n - 1, int(n * 0.95))], 3) if n else None,
        "latency_max": round(max(lat), 3) if n else None,
        "materialize_s": round(t_mat, 1),
        "scan_s": round(dt_scan, 1),
        "documents": n_docs,
        "queries_total_in_qrels": qrels_all_n,
        "queries_file": os.path.basename(queries_path),
        "qrels_file": os.path.basename(qrels_path),
        "split": args.split,
    })
    # expect_miss（可选）：统计 0 行率（理想 100%）
    if args.miss_file and os.path.exists(args.miss_file):
        miss = [l.rstrip("\n").split("\t", 1) for l in open(args.miss_file, encoding="utf-8") if l.strip()]
        mz = 0
        for qid, q in miss:
            p4, _ = run_ae(args.ae, db, ["search", "--query", q, "--limit", "3", "--json"] + extra, timeout=120)
            try:
                rows = json.loads(p4.stdout).get("rows") or []
            except Exception:
                rows = []
            if not rows:
                mz += 1
        metrics["expect_miss_n"] = len(miss)
        metrics["expect_miss_zero_rows"] = mz
        metrics["expect_miss_zero_rate"] = round(mz / max(1, len(miss)), 4)
        metrics["expect_miss_file"] = os.path.basename(args.miss_file)

    # provenance — a score is only comparable if the engine revision AND the
    # exact inputs are recorded (the corpus is rebuilt/updated over time).
    metrics["engine_rev"] = engine_rev(args.ae, args.engine_rev)
    metrics["search_args"] = extra
    metrics["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if not args.skip_input_hash:
        metrics["inputs_sha256"] = {
            os.path.basename(p): file_sha256(p)
            for p in (os.path.join(ds, "corpus.tsv"), queries_path, qrels_path)
            if os.path.exists(p)
        }
        dj = os.path.join(ds, "dataset.json")
        if os.path.exists(dj):
            metrics["inputs_sha256"]["dataset.json"] = file_sha256(dj)

    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        json.dump(metrics, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    if args.run:
        os.makedirs(os.path.dirname(os.path.abspath(args.run)), exist_ok=True)
        open(args.run, "w", encoding="utf-8").write("\n".join(run_lines) + "\n")
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
