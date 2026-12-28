#!/usr/bin/env python3
"""把 MIRACL 的全量语料 shard 压成一个"可评测小语料"：
  所有 dev qrels 里被判定过的文档（含正例与 0 分负例）
  + 固定随机种子抽出的 N 条干扰文档。

输出（在 --out 指定的 miracl 目录下）:
  mini_corpus.<lang>.jsonl.gz     每行 {"docid","title","text"}
  qrels.<lang>.dev.mini.tsv       与原 qrels 同格式 (qid 0 docid score)
  mini_stats.<lang>.json          覆盖率统计（正例文档命中率、查询覆盖率等）

用法:
  python3 tools/build_miracl_mini.py --lang zh \
      --shards-glob '_tmp_miracl_zh/docs-*.jsonl.gz' \
      --out datasets/miracl --distractors 50000 --seed 20261227
"""
from __future__ import annotations

import argparse
import glob
import gzip
import json
import os
import random
import time


def read_tsv(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if line:
                yield line.split("\t")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", required=True, choices=["zh", "ja", "en"])
    ap.add_argument("--shards-glob", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--distractors", type=int, default=50000)
    ap.add_argument("--seed", type=int, default=20261227)
    args = ap.parse_args()

    topics_path = os.path.join(args.out, f"topics.miracl-v1.0-{args.lang}-dev.tsv")
    qrels_path = os.path.join(args.out, f"qrels.miracl-v1.0-{args.lang}-dev.tsv")

    queries = {}
    with open(topics_path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            qid, q = line.split("\t", 1)
            queries[qid] = q

    judged, positives = set(), set()
    qrels_rows = []
    with open(qrels_path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) != 4:
                continue
            qid, _, docid, score = p
            qrels_rows.append((qid, docid, int(score)))
            judged.add(docid)
            if int(score) > 0:
                positives.add(docid)

    shards = sorted(glob.glob(args.shards_glob))
    if not shards:
        raise SystemExit(f"no shards match {args.shards_glob}")

    found_judged = {}
    reservoir = []           # 随机抽样干扰文档
    seen_n = 0
    t0 = time.time()
    for sp in shards:
        with gzip.open(sp, "rt", encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                did = d["docid"]
                if did in judged:
                    found_judged[did] = d
                else:
                    seen_n += 1
                    if len(reservoir) < args.distractors:
                        reservoir.append(d)
                    else:
                        j = random.randint(0, seen_n - 1)
                        if j < args.distractors:
                            reservoir[j] = d
        print(f"  scanned {os.path.basename(sp)}  judged_found={len(found_judged)}/{len(judged)}  "
              f"seen={seen_n}  {time.time()-t0:.0f}s", flush=True)

    found_positive = {d for d in positives if d in found_judged}
    qids_all = set(queries)
    qids_pos = {q for q, d, s in qrels_rows if s > 0 and d in found_judged}

    # 输出 mini corpus
    out_corpus = os.path.join(args.out, f"mini_corpus.{args.lang}.jsonl.gz")
    docs = list(found_judged.values()) + reservoir
    docs.sort(key=lambda x: x["docid"])
    with gzip.open(out_corpus, "wt", encoding="utf-8", compresslevel=6) as g:
        for d in docs:
            g.write(json.dumps({"docid": d["docid"], "title": d.get("title", ""), "text": d.get("text", "")},
                               ensure_ascii=False) + "\n")

    # 输出 mini qrels（只保留 mini corpus 里存在的 docid）
    mini_ids = {d["docid"] for d in docs}
    out_qrels = os.path.join(args.out, f"qrels.{args.lang}.dev.mini.tsv")
    kept = 0
    with open(out_qrels, "w", encoding="utf-8") as g:
        for qid, docid, score in qrels_rows:
            if docid in mini_ids:
                g.write(f"{qid}\t0\t{docid}\t{score}\n")
                kept += 1

    stats = {
        "lang": args.lang,
        "seed": args.seed,
        "distractors": args.distractors,
        "queries_total": len(qids_all),
        "queries_with_positive_in_mini": len(qids_pos),
        "judged_docs": len(judged),
        "judged_docs_found": len(found_judged),
        "positive_docs": len(positives),
        "positive_docs_found": len(found_positive),
        "qrels_rows_total": len(qrels_rows),
        "qrels_rows_kept": kept,
        "mini_corpus_docs": len(docs),
        "mini_corpus_bytes": os.path.getsize(out_corpus),
        "query_coverage": round(len(qids_pos) / max(1, len(qids_all)), 4),
        "positive_doc_coverage": round(len(found_positive) / max(1, len(positives)), 4),
        "shards": [os.path.basename(s) for s in shards],
    }
    with open(os.path.join(args.out, f"mini_stats.{args.lang}.json"), "w", encoding="utf-8") as g:
        json.dump(stats, g, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
