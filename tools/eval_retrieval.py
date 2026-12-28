#!/usr/bin/env python3
"""一个最小检索评测器：SQLite FTS5 + 预分词（CJK 二元组 / 拉丁词）BM25 基线。

输入：
  corpus.tsv   docid \t title \t text
  queries.tsv  qid \t query
  qrels.tsv    qid \t 0 \t docid \t grade

输出：
  - 标准 run 文件（TREC 格式，可直接喂 trec_eval：qid Q0 docid rank score tag）
  - 指标 JSON：nDCG@10, Recall@10, Recall@100, MRR@10

用法：
  python3 tools/eval_retrieval.py \
      --corpus datasets/cmteb-t2retrieval/corpus.tsv \
      --queries datasets/cmteb-t2retrieval/queries.tsv \
      --qrels datasets/cmteb-t2retrieval/qrels.tsv \
      --db /tmp/t2retrieval.fts.db --run runs/t2retrieval.run --out runs/t2retrieval.metrics.json

说明：
  * 这是"参照基线"而不是 SOTA。CJK 用二元组（bigram）+ unicode61 分词，
    目的就是把"中文跑 FTS5 正不正常"变成一个可以量化的数字；
    同时避免对任何检索库里内置的 bm25 家族做评价。
  * SQLite 的 FTS5 bm25 只保证同一条 SQL 内排序可比；分数不可跨查询比较。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time

CJK = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af"
TOKEN_RE = re.compile(rf"[{CJK}]+|[A-Za-z0-9_]+")


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for m in TOKEN_RE.finditer(text or ""):
        tok = m.group(0)
        if re.fullmatch(rf"[{CJK}]+", tok):
            if len(tok) == 1:
                out.append(tok)
            else:
                out.extend(tok[i:i + 2] for i in range(len(tok) - 1))
        else:
            out.append(tok.lower())
    return out


def read_tsv3(path: str):
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) == 3:
                yield p


def build_index(db_path: str, corpus_path: str) -> int:
    if os.path.exists(db_path):
        os.remove(db_path)
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("CREATE VIRTUAL TABLE docs USING fts5(docid UNINDEXED, tokens, tokenize='unicode61')")
    n = 0
    batch = []
    t0 = time.time()
    for docid, title, text in read_tsv3(corpus_path):
        toks = tokenize(title + " " + text)
        batch.append((docid, " ".join(toks)))
        n += 1
        if len(batch) >= 2000:
            con.executemany("INSERT INTO docs(docid, tokens) VALUES (?, ?)", batch)
            batch = []
            if n % 20000 == 0:
                print(f"    indexed {n} docs, {time.time() - t0:.0f}s", flush=True)
    if batch:
        con.executemany("INSERT INTO docs(docid, tokens) VALUES (?, ?)", batch)
    con.commit()
    print(f"  index built: {n} docs -> {db_path} ({time.time() - t0:.1f}s, {os.path.getsize(db_path)/1e6:.0f} MB)", flush=True)
    return n


def load_qrels(path: str):
    qrels: dict[str, dict[str, int]] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) != 4:
                continue
            qid, _, docid, grade = p
            qrels.setdefault(qid, {})[docid] = int(float(grade))
    return qrels


def dcg(gains: list[int]) -> float:
    return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(gains))


def evaluate(run: dict[str, list[str]], qrels: dict[str, dict[str, int]]):
    ndcg10, rec10, rec100, mrr10 = [], [], [], []
    for qid, rel in qrels.items():
        positives = {d for d, g in rel.items() if g > 0}
        if not positives:
            continue
        ranked = run.get(qid, [])
        gains = [rel.get(d, 0) for d in ranked[:10]]
        ideal = sorted([g for g in rel.values() if g > 0], reverse=True)[:10]
        idcg = dcg(ideal)
        ndcg10.append(dcg(gains) / idcg if idcg > 0 else 0.0)
        rec10.append(len(set(ranked[:10]) & positives) / len(positives))
        rec100.append(len(set(ranked[:100]) & positives) / len(positives))
        mrr = 0.0
        for i, d in enumerate(ranked[:10], 1):
            if d in positives:
                mrr = 1.0 / i
                break
        mrr10.append(mrr)
    n = len(ndcg10)
    if n == 0:
        return {"queries_evaluated": 0}
    return {
        "queries_evaluated": n,
        "nDCG@10": round(sum(ndcg10) / n, 4),
        "Recall@10": round(sum(rec10) / n, 4),
        "Recall@100": round(sum(rec100) / n, 4),
        "MRR@10": round(sum(mrr10) / n, 4),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--queries", required=True)
    ap.add_argument("--qrels", required=True)
    ap.add_argument("--db", default="/tmp/ae_eval_fts.db")
    ap.add_argument("--run", default=None, help="输出 TREC 格式 run 文件")
    ap.add_argument("--out", default=None, help="输出 metrics json")
    ap.add_argument("--limit-queries", type=int, default=0)
    ap.add_argument("--topk", type=int, default=100)
    ap.add_argument("--reuse-index", action="store_true")
    args = ap.parse_args()

    qrels = load_qrels(args.qrels)
    queries = []
    with open(args.queries, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t", 1)
            if len(p) == 2 and p[0] in qrels:
                queries.append((p[0], p[1]))
    if args.limit_queries:
        queries = queries[:args.limit_queries]
    print(f"  queries with qrels: {len(queries)}")

    if not (args.reuse_index and os.path.exists(args.db)):
        build_index(args.db, args.corpus)
    con = sqlite3.connect(args.db)
    t0 = time.time()
    run: dict[str, list[str]] = {}
    run_lines = []
    for qi, (qid, qtext) in enumerate(queries, 1):
        toks = tokenize(qtext)
        if not toks:
            continue
        # 去重保序
        seen = set(); uniq = []
        for t in toks:
            if t not in seen:
                seen.add(t); uniq.append(t)
        expr = " OR ".join('"' + t.replace('"', '""') + '"' for t in uniq[:64])
        rows = con.execute(
            "SELECT docid, bm25(docs) AS s FROM docs WHERE docs MATCH ? ORDER BY s LIMIT ?",
            (expr, args.topk)).fetchall()
        run[qid] = [r[0] for r in rows]
        for rank, (docid, score) in enumerate(rows, 1):
            run_lines.append(f"{qid}\tQ0\t{docid}\t{rank}\t{-score:.6f}\tbm25_bigram")
        if qi % 200 == 0:
            print(f"    ran {qi}/{len(queries)} queries ({time.time()-t0:.0f}s)", flush=True)
    metrics = evaluate(run, {q: qrels[q] for q, _ in queries})
    metrics["queries_total_in_qrels"] = len(qrels)
    metrics["latency_s_per_query"] = round((time.time() - t0) / max(1, len(queries)), 4)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    if args.run:
        os.makedirs(os.path.dirname(os.path.abspath(args.run)), exist_ok=True)
        with open(args.run, "w", encoding="utf-8") as f:
            f.write("\n".join(run_lines) + "\n")
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(metrics, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
