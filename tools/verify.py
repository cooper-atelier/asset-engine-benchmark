#!/usr/bin/env python3
"""语料库自检：manifest sha256、目录不变量、license/split 一致性、必需文件。
用法: python3 tools/verify.py [--root .] [--skip-hash]"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

REQUIRED = [
    "README.md", "manifest.json",
    "datasets/cmteb-t2retrieval/corpus.tsv", "datasets/miracl-zh-mini/corpus.tsv",
    "datasets/beir-scifact/qrels.tsv",
    "L0_formats/expectations.json",
    "L2_scale/queries_hot.tsv",
    "L3_media/metadata/assets.jsonl", "L3_media/metadata/manifest_for_ae.jsonl",
    "L3_media/annotations/slots.jsonl", "L3_media/annotations/slots.qrels.tsv",
    "L3_media/annotations/near_dup_groups.tsv", "L3_media/annotations/hard_negatives.tsv",
    "L3_media/annotations/tasks.jsonl",
    "tools/eval_ae.py", "tools/eval_tasks.py", "tools/apply_l3.py", "tools/make_l0.py",
]


def sha256(fp):
    h = hashlib.sha256()
    with open(fp, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--skip-hash", action="store_true")
    ap.add_argument("--repair", action="store_true",
                    help="fix relocation damage first: absolute L0 symlink -> relative, "
                         "L3 hardlinks that degraded to copies -> re-link")
    ap.add_argument("--strict", action="store_true",
                    help="treat warnings (e.g. degraded hardlinks) as failures")
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    errs: list[str] = []
    warns: list[str] = []

    # ---------------------------------------------------------------- repair
    # Copying/moving the corpus breaks two fixtures: an absolute symlink in
    # L0 and the L3 hardlinks (they come back as independent copies with the
    # same bytes). Both are repairable from data already in the corpus.
    if args.repair:
        l0f = os.path.join(root, "L0_formats", "files")
        for dp, _dn, fn in os.walk(l0f):
            for x in fn:
                p = os.path.join(dp, x)
                if os.path.islink(p) and os.path.isabs(os.readlink(p)):
                    tgt = os.readlink(p)
                    if os.path.exists(os.path.join(dp, os.path.basename(tgt))):
                        os.remove(p)
                        os.symlink(os.path.basename(tgt), p)
                        print(f"repair: symlink -> relative: {os.path.relpath(p, root)}")
        ex = os.path.join(root, "L3_media", "_raw", "_derive_extra.json")
        if os.path.exists(ex):
            extra = json.load(open(ex, encoding="utf-8"))
            rows0 = [json.loads(l) for l in open(
                os.path.join(root, "L3_media/metadata/assets.jsonl"), encoding="utf-8")]
            by_asset = {r["asset"]: r for r in rows0}
            for rel in extra.get("hardlinks", []):
                p = os.path.join(root, "L3_media", rel)
                asset = os.path.basename(rel).rsplit("-copy", 1)[0]
                orig = by_asset.get(asset)
                if not orig or not os.path.exists(p):
                    continue
                op = os.path.join(root, "L3_media", orig["file"])
                if os.path.exists(op) and os.stat(p).st_ino != os.stat(op).st_ino:
                    os.remove(p)
                    os.link(op, p)
                    print(f"repair: re-linked {rel}")

    for rel in REQUIRED:
        if not os.path.exists(os.path.join(root, rel)):
            errs.append(f"missing required: {rel}")

    # manifest hash check
    man = json.load(open(os.path.join(root, "manifest.json"), encoding="utf-8"))
    if not args.skip_hash:
        bad = 0
        for f in man["files"]:
            fp = os.path.join(root, f["path"])
            if not os.path.exists(fp):
                errs.append(f"manifest file missing: {f['path']}"); bad += 1; continue
            if sha256(fp) != f["sha256"]:
                errs.append(f"sha256 mismatch: {f['path']}"); bad += 1
        print(f"manifest: {len(man['files'])} files, mismatches={bad}")

    # L3 license/split invariants
    rows = [json.loads(l) for l in open(os.path.join(root, "L3_media/metadata/assets.jsonl"), encoding="utf-8")]
    public_ok = {"public", "attribution", "sharealike"}
    for r in rows:
        f = os.path.join(root, "L3_media", r["file"])
        if not os.path.exists(f):
            errs.append(f"L3 missing file: {r['file']}")
        if r["split"] == "public" and r["license_class"] not in public_ok:
            errs.append(f"public split with non-public license: {r['asset']} {r['license_class']}")
        if r["split"] == "local" and r["license_class"] in public_ok:
            errs.append(f"local split with public license: {r['asset']} {r['license_class']}")
        if not r.get("sha256"):
            errs.append(f"L3 asset without sha256: {r.get('asset')}")
    print(f"L3: {len(rows)} assets; public={sum(1 for r in rows if r['split']=='public')} local={sum(1 for r in rows if r['split']=='local')}")

    # L1 dataset.json presence
    for d in ("cmteb-t2retrieval", "cmteb-duretrieval", "cmteb-mmarco-retrieval",
              "beir-nfcorpus", "beir-scifact", "miracl-zh-mini", "miracl-ja-mini"):
        p = os.path.join(root, "datasets", d, "dataset.json")
        if not os.path.exists(p):
            errs.append(f"missing dataset.json: {d}")

    # ---------------------------------------------------------------- L0 parity
    # everything under L0_formats/files is a scanned fixture: it must have an
    # expectation, and nothing else may live there (a stray README silently
    # became a 106th asset in v2).
    l0 = os.path.join(root, "L0_formats")
    exp_p = os.path.join(l0, "expectations.json")
    if os.path.exists(exp_p):
        exp = set(json.load(open(exp_p, encoding="utf-8"))["files"])
        files_root = os.path.join(l0, "files")
        actual = set()
        for dp, _dn, fn in os.walk(files_root):
            for x in fn:
                actual.add(os.path.relpath(os.path.join(dp, x), files_root))
        for rel in sorted(exp - actual):
            errs.append(f"L0 expectation without file: {rel}")
        for rel in sorted(actual - exp):
            errs.append(f"L0 file without expectation: {rel}")
        for dp, _dn, fn in os.walk(files_root):
            for x in fn:
                p = os.path.join(dp, x)
                if os.path.islink(p):
                    tgt = os.readlink(p)
                    if os.path.isabs(tgt):
                        errs.append(f"L0 absolute symlink (breaks on relocation): "
                                    f"{os.path.relpath(p, root)} -> {tgt}")
                    elif not os.path.exists(p):
                        errs.append(f"L0 broken symlink: {os.path.relpath(p, root)} -> {tgt}")
        print(f"L0: {len(actual)} files, {len(exp)} expectations")

    # ------------------------------------------------- L3 relocation damage
    # dup copies must still carry the original sha256; the entries recorded as
    # hardlinks must still share the inode (a plain copy of the corpus turns
    # hardlinks into independent copies — repairable with --repair).
    extra_p = os.path.join(root, "L3_media", "_raw", "_derive_extra.json")
    if os.path.exists(extra_p):
        extra = json.load(open(extra_p, encoding="utf-8"))
        by_asset = {r["asset"]: r for r in rows}
        hl = set(extra.get("hardlinks") or [])
        degraded = []
        for rel in list(extra.get("dups") or []) + sorted(hl):
            p = os.path.join(root, "L3_media", rel)
            if not os.path.exists(p):
                errs.append(f"L3 dup missing: {rel}")
                continue
            asset = os.path.basename(rel).rsplit("-copy", 1)[0]
            orig = by_asset.get(asset)
            if not orig:
                errs.append(f"L3 dup without asset row: {rel}")
                continue
            op = os.path.join(root, "L3_media", orig["file"])
            if sha256(p) != orig["sha256"]:
                errs.append(f"L3 dup sha256 != original: {rel}")
            if rel in hl and os.path.exists(op) and os.stat(p).st_ino != os.stat(op).st_ino:
                degraded.append(rel)
        if degraded:
            warns.append(f"{len(degraded)} recorded hardlink(s) degraded to copies "
                         f"(relocation) — python3 tools/verify.py --repair")
        print(f"L3 dups: {len(extra.get('dups') or [])} copies + {len(hl)} hardlinks "
              f"({len(degraded)} degraded)")

    if args.strict:
        errs += warns
        warns = []
    if warns:
        print("WARN")
        for w in warns:
            print("  -", w)
    if errs:
        print("FAIL")
        for e in errs[:40]:
            print("  -", e)
        return 1
    print("OK — all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
