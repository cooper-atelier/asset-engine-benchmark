#!/usr/bin/env python3
"""L2 规模与延迟基准（用 datasets/cmteb-t2retrieval 的 corpus.tsv：118,605 篇 / 1.036 亿字符）

子命令：
  queries   生成 L2_scale/queries_hot.tsv：词表 + 在 corpus 中「命中篇数」真值（title/text 包含该词）
  materialize --tier N --out DIR   物化前 N 篇为 <out>/docs/**/<docid>.md
  bench --tier N --out FILE        物化→ae init/root add/scan→逐 query 计时（--limit 3），写 JSON

用法：
  python3 tools/make_l2.py queries
  python3 tools/make_l2.py bench --tier 10000  --ae /tmp/asset-engine/.venv/bin/ae
  python3 tools/make_l2.py bench --tier 118605 --ae ... --queries-limit 8
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.parse

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DS = os.path.join(ROOT, "datasets", "cmteb-t2retrieval")
L2 = os.path.join(ROOT, "L2_scale")
CORPUS = os.path.join(DS, "corpus.tsv")

HOT_TERMS = ["数学", "几何", "椭圆", "中国", "日本", "经济", "玫瑰窗", "快递", "大学", "药品",
             "历史", "物理", "算法", "figure", "theory", "time", "water", "rare-xyzzy-nohit"]


def cmd_queries(args):
    os.makedirs(L2, exist_ok=True)
    # 一次性读入，逐词 count（Python 比 LIKE 快）
    texts = []
    with open(CORPUS, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) >= 3:
                texts.append((p[0], (p[1] + " " + p[2]).lower()))
    out = os.path.join(L2, "queries_hot.tsv")
    with open(out, "w", encoding="utf-8") as g:
        g.write("qid\tquery\thit_docs\tdocs_total\tchars_total\n")
        chars_total = sum(len(t) for _, t in texts)
        for i, term in enumerate(HOT_TERMS):
            t = term.lower()
            n = sum(1 for _, txt in texts if t in txt)
            g.write(f"hot-{i:02d}\t{term}\t{n}\t{len(texts)}\t{chars_total}\n")
            print(f"  {term}: hit {n}/{len(texts)}")
    print("wrote", out, "docs", len(texts), "chars", chars_total)


def materialize(n: int, out: str):
    os.makedirs(out, exist_ok=True)
    docs = os.path.join(out, "docs")
    os.makedirs(docs, exist_ok=True)
    k = 0
    with open(CORPUS, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) < 3:
                continue
            docid, title, text = p[0], p[1], p[2]
            enc = urllib.parse.quote(docid, safe="")
            fn = enc + ".md"
            sub = os.path.join(docs, fn[0].lower() if fn[0].isalnum() else "_")
            os.makedirs(sub, exist_ok=True)
            with open(os.path.join(sub, fn), "w", encoding="utf-8") as g:
                g.write(text + "\n")
            k += 1
            if n and k >= n:
                break
    return k


def cmd_bench(args):
    out = args.out or os.path.join(L2, f"bench_{args.tier}.json")
    work = args.work or f"/tmp/l2_bench_{args.tier}"
    if os.path.exists(work):
        shutil.rmtree(work)
    os.makedirs(work, exist_ok=True)
    t0 = time.time()
    n = materialize(args.tier, work)
    t_mat = time.time() - t0
    db = os.path.join(work, "l2.db")
    ae = args.ae

    def run(a, timeout=3600):
        t = time.time()
        p = subprocess.run([ae, "--db", db] + a, capture_output=True, text=True, timeout=timeout)
        return p, time.time() - t

    run(["init", "--no-save-config"])
    run(["root", "add", "l2", os.path.join(work, "docs")])
    p, t_scan = run(["scan", "--all", "--json"])
    texts_chars = 0
    for root, _, files in os.walk(os.path.join(work, "docs")):
        for fn in files:
            texts_chars += os.path.getsize(os.path.join(root, fn))
    res = {"tier": args.tier, "docs": n, "chars": texts_chars,
           "materialize_s": round(t_mat, 1), "scan_s": round(t_scan, 1),
           "db_bytes": os.path.getsize(db) if os.path.exists(db) else 0, "queries": []}
    print(f"[tier {args.tier}] docs={n} chars={texts_chars/1e6:.1f}M mat={t_mat:.0f}s scan={t_scan:.0f}s db={res['db_bytes']/1e6:.0f}MB", flush=True)

    terms = []
    if args.queries_limit:
        qf = os.path.join(L2, "queries_hot.tsv")
        for line in open(qf, encoding="utf-8").read().splitlines()[1:]:
            p = line.split("\t")
            if len(p) >= 3:
                terms.append((p[0], p[1], int(p[2])))
    else:
        qf = os.path.join(L2, "queries_hot.tsv")
        if not os.path.exists(qf):
            cmd_queries(args)
        for line in open(qf, encoding="utf-8").read().splitlines()[1:]:
            p = line.split("\t")
            if len(p) >= 3:
                terms.append((p[0], p[1], int(p[2])))
    if args.queries_limit:
        terms = terms[: args.queries_limit]
    for qid, term, hit in terms:
        try:
            p1, t3 = run(["search", "--query", term, "--limit", "3", "--json"], timeout=args.query_timeout)
            rows = len((json.loads(p1.stdout).get("rows") if p1.stdout.strip() else []) or [])
        except Exception as e:
            t3, rows = -1, -1
        res["queries"].append({"qid": qid, "query": term, "hit_docs_full": hit, "rows": rows, "search_limit3_s": round(t3, 2)})
        print(f"  {term}: {t3:.1f}s rows={rows}", flush=True)
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("wrote", out)
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["queries", "bench"])
    ap.add_argument("--tier", type=int, default=10000)
    ap.add_argument("--out", default=None)
    ap.add_argument("--work", default=None)
    ap.add_argument("--ae", default=os.environ.get("AE_BIN", "ae"))
    ap.add_argument("--queries-limit", type=int, default=0)
    ap.add_argument("--query-timeout", type=int, default=300)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    if args.cmd == "queries":
        cmd_queries(args)
    else:
        cmd_bench(args)


if __name__ == "__main__":
    main()
