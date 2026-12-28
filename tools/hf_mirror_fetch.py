#!/usr/bin/env python3
"""从 Hugging Face 镜像（hf-mirror.com）下载数据集文件，强制不走系统代理。

用法:
    python3 tools/hf_mirror_fetch.py --repo C-MTEB/T2Retrieval \
        --path data/corpus-00000-of-00001-8afe7b7a7eca49e3.parquet \
        --out datasets/cmteb-t2retrieval/data

设计要点:
- 强制绕过代理（本进程内 ProxyHandler({}), 并清空 *_proxy 环境变量），
  因为本机代理开着，走代理访问 hf-mirror 反而慢 / 常 502。
- 先查镜像的 dataset API 拿到 LFS 文件的 sha256，下载后校验；校验失败删除重下。
- 支持断点续传（Range），同名已存在且 sha256 正确则跳过。
- 把每次下载的 (repo, path, bytes, sha256, url, time) 追加到 <out>/../_fetch_log.jsonl。

退出码: 0 成功；1 下载/校验失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

MIRROR = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")

# 关键：让本进程彻底绕过系统代理
for k in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
    os.environ.pop(k, None)
os.environ["NO_PROXY"] = "*"
os.environ["no_proxy"] = "*"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "corpus-mirror-fetch/1.0"})
    with OPENER.open(req, timeout=timeout) as r:
        return r.read()


def dataset_meta(repo: str) -> dict:
    url = f"{MIRROR}/api/datasets/{urllib.parse.quote(repo, safe='/')}?blobs=true"
    return json.loads(_get(url).decode("utf-8"))


def lfs_sha(repo: str, path: str) -> str | None:
    try:
        meta = dataset_meta(repo)
    except Exception:
        return None
    for s in meta.get("siblings", []):
        if s.get("rfilename") == path:
            return (s.get("lfs") or {}).get("sha256")
    return None


def sha256_file(fp: str) -> str:
    h = hashlib.sha256()
    with open(fp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(repo: str, path: str, out_dir: str, expect_sha: str | None = None,
             quiet: bool = False) -> str:
    os.makedirs(out_dir, exist_ok=True)
    dest = os.path.join(out_dir, os.path.basename(path))
    url = f"{MIRROR}/datasets/{urllib.parse.quote(repo, safe='/')}/resolve/main/{urllib.parse.quote(path, safe='/')}"

    if os.path.exists(dest) and (expect_sha is None or sha256_file(dest) == expect_sha):
        return dest

    part = dest + ".part"
    for attempt in range(1, 4):
        try:
            pos = os.path.getsize(part) if os.path.exists(part) else 0
            headers = {"User-Agent": "corpus-mirror-fetch/1.0"}
            if pos:
                headers["Range"] = f"bytes={pos}-"
            req = urllib.request.Request(url, headers=headers)
            t0 = time.time()
            with OPENER.open(req, timeout=120) as r:
                mode = "ab" if (pos and r.status == 206) else "wb"
                if mode == "wb":
                    pos = 0
                total = r.headers.get("Content-Length")
                total = (int(total) + pos) if total else None
                got = pos
                last = time.time()
                with open(part, mode) as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        if not quiet and time.time() - last > 3:
                            last = time.time()
                            pct = f" {100 * got / total:5.1f}%" if total else ""
                            rate = (got - pos) / max(1e-6, time.time() - t0) / 1e6
                            print(f"    ... {os.path.basename(path)} {got/1e6:8.1f} MB{pct}  {rate:5.1f} MB/s", flush=True)
            os.replace(part, dest)
            break
        except Exception as e:  # noqa: BLE001
            print(f"  ! attempt {attempt} failed: {e}", file=sys.stderr, flush=True)
            time.sleep(2 * attempt)
    else:
        raise RuntimeError(f"download failed after retries: {url}")

    if expect_sha:
        got_sha = sha256_file(dest)
        if got_sha != expect_sha:
            os.remove(dest)
            raise RuntimeError(f"sha256 mismatch for {dest}: {got_sha} != {expect_sha}")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description="Download dataset files through hf-mirror.com without proxy")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--path", action="append", required=True, help="file path inside the dataset repo (repeatable)")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--log", default=None, help="fetch log .jsonl (default: <out>/../_fetch_log.jsonl)")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    log_path = args.log or os.path.join(os.path.dirname(os.path.abspath(args.out)), "_fetch_log.jsonl")
    for path in args.path:
        expect = None if args.no_verify else lfs_sha(args.repo, path)
        print(f"[fetch] {args.repo} :: {path}  (lfs sha: {bool(expect)})", flush=True)
        dest = download(args.repo, path, args.out, expect_sha=expect, quiet=args.quiet)
        rec = {
            "repo": args.repo,
            "path": path,
            "file": os.path.relpath(dest, os.path.dirname(os.path.abspath(log_path))),
            "bytes": os.path.getsize(dest),
            "sha256": sha256_file(dest),
            "verified_against_lfs": bool(expect),
            "url": f"{MIRROR}/datasets/{args.repo}/resolve/main/{path}",
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"  ok -> {dest} ({rec['bytes']/1e6:.1f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
