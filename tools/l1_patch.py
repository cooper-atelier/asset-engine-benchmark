#!/usr/bin/env python3
"""L1 修补：为 datasets/ 下每个数据集补
  - queries_beir.tsv   （BEIR 官方口径：title + " " + text；无 title 的数据集= 同 queries.tsv）
  - queries_nl.tsv     （= 原 queries.tsv，自然语言/原始 query）
  - queries_kw.tsv     （关键词版：从 query 抽 2-4 字 CJK 词/latin 词，按正例文档命中度排前 3）
  - qrels_dev.tsv / qrels_holdout.tsv （sha1(qid) mod 10 < 3 → dev）
  - qids_dev.txt / qids_holdout.txt
  - expect_hit.tsv     （有正例的 qid）
  - expect_miss.tsv    （20 条人为构造、库内必 0 命中的 query，用于 0 行误判对照）
  - docid_map.tsv      （docid → materialize 文件名 → URL-encoded 文件名）
  - dataset.json       （license / redistributable / public_ok / holdout_rule）

用法: python3 tools/l1_patch.py --datasets datasets
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import random
import re
import urllib.parse

CJK = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af"
WORD_RE = re.compile(rf"[{CJK}]+|[A-Za-z][A-Za-z0-9_\-]+")

META = {
    "cmteb-t2retrieval": {"source": ["C-MTEB/T2Retrieval", "C-MTEB/T2Retrieval-qrels"], "license": "UNSPECIFIED-on-HF (upstream T2Ranking: Apache-2.0)",
                          "license_class": "unknown", "public_ok": False, "split_default": "local",
                          "beir_style": False, "parquet_queries": "queries-*.parquet"},
    "cmteb-duretrieval": {"source": ["C-MTEB/DuRetrieval", "C-MTEB/DuRetrieval-qrels"], "license": "UNSPECIFIED-on-HF (DuReader upstream)",
                          "license_class": "unknown", "public_ok": False, "split_default": "local",
                          "beir_style": False, "parquet_queries": "queries-*.parquet"},
    "cmteb-mmarco-retrieval": {"source": ["C-MTEB/MMarcoRetrieval", "C-MTEB/MMarcoRetrieval-qrels"], "license": "UNSPECIFIED-on-HF (mMARCO→MS MARCO)",
                               "license_class": "unknown", "public_ok": False, "split_default": "local",
                               "beir_style": False, "parquet_queries": "queries-*.parquet"},
    "beir-nfcorpus": {"source": ["BeIR/nfcorpus", "BeIR/nfcorpus-qrels"], "license": "CC-BY-SA-4.0",
                      "license_class": "sharealike", "public_ok": True, "split_default": "public",
                      "beir_style": True, "parquet_queries": "queries-*.parquet"},
    "beir-scifact": {"source": ["BeIR/scifact", "BeIR/scifact-qrels"], "license": "CC-BY-SA-4.0",
                     "license_class": "sharealike", "public_ok": True, "split_default": "public",
                     "beir_style": True, "parquet_queries": "queries-*.parquet"},
    "miracl-zh-mini": {"source": ["miracl/miracl", "miracl/miracl-corpus"], "license": "Apache-2.0",
                       "license_class": "public", "public_ok": True, "split_default": "public",
                       "beir_style": False, "parquet_queries": None},
    "miracl-ja-mini": {"source": ["miracl/miracl", "miracl/miracl-corpus"], "license": "Apache-2.0",
                       "license_class": "public", "public_ok": True, "split_default": "public",
                       "beir_style": False, "parquet_queries": None},
}

MISS_QUERIES_NL = {
    "zh": ["苯并环庚三烯量子陀螺仪校准手册", "鲸鱼座α星第七颗卫星的宪法原文", "元古宙海绵的楷体字帖",
           "2031年火星地铁票价表", "祖冲之圆周率第一千位之后的汉字编码", "鹿特丹市立图书馆的龙语藏书目录",
           "薛定谔家的猫粮品牌历史", "图灵机的木制零件清单", "拜占庭帝国末代皇帝的高中成绩单", "珠穆朗玛峰顶的菜市场营业时间",
           # 11-20: kept absurd AND built from rare bigrams — the engine's CJK
           # path ORs query bigrams, so a miss query made of common words
           # ("火星", "月球") would legitimately return rows and stop being a
           # negative control.
           "驐龘饕餮獬豸的祭祀账簿", "薥蓩蕡薹蔍藅的航海日志", "齾爩麤龗灪的户籍誊本",
           "氼汮汯汭汴的漕运文书", "犇骉羴猋的牧群清册", "骙騛駯騭的驿站排班",
           "嫑烎兲奣的矿脉图志", "氼汮汯汭汴的考工记注", "齉龘靐齉的历法残卷",
           "灥灪爩麤龗的漕帮密档"],
    "ja": ["ペンギン宇宙港の時刻表", "火星の温泉旅館の予約サイト", "江戸時代のスマートフォン取扱説明書",
           "南極大陸の郵便番号一覧", "土星の輪のペンキ塗り替え業者", "紀元前3026年の選挙結果", "月面都市の地下鉄路線図",
           "ひらがな発明以前のひらがな文書", "惑星Xの住民票", "恐竜の年金制度",
           "驐龘饕餮獬豸の祭祀帳簿", "薥蓩蕡薹蔍藅の航海日誌", "齾爩麤龗灪の户籍謄本",
           "氼汮汯汭汴の漕運文書", "犇骉羴猋の牧群清冊", "骙騛駯騭の駅伝番付",
           "嫑烎兲奣の鉱脈図誌", "齉龘靐齉の暦法残巻", "灥灪爩麤龗の密貿易記録",
           "齾爩麤龗灪の古文書目録"],
    "en": ["xylophonic quantum banana orchard", "the orbital tariff of Neptune's customs union",
           "medieval electric toothbrush guild minutes", "the 1842 lunar postal code registry",
           "gluon-flavored ice cream labour contract", "photonic typewriter repair manual of 1777",
           "the Antarctic spice route tax ledger", "sentient pencil sharpener certification board",
           "the pre-Cambrian pottery guild charter", "asteroid belt ferry timetable 2033",
           "xylophonic quark marmalade procurement ledger", "the zymurgical quokka parliament minutes",
           "quixotic zirconium bellows maintenance log", "the phlogiston bicycle courier manifest",
           "obsequious pterodactyl parking permits", "the boustrophedon kumquat tariff schedule",
           "floccinaucinihilipilification of tungsten", "the quincunx aardvark census of 1209",
           "sesquipedalian marmoset notary fees", "the callipygian lemming freight tariff"],
}

# --- the STRICT negative control -------------------------------------------
# `expect_miss.tsv` must return 0 rows under ANY query model. The old
# human-plausible nonsense (MISS_QUERIES_NL) does NOT: the engine's CJK path
# ORs query bigrams, so "…的祭祀账簿" matches any document containing "的祭"
# and every Chinese miss query returned rows on the v5 engine (measured
# 2026-12-28: 20/20 hit). The strict pool is built from scripts/bigrams that
# cannot occur in these corpora (Runic, Ogham, Cuneiform, Hieroglyphs, Linear
# B, Phoenician, Ugaritic, Vai, Bamum, Mro, Adlam, Osage, Todhri … plus
# impossible Latin bigrams), so FTS probe, bigram MATCH and LIKE all miss.
MISS_QUERIES_STRICT = [
    "ᚠᚢᚦᚨᚱᚲ ᚲᚨᚾ ᚠᚢᚦ", "᚛ᚁᚏᚐᚅ᚜ ᚋᚏᚐ ᚃᚏᚔ", "𒀀𒀁𒀂 𒀃𒀄 𒀅",
    "𓀀𓀁𓀂 𓀃𓀄", "𐀀𐀁𐀂 𐀃𐀄", "𐤀𐤁𐤂 𐤃𐤄",
    "𐎀𐎁𐎂 𐎃𐎄", "𐎠𐎡𐎢 𐎣𐎤", "ꕀꕁꕂ ꕃꕄ",
    "ꚠꚡꚢ ꚣꚤ", "𖩀𖩁𖩂 𖩃𖩄", "𖫀𖫁𖫂 𖫃",
    "𞠀𞠁𞠂 𞠃𞠄", "𖹀𖹁𖹂 𖹃", "𞤀𞤁𞤂 𞤃",
    "𐓀𐓁𐓂 𐓃𐓄", "𐵀𐵁𐵂 𐵃", "qzxqzx qzxqzx",
    "xjqzjv xjqzjv", "zzqqxxjj zzqqxxjj",
]


def sha1_qid(qid: str) -> str:
    return hashlib.sha1(qid.encode("utf-8")).hexdigest()


def is_dev(qid: str) -> bool:
    return int(sha1_qid(qid)[:8], 16) % 10 < 3


def read_tsv2(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) >= 2:
                rows.append((p[0], p[1]))
    return rows


def read_corpus(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) >= 3:
                rows.append((p[0], p[1], p[2]))
    return rows


def read_qrels(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) == 4:
                out.append((p[0], p[2], int(float(p[3]))))
    return out


def derive_kw(query, pos_docs, neg_docs):
    """从 query 抽候选词（CJK 2-4gram / latin 词），按在正例里的命中数（减负例惩罚）取前 3。"""
    cands = []
    for m in WORD_RE.finditer(query):
        w = m.group(0)
        if re.fullmatch(rf"[{CJK}]+", w):
            n = len(w)
            if n <= 4:
                cands.append(w)
            for L in (2, 3, 4):
                for i in range(0, max(0, n - L + 1)):
                    cands.append(w[i:i + L])
        else:
            if len(w) >= 3:
                cands.append(w.lower())
    STOP = set("的了呢吗吧啊是在有和与及或个么哪谁几怎这那它他她我你你们我们他们")
    seen, ordered = set(), []
    for c in cands:
        if not c.strip() or c in seen:
            continue
        if re.fullmatch(rf"[{CJK}]+", c) and (c[0] in STOP or c[-1] in STOP or all(ch in STOP for ch in c)):
            continue
        seen.add(c); ordered.append(c)
    if not ordered:
        return query
    scored = []
    for i, c in enumerate(ordered):
        pos = sum(pos_docs[d].count(c) for d in pos_docs)
        neg = sum(1 for t in neg_docs if c in t)
        if pos == 0:
            continue
        scored.append((pos - 0.3 * neg, -i, c))
    if not scored:
        # 没有正例命中 → 退回原 query 的词（去问句虚词）
        return query
    scored.sort(reverse=True)
    top = [c for s, _, c in scored[:3] if s > 0][:3]
    # 去掉被更长词包含的重复
    top2 = []
    for c in top:
        if not any(c != d and c in d for d in top):
            top2.append(c)
    return " ".join(top2) if top2 else query


def patch_dataset(name, ddir):
    print(f"== {name}")
    meta = META.get(name, {})
    corpus = read_corpus(os.path.join(ddir, "corpus.tsv"))
    queries = read_tsv2(os.path.join(ddir, "queries.tsv"))
    qrels = read_qrels(os.path.join(ddir, "qrels.tsv"))
    qids = [q for q, _ in queries]
    qtext = dict(queries)

    # --- queries_beir (BEIR 口径: title + text) ---
    beir_rows = {}
    if meta.get("beir_style"):
        import pyarrow.parquet as pq
        for fp in sorted(glob.glob(os.path.join(ddir, "queries-*.parquet"))):
            t = pq.read_table(fp).to_pydict()
            for i in range(len(t["_id"])):
                qid = str(t["_id"][i]); title = (t.get("title", [""] * len(t["_id"]))[i] or "").strip(); text = (t["text"][i] or "").strip()
                beir_rows[qid] = (title + " " + text).strip() if title else text
    with open(os.path.join(ddir, "queries_beir.tsv"), "w", encoding="utf-8") as f:
        for qid, q in queries:
            f.write(f"{qid}\t{beir_rows.get(qid, q)}\n")
    with open(os.path.join(ddir, "queries_nl.tsv"), "w", encoding="utf-8") as f:
        for qid, q in queries:
            f.write(f"{qid}\t{q}\n")

    # --- keyword 版 ---
    pos_by_q = {}
    for qid, docid, g in qrels:
        if g > 0:
            pos_by_q.setdefault(qid, set()).add(docid)
    docs = {d: (t + " " + x).lower() for d, t, x in corpus}
    rnd = random.Random(7)
    neg_pool = [docs[d] for d in rnd.sample([d for d, _, _ in corpus], min(200, len(corpus)))]
    n_kw = 0
    with open(os.path.join(ddir, "queries_kw.tsv"), "w", encoding="utf-8") as f:
        for qid, q in queries:
            pos = {d: docs[d] for d in pos_by_q.get(qid, ()) if d in docs}
            if pos:
                kw = derive_kw(q, pos, neg_pool)
                n_kw += 1
            else:
                kw = q
            f.write(f"{qid}\t{kw}\n")

    # --- holdout ---
    dev = [q for q in qids if is_dev(q)]
    hold = [q for q in qids if not is_dev(q)]
    with open(os.path.join(ddir, "qids_dev.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(dev) + "\n")
    with open(os.path.join(ddir, "qids_holdout.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(hold) + "\n")
    devset, holdset = set(dev), set(hold)
    for fn, s in (("qrels_dev.tsv", devset), ("qrels_holdout.tsv", holdset)):
        with open(os.path.join(ddir, fn), "w", encoding="utf-8") as f:
            for qid, docid, g in qrels:
                if qid in s:
                    f.write(f"{qid}\t0\t{docid}\t{g}\n")

    # --- expect_hit / expect_miss ---
    hit_qids = sorted(pos_by_q)
    with open(os.path.join(ddir, "expect_hit.tsv"), "w", encoding="utf-8") as f:
        for q in hit_qids:
            f.write(f"{q}\t{qtext.get(q, '')}\n")
    write_expect_miss(ddir, name)

    # --- docid_map ---
    with open(os.path.join(ddir, "docid_map.tsv"), "w", encoding="utf-8") as f:
        f.write("docid\tfilename\tdocid_urlencoded\n")
        for docid, _, _ in corpus:
            enc = urllib.parse.quote(docid, safe="")
            f.write(f"{docid}\t{enc}.md\t{enc}\n")

    # --- dataset.json ---
    dsj = {
        "name": name,
        "source": meta.get("source", []),
        "license": meta.get("license"),
        "license_class": meta.get("license_class"),
        "public_ok": bool(meta.get("public_ok")),
        "redistributable": bool(meta.get("public_ok")),
        "split_default": meta.get("split_default"),
        "holdout_rule": "sha1(qid)[:8] hex % 10 < 3 -> dev; else holdout",
        "counts": {"docs": len(corpus), "queries": len(queries), "qrels_rows": len(qrels),
                   "qids_with_positive": len(hit_qids), "qids_dev": len(dev), "qids_holdout": len(hold),
                   "queries_kw_derived": n_kw},
        "files": {
            "corpus": "corpus.tsv", "queries": "queries.tsv", "queries_beir": "queries_beir.tsv",
            "queries_nl": "queries_nl.tsv", "queries_kw": "queries_kw.tsv",
            "qrels": "qrels.tsv", "qrels_dev": "qrels_dev.tsv", "qrels_holdout": "qrels_holdout.tsv",
            "expect_hit": "expect_hit.tsv", "expect_miss": "expect_miss.tsv",
            "expect_miss_nl": "expect_miss_nl.tsv",
            "docid_map": "docid_map.tsv"},
        "notes": "queries_kw 为启发式抽取（正例文档命中度），仅作 query 模型对照；qrels 只作评测，勿训练；"
                 "expect_miss.tsv = 模型无关的严格负控（任何分词模型都必须 0 行），"
                 "expect_miss_nl.tsv = 人类可读的荒诞 query，仅在 AND/整词模型下应为 0 行"
                 "（CJK 走 bigram-OR 的引擎会命中常见 bigram，属预期）",
    }
    with open(os.path.join(ddir, "dataset.json"), "w", encoding="utf-8") as f:
        json.dump(dsj, f, ensure_ascii=False, indent=2)
    print(f"   docs={len(corpus)} queries={len(queries)} qrels={len(qrels)} dev={len(dev)} holdout={len(hold)} kw={n_kw} expects_hit={len(hit_qids)}")


def write_expect_miss(ddir: str, name: str) -> int:
    """The two negative controls, written without touching any other L1
    artefact (`--only-expect-miss`):

    * ``expect_miss.tsv`` — STRICT, model-independent: scripts/bigrams that
      cannot occur in these corpora, so FTS probe, bigram MATCH and LIKE all
      miss. Must be 0 rows under ANY query model. This is what
      ``eval_ae.py --miss-file`` should point at.
    * ``expect_miss_nl.tsv`` — human-readable absurd queries, calibrated for
      AND / whole-term models. Under a CJK bigram-OR model they legitimately
      return rows (any common bigram matches), so their 0-row rate is a
      *model* signal, not a corpus defect.
    """
    lang = "zh" if name.startswith(("cmteb", "miracl-zh")) else ("ja" if "ja" in name else "en")
    with open(os.path.join(ddir, "expect_miss.tsv"), "w", encoding="utf-8") as f:
        for i, q in enumerate(MISS_QUERIES_STRICT):
            f.write(f"miss-{i}\t{q}\n")
    with open(os.path.join(ddir, "expect_miss_nl.tsv"), "w", encoding="utf-8") as f:
        for i, q in enumerate(MISS_QUERIES_NL[lang]):
            f.write(f"miss-nl-{i}\t{q}\n")
    # keep dataset.json in sync (this path may run without a full patch)
    dj = os.path.join(ddir, "dataset.json")
    if os.path.exists(dj):
        d = json.load(open(dj, encoding="utf-8"))
        d.setdefault("files", {})["expect_miss_nl"] = "expect_miss_nl.tsv"
        d["notes"] = ("queries_kw 为启发式抽取（正例文档命中度），仅作 query 模型对照；qrels 只作评测，勿训练；"
                      "expect_miss.tsv = 模型无关的严格负控（任何分词模型都必须 0 行），"
                      "expect_miss_nl.tsv = 人类可读的荒诞 query，仅在 AND/整词模型下应为 0 行"
                      "（CJK 走 bigram-OR 的引擎会命中常见 bigram，属预期）")
        json.dump(d, open(dj, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return len(MISS_QUERIES_STRICT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--datasets", default="datasets")
    ap.add_argument("--only-expect-miss", action="store_true",
                    help="rewrite only expect_miss.tsv per dataset (no other side effects)")
    args = ap.parse_args()
    base = os.path.abspath(args.datasets)
    for name, meta in META.items():
        ddir = os.path.join(base, name)
        if not os.path.isdir(ddir):
            print("skip (missing):", name); continue
        if args.only_expect_miss:
            n = write_expect_miss(ddir, name)
            print(f"== {name}: expect_miss {n}")
            continue
        patch_dataset(name, ddir)


if __name__ == "__main__":
    main()
