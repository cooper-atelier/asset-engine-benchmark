#!/usr/bin/env python3
"""把下载下来的 parquet / BEIR qrels 统一成三张 TSV：
   corpus.tsv   docid \t title \t text
   queries.tsv  qid \t query
   qrels.tsv    qid \t 0 \t docid \t score

输入支持：
  * C-MTEB 风格：corpus 列 [id,text]；queries 列 [id,text]；qrels 列 [qid,pid,score]
  * BEIR 风格：corpus 列 [_id,title,text]；queries 列 [_id,title,text]；qrels 表头 [query-id,corpus-id,score]

用法示例：
  python3 tools/parquet_to_tsv.py \
      --name t2retrieval \
      --corpus datasets/cmteb-t2retrieval/corpus-*.parquet \
      --queries datasets/cmteb-t2retrieval/queries-*.parquet \
      --qrels-parquet datasets/cmteb-t2retrieval/qrels/*.parquet \
      --out datasets/cmteb-t2retrieval

  python3 tools/parquet_to_tsv.py --name nfcorpus \
      --corpus datasets/beir-nfcorpus/corpus-*.parquet \
      --queries datasets/beir-nfcorpus/queries-*.parquet \
      --qrels-tsv datasets/beir-nfcorpus/qrels/test.tsv \
      --out datasets/beir-nfcorpus
"""
from __future__ import annotations

import argparse
import glob
import os

import pyarrow.parquet as pq


def one(pattern: str) -> str:
    files = sorted(glob.glob(pattern))
    if not files:
        raise SystemExit(f"no file matches: {pattern}")
    return files[0]


def write_corpus(parquet_glob: str, out_path: str):
    n = 0
    with open(out_path, "w", encoding="utf-8") as g:
        for fp in sorted(glob.glob(parquet_glob)):
            t = pq.read_table(fp)
            cols = t.column_names
            idc = "_id" if "_id" in cols else "id"
            has_title = "title" in cols
            d = t.to_pydict()
            for i in range(t.num_rows):
                title = (d["title"][i] or "") if has_title else ""
                text = d["text"][i] or ""
                text = text.replace("\t", " ").replace("\r", " ").replace("\n", " ")
                title = title.replace("\t", " ").replace("\r", " ").replace("\n", " ")
                g.write(f"{d[idc][i]}\t{title}\t{text}\n")
                n += 1
    print(f"  corpus.tsv: {n} docs -> {out_path}")


def write_queries(parquet_glob: str, out_path: str):
    n = 0
    with open(out_path, "w", encoding="utf-8") as g:
        for fp in sorted(glob.glob(parquet_glob)):
            t = pq.read_table(fp)
            cols = t.column_names
            idc = "_id" if "_id" in cols else "id"
            d = t.to_pydict()
            for i in range(t.num_rows):
                q = (d["text"][i] or "").replace("\t", " ").replace("\n", " ")
                g.write(f"{d[idc][i]}\t{q}\n")
                n += 1
    print(f"  queries.tsv: {n} queries -> {out_path}")


def write_qrels_parquet(parquet_glob: str, out_path: str):
    n = 0
    with open(out_path, "w", encoding="utf-8") as g:
        for fp in sorted(glob.glob(parquet_glob)):
            t = pq.read_table(fp)
            d = t.to_pydict()
            for i in range(t.num_rows):
                g.write(f"{d['qid'][i]}\t0\t{d['pid'][i]}\t{int(d['score'][i])}\n")
                n += 1
    print(f"  qrels.tsv: {n} rows -> {out_path}")


def write_qrels_tsv(tsv_glob: str, out_path: str):
    n = 0
    with open(out_path, "w", encoding="utf-8") as g:
        for fp in sorted(glob.glob(tsv_glob)):
            with open(fp, encoding="utf-8") as f:
                header = f.readline()
                if not header.lower().startswith("query"):
                    # 没有表头的情况：原样写入
                    g.write(f"{header.rstrip().split()[0]}\t0\t{header.rstrip().split()[1]}\t{int(float(header.split()[2]))}\n")
                for line in f:
                    p = line.rstrip("\n").split("\t")
                    if len(p) < 3:
                        continue
                    g.write(f"{p[0]}\t0\t{p[1]}\t{int(float(p[2]))}\n")
                    n += 1
    print(f"  qrels.tsv: {n} rows -> {out_path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--queries", required=True)
    ap.add_argument("--qrels-parquet", default=None)
    ap.add_argument("--qrels-tsv", default=None)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    print(f"[{args.name}] convert")
    os.makedirs(args.out, exist_ok=True)
    write_corpus(args.corpus, os.path.join(args.out, "corpus.tsv"))
    write_queries(args.queries, os.path.join(args.out, "queries.tsv"))
    if args.qrels_parquet:
        write_qrels_parquet(args.qrels_parquet, os.path.join(args.out, "qrels.tsv"))
    if args.qrels_tsv:
        write_qrels_tsv(args.qrels_tsv, os.path.join(args.out, "qrels.tsv"))


if __name__ == "__main__":
    main()
