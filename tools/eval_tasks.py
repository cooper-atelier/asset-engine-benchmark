#!/usr/bin/env python3
"""L3 任务级/指标级评测（对 asset-engine 的 L3_media 库，DB 由 apply_l3.py 建好）。

输出 L3_media/eval/eval_tasks.json，包含:
  slot_hit@10, slot_precision@10, slot_zero_rows / slot_total, slot_zero_rate,
  rights_coverage, publishable_filter_ok, checkout_credits_ok, sheet_ok,
  works_ok, kinds_present, facets_era_medium_license_ok, orient_filter_ok,
  missing_subject_zero_rows

用法: python3 tools/eval_tasks.py --db /tmp/ae_l3.db --ae /tmp/asset-engine/.venv/bin/ae
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
L3 = os.path.join(ROOT, "L3_media")


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def engine_rev(ae: str, override: str | None = None) -> str | None:
    """--engine-rev > $AE_REV > git HEAD of the ae checkout (-dirty when the
    working tree has changes)."""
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


def call(ae, db, args, timeout=180):
    p = subprocess.run([ae, "--db", db] + args, capture_output=True, text=True, timeout=timeout)
    try:
        j = json.loads(p.stdout)
    except Exception:
        j = None
    return p, j


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="/tmp/ae_l3.db")
    ap.add_argument("--ae", default=os.environ.get("AE_BIN", "ae"))
    ap.add_argument("--out", default=os.path.join(L3, "eval", "eval_tasks.json"))
    ap.add_argument("--slot-limit", type=int, default=0)
    ap.add_argument("--engine-rev", default=None,
                    help="engine revision label for the result (default: $AE_REV, else git HEAD of the ae checkout)")
    ap.add_argument("--l3-dir", default=L3,
                    help="the L3_media directory — pass the corpus checkout's "
                         "when running from the benchmark repo (which has no "
                         "L3_media of its own)")
    args = ap.parse_args()
    l3 = args.l3_dir

    rows = [json.loads(l) for l in open(os.path.join(l3, "metadata/assets.jsonl"), encoding="utf-8")]
    sha2asset = {r["sha256"]: r["asset"] for r in rows}
    by_asset = {r["asset"]: r for r in rows}

    slots = [json.loads(l) for l in open(os.path.join(l3, "annotations/slots.jsonl"), encoding="utf-8")]
    if args.slot_limit:
        slots = slots[: args.slot_limit]
    res = {}

    # ---------- 1) slot 检索 ----------
    hit, prec, zero = 0, [], 0
    for s in slots:
        need = s["need"]
        q = " ".join(str(v) for k, v in need.items() if k != "kind")
        cmd = ["search", "--query", q, "--limit", "10", "--json"]
        if "kind" in need:
            cmd += ["--kind", need["kind"]]
            cmd[cmd.index("--query") + 1] = q or ""
            if not q:
                cmd = cmd[:2] + cmd[4:] if False else cmd
        if not q:
            # 纯 kind slot：去掉 --query
            cmd = ["search", "--limit", "10", "--json", "--kind", need["kind"]]
        cmd += ["--publishable"]
        p, j = call(args.ae, args.db, cmd)
        got = []
        if j:
            for r in j.get("rows", []):
                a = sha2asset.get(r.get("sha256"))
                if a:
                    got.append(a)
        if not got:
            zero += 1
        qr = s.get("qrels", {})
        hits = sum(1 for a in got if qr.get(a) == 2)
        if hits > 0:
            hit += 1
        prec.append(hits / 10.0)
    res["slot_total"] = len(slots)
    res["slot_hit@10"] = round(hit / max(1, len(slots)), 4)
    res["slot_precision@10"] = round(sum(prec) / max(1, len(prec)), 4)
    res["slot_zero_rows"] = zero
    res["slot_zero_rate"] = round(zero / max(1, len(slots)), 4)

    # ---------- 2) missing subject → 0 行 ----------
    p, j = call(args.ae, args.db, ["search", "--query", "xylophonic quantum banana orchard", "--limit", "3", "--json"])
    res["missing_subject_zero_rows"] = 1 if (j is not None and len(j.get("rows") or []) == 0) else 0

    # ---------- 3) rights ----------
    p, j = call(args.ae, args.db, ["report", "rights", "--json"])
    res["rights_coverage_pct"] = (j or {}).get("coverage_pct")
    res["rights_assets"] = (j or {}).get("assets")
    # publishable 过滤：抽 20 个 publishable 查询结果都应 publishable；NC/incopyright 不应出现
    p, j = call(args.ae, args.db, ["search", "--publishable", "--limit", "100", "--json"])
    rr = (j or {}).get("rows", [])
    bad = [r["asset_id"] for r in rr if r.get("publishable") is False]
    res["publishable_filter_rows"] = len(rr)
    res["publishable_filter_violations"] = len(bad)
    # NC/incopyright/unknown 资产不被 --publishable 选出
    local_assets = [r["asset"] for r in rows if r.get("publishable") is False]
    res["non_publishable_assets"] = len(local_assets)
    # 直接查 nc 资产
    p, j = call(args.ae, args.db, ["search", "--query", "rights fixture", "--limit", "20", "--publishable", "--json"])
    res["nc_excluded_by_publishable"] = 1 if len((j or {}).get("rows", [])) == 0 else 0

    # ---------- 4) checkout + credits ----------
    tmp = tempfile.mkdtemp(prefix="l3_eval_")
    picks = [r["sha256"] for r in rows if r.get("split") == "public" and r.get("publishable") and r.get("kind") == "photo"][:3]
    credit = os.path.join(tmp, "CREDITS.md")
    p, j = call(args.ae, args.db, ["checkout"] + picks + ["--to", os.path.join(tmp, "out"), "--credits", credit, "--json"])
    ok = 0
    if os.path.exists(credit):
        txt = open(credit, encoding="utf-8").read()
        ok = 1 if ("license" in txt.lower() or "CC0" in txt or "CC BY" in txt) and "sha256" in txt.lower() else 0
        res["credits_lines"] = len(txt.splitlines())
    res["checkout_ok"] = 1 if (j or {}).get("checkout") == 3 else 0
    res["checkout_credits_ok"] = ok

    # ---------- 5) sheet ----------
    sheet = os.path.join(tmp, "sheet.jpg")
    p, j = call(args.ae, args.db, ["sheet", "--query", "stained glass", "--kind", "photo", "--limit", "9", "--out", sheet, "--json"])
    res["sheet_ok"] = 1 if os.path.exists(sheet) and os.path.getsize(sheet) > 10_000 else 0
    res["sheet_bytes"] = os.path.getsize(sheet) if os.path.exists(sheet) else 0

    # ---------- 6) works ----------
    p, j = call(args.ae, args.db, ["works", "list", "--json"])
    works = j if isinstance(j, list) else []
    res["works_count"] = len(works)
    res["works_parts"] = [len(w.get("parts", [])) for w in works]

    # ---------- 7) kinds / facets / orient ----------
    kinds = {}
    for k in ("photo", "audio", "font", "3d", "vector", "video", "animation"):
        p, j = call(args.ae, args.db, ["search", "--kind", k, "--limit", "1000", "--json"])
        kinds[k] = len((j or {}).get("rows", []))
    res["kinds"] = kinds
    res["kinds_present"] = 1 if all(v > 0 for v in kinds.values()) else 0
    fac = {}
    for f in ("era", "medium", "license", "tag"):
        p, j = call(args.ae, args.db, ["facets", "--field", f, "--json"])
        vals = (j or {}).get(f) or []
        fac[f] = len(vals)
    res["facets_counts"] = fac
    res["facets_ok"] = 1 if all(fac[f] > 0 for f in ("era", "medium", "license")) else 0
    p, j = call(args.ae, args.db, ["search", "--orient", "portrait", "--limit", "20", "--json"])
    rr = (j or {}).get("rows", [])
    good = sum(1 for r in rr if (r.get("width") or 0) < (r.get("height") or 0))
    res["orient_portrait_rows"] = len(rr)
    res["orient_portrait_ok"] = 1 if rr and good == len(rr) else 0

    res["db"] = args.db
    res["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    res["engine_rev"] = engine_rev(args.ae, getattr(args, "engine_rev", None))
    assets_jsonl = os.path.join(l3, "metadata", "assets.jsonl")
    if os.path.exists(assets_jsonl):
        res["corpus_rev"] = file_sha256(assets_jsonl)[:16]
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    json.dump(res, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
