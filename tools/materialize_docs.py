#!/usr/bin/env python3
"""把 corpus.tsv / queries.tsv / qrels.tsv 物化成"asset-engine 可扫描的文档目录"。

  <out>/docs/<prefix>/<docid>.md   每个 doc 一个文件：首行 # 标题，空行后正文
  <out>/eval/queries.tsv           （拷贝）
  <out>/eval/qrels.tsv             （拷贝）
  <out>/manifest.csv               filename, docid, title, chars

用法：
  python3 tools/materialize_docs.py \
      --corpus datasets/beir-nfcorpus/corpus.tsv \
      --queries datasets/beir-nfcorpus/queries.tsv \
      --qrels datasets/beir-nfcorpus/qrels.tsv \
      --dataset beir-nfcorpus --out assetroot/beir-nfcorpus
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
import shutil
import urllib.parse


def safe_name(docid: str) -> str:
    s = urllib.parse.quote(docid, safe="")
    if len(s) > 120:
        s = s[:60] + "_" + hashlib.sha1(docid.encode()).hexdigest()[:10]
    return s


def materialize_corpus(corpus_tsv: str, out: str, limit: int = 0) -> tuple[int, str]:
    """Write `<out>/docs/<prefix>/<docid>.md` + `manifest.csv`; return
    (n_docs, docs_dir). The reusable core — run_eval.py auto-materializes
    a dataset directory through it (the corpus-type trap: a dataset dir
    scanned directly indexes manifest rows, not documents)."""
    docs_dir = os.path.join(out, "docs")
    os.makedirs(docs_dir, exist_ok=True)
    man_path = os.path.join(out, "manifest.csv")
    n = 0
    with open(corpus_tsv, encoding="utf-8") as f, open(man_path, "w", encoding="utf-8", newline="") as mf:
        w = csv.writer(mf)
        w.writerow(["filename", "docid", "title", "chars"])
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) < 3:
                continue
            docid, title, text = p[0], p[1], p[2]
            name = safe_name(docid) + ".md"
            pref = name[0].lower() if name[0].isalnum() else "_"
            sub = os.path.join(docs_dir, pref)
            os.makedirs(sub, exist_ok=True)
            rel = os.path.join("docs", pref, name)
            with open(os.path.join(out, rel), "w", encoding="utf-8") as g:
                if title:
                    g.write(f"# {title}\n\n")
                g.write(text + "\n")
            w.writerow([rel, docid, title, len(text)])
            n += 1
            if limit and n >= limit:
                break
    return n, docs_dir


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--queries", required=True)
    ap.add_argument("--qrels", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0, help="只物化前 N 篇（按 corpus.tsv 顺序）")
    args = ap.parse_args()

    eval_dir = os.path.join(args.out, "eval")
    os.makedirs(eval_dir, exist_ok=True)
    n, docs_dir = materialize_corpus(args.corpus, args.out, args.limit)
    shutil.copy(args.queries, os.path.join(eval_dir, "queries.tsv"))
    if args.limit:
        # 只保留已物化文档的 qrels，避免评测时出现"文档不在语料里"
        kept_ids = set()
        with open(man_path, encoding="utf-8") as mf:
            r = csv.DictReader(mf)
            for row in r:
                kept_ids.add(row["docid"])
        kept = 0
        with open(args.qrels, encoding="utf-8") as f, \
                open(os.path.join(eval_dir, "qrels.tsv"), "w", encoding="utf-8") as g:
            for line in f:
                p2 = line.rstrip("\n").split("\t")
                if len(p2) == 4 and p2[2] in kept_ids:
                    g.write(line if line.endswith("\n") else line + "\n")
                    kept += 1
        print(f"qrels filtered to {kept} rows for {len(kept_ids)} materialized docs")
    else:
        shutil.copy(args.qrels, os.path.join(eval_dir, "qrels.tsv"))
    with open(os.path.join(args.out, "README.md"), "w", encoding="utf-8") as g:
        g.write(f"# assetroot: {args.dataset}\n\n"
                f"- `docs/`: {n} 个 .md 文件（每个 doc 一个文件，按首字符分桶）\n"
                f"- `eval/queries.tsv` / `eval/qrels.tsv`: 与 `datasets/` 同源\n"
                f"- `manifest.csv`: filename → docid / title\n\n"
                f"用 asset-engine 建立索引：\n\n"
                f"```sh\n"
                f"ae init --db /tmp/{args.dataset}.db\n"
                f"ae root add corpus {os.path.abspath(args.out)}/docs\n"
                f"ae scan --all\n"
                f"ae search --query '...' --limit 5\n"
                f"```\n")
    print(f"materialized {n} docs -> {docs_dir}")


if __name__ == "__main__":
    main()
