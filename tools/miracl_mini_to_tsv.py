#!/usr/bin/env python3
"""把 MIRACL mini corpus (jsonl.gz) 与 topics/qrels 转成统一的 3 个 TSV，方便同一套脚本评测。

输出目录（默认 datasets/miracl-zh-mini / datasets/miracl-ja-mini）：
  corpus.tsv   docid \t title \t text
  queries.tsv  qid \t query
  qrels.tsv    qid \t 0 \t docid \t score
"""
from __future__ import annotations

import argparse
import gzip
import json
import os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", required=True, choices=["zh", "ja"])
    ap.add_argument("--src", required=True, help="datasets/miracl")
    ap.add_argument("--out", required=True, help="datasets/miracl-<lang>-mini")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    corpus_in = os.path.join(args.src, f"mini_corpus.{args.lang}.jsonl.gz")
    n = 0
    with gzip.open(corpus_in, "rt", encoding="utf-8") as f, \
            open(os.path.join(args.out, "corpus.tsv"), "w", encoding="utf-8") as g:
        for line in f:
            d = json.loads(line)
            title = (d.get("title") or "").replace("\t", " ").replace("\n", " ")
            text = (d.get("text") or "").replace("\t", " ").replace("\n", " ")
            g.write(f"{d['docid']}\t{title}\t{text}\n")
            n += 1
    print("corpus.tsv", n)

    # queries
    qn = 0
    with open(os.path.join(args.src, f"topics.miracl-v1.0-{args.lang}-dev.tsv"), encoding="utf-8") as f, \
            open(os.path.join(args.out, "queries.tsv"), "w", encoding="utf-8") as g:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            qid, q = line.split("\t", 1)
            g.write(f"{qid}\t{q}\n")
            qn += 1
    print("queries.tsv", qn)

    # qrels (只保留 mini 语料里的 docid)
    ids = set()
    with open(os.path.join(args.out, "corpus.tsv"), encoding="utf-8") as f:
        for line in f:
            ids.add(line.split("\t", 1)[0])
    kept = 0
    with open(os.path.join(args.src, f"qrels.miracl-v1.0-{args.lang}-dev.tsv"), encoding="utf-8") as f, \
            open(os.path.join(args.out, "qrels.tsv"), "w", encoding="utf-8") as g:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) == 4 and p[2] in ids:
                g.write(f"{p[0]}\t0\t{p[2]}\t{int(p[3])}\n")
                kept += 1
    print("qrels.tsv", kept)


if __name__ == "__main__":
    main()
