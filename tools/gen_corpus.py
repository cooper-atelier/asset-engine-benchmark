#!/usr/bin/env python3
"""eval/gen_corpus.py — a deterministic synthetic eval set.

    python eval/gen_corpus.py --out DIR --queries queries.tsv
        --qrels qrels.tsv [--docs 200] [--queries-n 20] [--seed 7]

Seeded: N docs (CJK + EN, 3-8 sentences from a shared word pool) and M
queries whose text is drawn from their positives' content words — the
positives are findable by construction, so the harness's numbers
measure the engine, not luck. Grades: 2 for the primary positive, 1 for
the rest. Output: one .md per doc under DIR + the two TSVs.

This is the CI/smoke set. The public retrieval sets (miracl-zh-mini,
beir-scifact) and the local latency profile (cmteb-t2retrieval) are
described in eval/README.md.
"""

from __future__ import annotations

import argparse
import random
from pathlib import Path

# The shared pool — query terms and doc words come from the same place,
# so every query's positives contain its terms verbatim.
CJK_WORDS = [
    "哥特", "教堂", "玫瑰", "窗", "大学", "石头", "拱顶", "回廊", "羊皮纸",
    "泥金", "印章", "蜡封", "契约", "学校", "学生", "教师", "课堂", "算术",
    "几何", "音乐", "诗歌", "学位", "法人", "行会", "抄本", "修道院", "国王",
    "肖像", "手稿", "地图", "历法", "占星", "建筑", "雕塑", "壁画", "乐谱",
]
EN_WORDS = [
    "gothic", "cathedral", "window", "university", "stone", "vault",
    "cloister", "parchment", "illumination", "seal", "wax", "contract",
    "school", "student", "teacher", "lecture", "arithmetic", "geometry",
    "music", "poetry", "degree", "guild", "manuscript", "abbey", "king",
    "portrait", "codex", "map", "calendar", "astrology", "architecture",
    "sculpture", "fresco", "score", "transept", "rose",
]


def gen_doc(rnd: random.Random, lang: str) -> list[str]:
    pool = CJK_WORDS if lang == "zh" else EN_WORDS
    n_words = rnd.randint(6, 14)
    words = [rnd.choice(pool) for _ in range(n_words)]
    sentences = []
    for i in range(0, len(words), 4):
        chunk = words[i:i + 4]
        sentences.append(" ".join(chunk) if lang == "en" else "".join(chunk))
    return words, sentences


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="corpus dir")
    ap.add_argument("--queries", required=True)
    ap.add_argument("--qrels", required=True)
    ap.add_argument("--docs", type=int, default=200)
    ap.add_argument("--queries-n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)

    rnd = random.Random(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    docs: list[tuple[str, list[str], str]] = []   # docid, words, text
    for i in range(args.docs):
        docid = f"doc_{i:04d}"
        lang = "zh" if i % 2 == 0 else "en"
        words, sentences = gen_doc(rnd, lang)
        text = "\n".join(sentences) + "\n"
        (out / f"{docid}.md").write_text(text, encoding="utf-8")
        docs.append((docid, words, text))

    q_lines, r_lines = [], []
    for qi in range(args.queries_n):
        # 1-3 positives; the query text = 2-4 distinct content words
        # drawn from ONE anchor doc — the union of the picks' words was
        # not answerable (no single doc contained them all, and the
        # strict AND membership exposed it: 4/8 smoke queries zero-rowed
        # once the branch-B membership hole closed)
        npick = rnd.randint(1, 3)
        picks = rnd.sample(docs, npick)
        anchor_words = sorted(set(picks[0][1]))
        q_terms = rnd.sample(anchor_words, min(rnd.randint(2, 4),
                                               len(anchor_words)))
        qid = f"q{qi:02d}"
        q_lines.append(f"{qid}\t{' '.join(q_terms)}")
        for gi, (docid, _words, _t) in enumerate(picks):
            r_lines.append(f"{qid}\t0\t{docid}\t{2 if gi == 0 else 1}")

    Path(args.queries).write_text("\n".join(q_lines) + "\n", encoding="utf-8")
    Path(args.qrels).write_text("\n".join(r_lines) + "\n", encoding="utf-8")
    print(f"{args.docs} docs -> {out} | {args.queries_n} queries -> "
          f"{args.queries} / {args.qrels}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())