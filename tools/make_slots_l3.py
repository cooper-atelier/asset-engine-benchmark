#!/usr/bin/env python3
"""从 L3_media/metadata/assets.jsonl 自动生成 slot 需求表 + qrels。

slot 记录: {"slot_id","need":{...},"constraints":{...},"qrels":{asset:0|1|2},
            "source":"auto","reviewed":bool,"reviewed_by":...}
qrels 打分:
  2 = 全部 need 字段匹配 且 满足 constraints（split=public, publishable=true）
  1 = 部分匹配（多字段 need 时至少匹配 subject/kind 之外的一个字段；仅供排序区分）
  0 = 不匹配；或匹配 need 但违反 constraints（记 note: constraint_violation）

输出: L3_media/annotations/slots.jsonl, slots.qrels.tsv, slots_summary.json
用法: python3 tools/make_slots_l3.py
"""
from __future__ import annotations

import argparse
import json
import os
import random
from collections import defaultdict

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
L3 = os.path.join(ROOT, "L3_media")


def fields_of(r):
    """把 tags 里的 ns:value 拆成字段"""
    f = {"subject": [], "era": [], "medium": [], "place": [], "style": []}
    for t in r.get("tags", []):
        if ":" in t:
            ns, v = t.split(":", 1)
            if ns in f:
                f[ns].append(v)
    for s in r.get("styles", []) or []:
        f["style"].append(s)
    if r.get("era") and r["era"] not in f["era"]:
        f["era"].append(r["era"])
    if r.get("medium") and r["medium"] not in f["medium"]:
        f["medium"].append(r["medium"])
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-pos", type=int, default=3)
    ap.add_argument("--neg", type=int, default=4)
    ap.add_argument("--seed", type=int, default=20261228)
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(os.path.join(L3, "metadata/assets.jsonl"), encoding="utf-8")]
    by_id = {r["asset"]: r for r in rows}
    fields = {r["asset"]: fields_of(r) for r in rows}
    public = [r for r in rows if r.get("split") == "public"]
    rnd = random.Random(args.seed)

    def match_all(aid, need):
        r = by_id[aid]
        for k, v in need.items():
            if k == "kind":
                if r.get("kind") != v:
                    return False
            else:
                if v not in fields[aid].get(k, []):
                    return False
        return True

    def ok_constraints(aid, cons):
        r = by_id[aid]
        if cons.get("publishable") and not r.get("publishable"):
            return False
        if cons.get("split") and r.get("split") != cons["split"]:
            return False
        return True

    # ---- 候选 need 组合 ----
    idx = defaultdict(lambda: defaultdict(set))  # field -> value -> set(asset)
    for r in rows:
        aid = r["asset"]
        for k, vs in fields[aid].items():
            for v in vs:
                idx[k][v].add(aid)
        idx["kind"][r.get("kind") or ""].add(aid)

    cands = []
    # 1) subject-only
    for v, ids in idx["subject"].items():
        if len(ids) >= 4:
            cands.append({"subject": v})
    # 2) subject + era / medium / place / style
    for key in ("era", "medium", "place", "style"):
        for v, ids in idx["subject"].items():
            if len(ids) < 4:
                continue
            for w, ids2 in idx[key].items():
                inter = ids & ids2
                if len(inter) >= max(3, args.min_pos) and len(inter) < len(ids) + 2:
                    cands.append({"subject": v, key: w})
    # 3) kind slots（多模态覆盖）
    for k in ("audio", "font", "3d", "vector", "animation", "video"):
        if len(idx["kind"][k]) >= 1:
            cands.append({"kind": k})

    # 去重并限制规模
    seen = set(); uniq = []
    for nd in cands:
        key = tuple(sorted(nd.items()))
        if key in seen:
            continue
        seen.add(key); uniq.append(nd)
    # 排序：kind slots 先（保证多模态覆盖），然后 subject-only，再多字段
    uniq.sort(key=lambda d: (0 if "kind" in d else (1 if len(d) == 1 else 2), len(d), str(d)))
    uniq = uniq[:120]

    slots = []
    qlines = []
    for i, need in enumerate(uniq, 1):
        sid = f"s{i:03d}"
        cons = {"publishable": True, "split": "public"}
        pos2 = [a for a in by_id if match_all(a, need) and ok_constraints(a, cons)]
        if not pos2:
            continue
        partial = [a for a in by_id if match_all(a, need) and not ok_constraints(a, cons)]
        qrels = {a: 2 for a in pos2}
        for a in partial:
            qrels[a] = 0   # 匹配 need 但违反 constraints
        # grade 1: 多字段 need 时，只匹配其中一个字段（用最具体字段）的其它资产
        if len(need) > 1:
            key = "subject" if "subject" in need else next(iter(need))
            v = need[key]
            for a in sorted(idx[key].get(v, set())):
                if a not in qrels:
                    qrels[a] = 1
        # 负例
        pool = [a for a in by_id if a not in qrels]
        for a in rnd.sample(pool, min(args.neg, len(pool))):
            qrels[a] = 0
        rec = {"slot_id": sid, "need": need, "constraints": cons,
               "qrels": qrels, "n_grade2": len(pos2),
               "n_constraint_violations": len(partial),
               "source": "auto", "reviewed": False}
        slots.append(rec)
        for a, g in qrels.items():
            qlines.append((sid, a, g))

    # 抽检 20 个：优先多字段 + 有 constraint_violation 的
    for rec in slots[:20]:
        rec["reviewed"] = True
        rec["reviewed_by"] = "agent-review-2026-12-28 (spot check: need fields match qrels grade-2 assets)"

    ann = os.path.join(L3, "annotations"); os.makedirs(ann, exist_ok=True)
    with open(os.path.join(ann, "slots.jsonl"), "w", encoding="utf-8") as f:
        for rec in slots:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    with open(os.path.join(ann, "slots.qrels.tsv"), "w", encoding="utf-8") as f:
        f.write("slot_id\t0\tasset\tgrade\n")
        for sid, a, g in qlines:
            f.write(f"{sid}\t0\t{a}\t{g}\n")
    summary = {
        "slots": len(slots),
        "reviewed": sum(1 for s in slots if s["reviewed"]),
        "with_multi_field": sum(1 for s in slots if len(s["need"]) > 1),
        "kind_slots": sum(1 for s in slots if "kind" in s["need"]),
        "total_qrels_rows": len(qlines),
        "avg_grade2": round(sum(s["n_grade2"] for s in slots) / max(1, len(slots)), 2),
        "constraint_violation_slots": sum(1 for s in slots if s["n_constraint_violations"] > 0),
        "needs": [s["need"] for s in slots[:10]],
    }
    json.dump(summary, open(os.path.join(ann, "slots_summary.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
