#!/usr/bin/env python3
"""把 L3_media 灌进一个 asset-engine 库：
  1) root add L3_media（含 assets_public / assets_localonly / assets_derived）
  2) scan --all
  3) adopt-manifest metadata/manifest_for_ae.jsonl  （kind/category/subtype/rights/tags/styles/title+description）
  4) meta.era / meta.medium 写入（sqlite 直接 merge，等价于 `ae annotate --meta`）
  5) works / work_parts、relations(derived-from)

用法: python3 tools/apply_l3.py --db /tmp/ae_l3.db [--ae /tmp/asset-engine/.venv/bin/ae]
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
L3 = os.path.join(ROOT, "L3_media")


def run(ae, args, timeout=1800, check=True):
    t0 = time.time()
    p = subprocess.run([ae] + args, capture_output=True, text=True, timeout=timeout)
    dt = time.time() - t0
    if check and p.returncode != 0:
        print("FAIL:", " ".join(args)[:200]); print(p.stdout[-800:]); print(p.stderr[-800:])
        raise SystemExit(1)
    return p, dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="/tmp/ae_l3.db")
    ap.add_argument("--ae", default=os.environ.get("AE_BIN", "ae"))
    args = ap.parse_args()
    db = args.db
    if os.path.exists(db):
        os.remove(db)
    # fresh temp root registration: root path = L3_media
    p, dt = run(args.ae, ["init", "--db", db, "--no-save-config"])
    p, _ = run(args.ae, ["--db", db, "root", "add", "l3", L3])
    p, dt = run(args.ae, ["--db", db, "scan", "--all", "--json"])
    try:
        scan = json.loads(p.stdout)
    except Exception:
        scan = {"raw": p.stdout[:200]}
    print(f"scan: {dt:.1f}s", json.dumps({k: scan.get(k) for k in ("scanned", "hashed", "new", "updated", "unchanged", "missing", "unreadable") if k in scan}, ensure_ascii=False))

    man = os.path.join(L3, "metadata", "manifest_for_ae.jsonl")
    p, dt = run(args.ae, ["--db", db, "adopt-manifest", man, "--json"])
    try:
        ad = json.loads(p.stdout)
    except Exception:
        ad = {"raw": p.stdout[:200]}
    print(f"adopt-manifest: {dt:.1f}s", json.dumps({k: ad.get(k) for k in ("rows", "matched", "unmatched", "bad_lines") if k in ad}))

    # meta.era / meta.medium
    rows = [json.loads(l) for l in open(os.path.join(L3, "metadata/assets.jsonl"), encoding="utf-8")]
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    n_meta = 0
    for r in rows:
        patch = {}
        if r.get("era"):
            patch["era"] = r["era"]
        if r.get("medium"):
            patch["medium"] = r["medium"]
        if r.get("classification"):
            patch["classification"] = r["classification"]
        if not patch:
            continue
        row = con.execute("SELECT meta FROM assets WHERE sha256=?", (r["sha256"],)).fetchone()
        if not row:
            continue
        try:
            meta = json.loads(row[0]) if row[0] else {}
        except Exception:
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        meta.update(patch)
        con.execute("UPDATE assets SET meta=? WHERE sha256=?", (json.dumps(meta, ensure_ascii=False), r["sha256"]))
        n_meta += 1
    con.commit(); con.close()
    print("meta era/medium written:", n_meta)

    # works
    n_w = 0
    for line in open(os.path.join(L3, "metadata/works.jsonl"), encoding="utf-8"):
        w = json.loads(line)
        p, _ = run(args.ae, ["--db", db, "works", "add", w["title"], "--kind", w.get("kind", "series"), "--json"])
        try:
            wid = json.loads(p.stdout).get("work_id")
        except Exception:
            wid = None
        if wid is None:
            continue
        for i, part in enumerate(w.get("parts", [])):
            run(args.ae, ["--db", db, "works", "part", "add", str(wid), part, "--role", "plate", "--position", str(i + 1)], check=False)
        n_w += 1
    print("works added:", n_w)

    # relations derived-from（ref 用 sha256，因为内部 asset 名不是合法的 ref）
    sha = {r["asset"]: r["sha256"] for r in rows}
    n_r = 0
    for line in open(os.path.join(L3, "metadata/relations.jsonl"), encoding="utf-8"):
        rel = json.loads(line)
        a = sha.get(rel["src"]); b = sha.get(rel["dst"])
        if not a or not b:
            continue
        p, _ = run(args.ae, ["--db", db, "relate", a, b, rel["type"], "--json"], check=False)
        if p.returncode == 0:
            n_r += 1
    print("relations added:", n_r)


if __name__ == "__main__":
    main()
