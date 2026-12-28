#!/usr/bin/env python3
"""生成 L0_formats/：引擎 formats.py 注册表里的每个 kind/subtype 一个最小样本
+ 畸形/边角文件（截断/0 字节/错扩展名/怪文件名/深路径/硬链接/符号链接）。

用法：python3 tools/make_l0.py --out L0_formats [--engine /tmp/asset-engine]
输出：L0_formats/files/**  +  L0_formats/expectations.json
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import wave

from PIL import Image, ImageDraw

FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"cmd failed: {' '.join(cmd)}\n{p.stderr[-500:]}")


def sp(root, *rel):
    p = os.path.join(root, *rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def write(path, data: bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def tiny_img(color=(120, 40, 200), size=(48, 32), mode="RGB"):
    fill = 128 if mode == "L" else (tuple(color) + (200,) if mode == "RGBA" else color)
    im = Image.new(mode, size, fill)
    try:
        d = ImageDraw.Draw(im)
        outline = 255 if mode == "L" else ((0, 0, 0, 255) if mode == "RGBA" else (255, 220, 0))
        d.rectangle([4, 4, size[0] - 5, size[1] - 5], outline=outline, width=2)
    except Exception:
        pass
    return im


def make_images(root, rec):
    P = []
    im = tiny_img()
    p = sp(root, "image/raster/sample.png"); im.save(p); rec(p, dims=im.size)
    p = sp(root, "image/raster/sample_rgba.png"); tiny_img(mode="RGBA").save(p); rec(p, dims=(48, 32))
    p = sp(root, "image/raster/sample_gray.png"); tiny_img(mode="L").save(p); rec(p, dims=(48, 32))
    p = sp(root, "image/raster/sample_palette.png"); tiny_img().convert("P", palette=Image.ADAPTIVE, colors=8).save(p); rec(p, dims=(48, 32))
    p = sp(root, "image/raster/sample_16bit.png"); Image.new("I;16", (32, 16), 30000).save(p); rec(p, dims=(32, 16))
    p = sp(root, "image/raster/sample.jpg"); tiny_img().save(p, quality=80); rec(p, dims=(48, 32))
    p = sp(root, "image/raster/sample_progressive.jpg"); tiny_img().save(p, progressive=True, quality=70); rec(p, dims=(48, 32))
    # EXIF orientation=6 (rotate 90)
    ex = Image.Exif(); ex[0x0112] = 6
    p = sp(root, "image/raster/sample_exif_orient6.jpg"); tiny_img((220, 120, 20)).save(p, exif=ex); rec(p, dims=(48, 32))
    # CMYK jpeg
    p = sp(root, "image/raster/sample_cmyk.jpg"); tiny_img().convert("CMYK").save(p); rec(p, dims=(48, 32))
    p = sp(root, "image/raster/sample.webp"); tiny_img().save(p); rec(p, dims=(48, 32))
    p = sp(root, "image/raster/sample.tif"); tiny_img().save(p); rec(p, dims=(48, 32))
    p = sp(root, "image/raster/sample_multipage.tif")
    tiny_img().save(p, save_all=True, append_images=[tiny_img((10, 200, 30))]); rec(p, dims=(48, 32))
    p = sp(root, "image/raster/sample.bmp"); tiny_img().save(p); rec(p, dims=(48, 32))
    # gif: static + animated
    p = sp(root, "animation/sample_static.gif"); tiny_img().convert("P").save(p); rec(p, dims=(48, 32))
    p = sp(root, "animation/sample_animated.gif")
    frames = [tiny_img((i * 60, 80, 160)).convert("P") for i in range(4)]
    frames[0].save(p, save_all=True, append_images=frames[1:], duration=120, loop=0); rec(p, dims=(48, 32))
    # svg
    p = sp(root, "vector/sample.svg")
    write(p, b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80" viewBox="0 0 120 80">'
             b'<rect x="5" y="5" width="110" height="70" fill="none" stroke="#333"/>'
             b'<circle cx="60" cy="40" r="20" fill="#b03a2e"/></svg>')
    rec(p, dims=(120, 80))
    p = sp(root, "vector/sample_no_viewbox.svg")
    write(p, b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 L10 10"/></svg>'); rec(p)
    p = sp(root, "vector/sample_broken.svg"); write(p, b"<svg><this is not closed"); rec(p, expect_error=True)


def make_audio_video(root, rec):
    ff = FFMPEG
    base = ["-y", "-loglevel", "error"]
    # wav via stdlib
    p = sp(root, "audio/wav/sample.wav")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with wave.open(p, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 4000)
    rec(p, duration_ms=500)
    for ext, extra in [("mp3", ["-c:a", "libmp3lame", "-b:a", "32k"]),
                       ("flac", ["-c:a", "flac"]),
                       ("ogg", ["-c:a", "libvorbis", "-q:a", "0"]),
                       ("opus", ["-c:a", "libopus", "-b:a", "16k"]),
                       ("m4a", ["-c:a", "aac", "-b:a", "32k"]),
                       ("aac", ["-c:a", "aac", "-b:a", "32k"])]:
        p = sp(root, f"audio/{ext}/sample.{ext}")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            run([ff] + base + ["-f", "lavfi", "-i", "sine=frequency=440:duration=1"] + extra + [p])
            rec(p, duration_ms=1000 - (100 if ext in ("opus", "aac") else 0))
        except Exception as e:
            print("  fmt skip", ext, e)
    # midi (SMF type 0, one note)
    p = sp(root, "audio/midi/sample.mid"); os.makedirs(os.path.dirname(p), exist_ok=True)
    ev = b"\x00\x90\x3c\x40\x60\x80\x3c\x40\x00\xff\x2f\x00"
    write(p, b"MThd" + (0).to_bytes(2, "big") + b"\x00\x01" + (96).to_bytes(2, "big") + b"MTrk" + len(ev).to_bytes(4, "big") + ev)
    rec(p)
    # videos
    for ext, vcodec in [("mp4", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-crf", "35"]),
                        ("mov", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-crf", "35"]),
                        ("webm", ["-c:v", "libvpx", "-b:v", "100k"]),
                        ("mkv", ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "40"]),
                        ("avi", ["-c:v", "mpeg4", "-q", "10"])]:
        p = sp(root, f"video/{ext}/sample.{ext}")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            run([ff] + base + ["-f", "lavfi", "-i", "testsrc=size=96x64:rate=5:duration=0.4"] + vcodec + [p])
            rec(p, dims=(96, 64), duration_ms=400)
        except Exception as e:
            print("  fmt skip", ext, e)


def make_text(root, rec):
    code = {
        "script.py": "def getTimeline():\n    return []  # camelCase identifier\n",
        "app.js": "const fooBar = 1;\n", "types.ts": "export type X = string;\n",
        "style.css": "body { color: red }\n", "run.sh": "#!/bin/sh\necho hi\n",
        "main.c": "#include <stdio.h>\nint main(){return 0;}\n", "A.java": "class A {}\n",
        "a.rb": "puts 1\n", "a.php": "<?php echo 1;\n", "q.sql": "select 1;\n",
        "main.go": "package main\n", "lib.rs": "pub fn f() {}\n", "a.swift": "let x = 1\n",
        "a.lua": "return 1\n", "a.r": "x <- 1\n", "a.jl": "x = 1\n", "a.dart": "void main(){}\n",
        "a.pl": "print 1;\n", "cfg.toml": "a = 1\n", "cfg.ini": "[s]\na=1\n",
        "a.glsl": "void main(){}\n", "a.wgsl": "fn main(){}\n", "a.strudel": "s('bd')\n",
        "a.tidal": "d1 $ s \"bd\"\n", "a.scd": "s.boot;\n",
    }
    for name, txt in code.items():
        p = sp(root, "code/misc", name); write(p, txt.encode()); rec(p)
    nb = json.dumps({"cells": [{"cell_type": "markdown", "source": ["# Title"]},
                               {"cell_type": "code", "source": ["print('hello')\n"]}],
                     "metadata": {}, "nbformat": 4, "nbformat_minor": 5})
    p = sp(root, "code/misc/sample.ipynb"); write(p, nb.encode()); rec(p, expect_text="print")
    docs = {"a.md": "# 标题\n\n正文 hello **world**\n", "a.txt": "plain text\n", "a.tex": "\\documentclass{article}\n",
            "a.rst": "Title\n=====\n", "a.rtf": "{\\rtf1 li}\n",
            "a.html": "<html><body><p>hello <b>world</b></p><script>var x=1;</script></body></html>\n"}
    for name, txt in docs.items():
        p = sp(root, "doc/misc", name); write(p, txt.encode()); rec(p)
    # minimal pdf
    pdf = (b"%PDF-1.1\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
           b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 100]>>endobj\n"
           b"trailer<</Root 1 0 R>>\n%%EOF\n")
    p = sp(root, "doc/ebook/sample.pdf"); write(p, pdf); rec(p)
    data = {"a.json": '{"a": 1}', "a.yaml": "a: 1\n", "a.csv": "a,b\n1,2\n", "a.tsv": "a\tb\n1\t2\n",
            "a.log": "INFO hello\n", "a.xml": "<r><a>1</a></r>\n"}
    for name, txt in data.items():
        p = sp(root, "data/misc", name); write(p, txt.encode()); rec(p)
    import zipfile, tarfile, gzip, bz2, lzma
    import numpy as np
    os.makedirs(sp(root, "data/misc"), exist_ok=True)
    np.savez(sp(root, "data/misc/sample.npz"), a=np.arange(4)); rec(sp(root, "data/misc/sample.npz"))
    os.makedirs(sp(root, "archive"), exist_ok=True)
    with zipfile.ZipFile(sp(root, "archive/sample.zip"), "w") as z:
        z.writestr("a.txt", "hello")
    with tarfile.open(sp(root, "archive/sample.tar.gz"), "w:gz") as t:
        p = sp(root, "archive/_tmp.txt"); write(p, b"x"); t.add(p, arcname="a.txt"); os.remove(p)
    write(sp(root, "archive/sample.gz"), gzip.compress(b"hello"))
    write(sp(root, "archive/sample.bz2"), bz2.compress(b"hello"))
    write(sp(root, "archive/sample.xz"), lzma.compress(b"hello"))
    for f in ("sample.zip", "sample.tar.gz", "sample.gz", "sample.bz2", "sample.xz"):
        rec(sp(root, "archive", f))
    # 3d
    gltf = {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"name": "triMesh"}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "buffers": [{"byteLength": 36, "uri": "data:application/octet-stream;base64,AAAAAAAAAAAAAAAAAACAPwAAAAAAAAAAAAAAAAAAgD8AAAAA"}],
            "bufferViews": [{"buffer": 0, "byteLength": 36}]}
    write(sp(root, "3d/gltf/triMesh.gltf"), json.dumps(gltf).encode()); rec(sp(root, "3d/gltf/triMesh.gltf"))
    obj = "o triMesh\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    write(sp(root, "3d/obj/triMesh.obj"), obj.encode()); rec(sp(root, "3d/obj/triMesh.obj"))
    # minimal binary glb (container only)
    glb = b"glTF" + (2).to_bytes(4, "little") + (20).to_bytes(4, "little") + (0).to_bytes(4, "little") + (0).to_bytes(4, "little")
    write(sp(root, "3d/glb/sample.glb"), glb); rec(sp(root, "3d/glb/sample.glb"))
    for ext in ("fbx", "stl", "usdz"):
        write(sp(root, f"3d/{ext}/sample.{ext}"), b"\x00" * 64); rec(sp(root, f"3d/{ext}/sample.{ext}"))
    # fonts (dummy bytes: engine does not parse font content)
    for ext in ("ttf", "otf", "woff", "woff2"):
        write(sp(root, f"font/{ext}/sample.{ext}"), b"\x00\x01\x00\x00" + b"\x00" * 60)
        rec(sp(root, f"font/{ext}/sample.{ext}"))


def make_pathological(root, rec, timeout=30):
    # zero-byte & truncated
    p = sp(root, "patho/zero_byte.jpg"); write(p, b""); rec(p, expect_error=True)
    good = tiny_img(); import io
    buf = io.BytesIO(); good.save(buf, "JPEG"); jpg = buf.getvalue()
    p = sp(root, "patho/truncated.jpg"); write(p, jpg[: len(jpg) // 3]); rec(p, expect_error=True)
    p = sp(root, "patho/truncated.png")
    buf = io.BytesIO(); good.save(buf, "PNG"); write(p, buf.getvalue()[:40]); rec(p, expect_error=True)
    p = sp(root, "patho/truncated.mp4"); write(p, b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 10); rec(p)
    p = sp(root, "patho/wrong_ext_png_as_jpg.jpg"); write(p, buf.getvalue()); rec(p)
    p = sp(root, "patho/invalid_utf8.txt"); write(p, b"\xff\xfe\x00bad utf8 \xc3\x28\n"); rec(p)
    random.seed(0)
    p = sp(root, "patho/random_1mb.bin"); write(p, bytes(random.getrandbits(8) for _ in range(1 << 20))); rec(p)
    p = sp(root, "patho/unknown_ext.xyzzy"); write(p, b"hello"); rec(p)
    # weird names
    for name in ["文件名 带空格 (1).md", "qu'ote\"s.md", "emoji 🎨.md", "dash-—emdash.txt", "名字带#井号.txt",
                 ("long_" * 50)[:200] + ".md"]:
        p = sp(root, "patho/names", name); write(p, b"# name test\n"); rec(p)
    p = sp(root, "patho/names/中文 目录/子目录.md"); write(p, b"text\n"); rec(p)
    # deep nesting
    d = root
    for i in range(12):
        d = os.path.join(d, f"d{i}")
    os.makedirs(d, exist_ok=True); p = os.path.join(d, "deep.md"); write(p, b"deep\n"); rec(p)
    # hardlink duplicate, same-content copy, symlink
    base = sp(root, "patho/dups/base.md"); write(base, b"# duplicate content\n")
    hl = sp(root, "patho/dups/base_hardlink.md"); os.link(base, hl)
    cp = sp(root, "patho/dups/base_copy.md"); shutil.copy(base, cp)
    rec(base); rec(hl); rec(cp)
    sl = sp(root, "patho/dups/base_symlink.md")
    try:
        # RELATIVE target on purpose: an absolute symlink dies the moment the
        # corpus is copied/moved (v2's relocation to ~/Downloads broke it and
        # verify.py failed on "manifest file missing"). Same dir -> basename.
        os.symlink(os.path.basename(base), sl); rec(sl)
    except OSError:
        pass
    # NOTE: the human README is written by main() NEXT TO expectations.json.
    # It must not live inside files/ — everything under files/ is a scanned
    # fixture, and a stray README there silently adds a 106th asset.


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="L0_formats")
    ap.add_argument("--engine", default="/tmp/asset-engine", help="asset-engine checkout (for formats registry)")
    args = ap.parse_args()
    out = os.path.abspath(args.out)
    if os.path.exists(out):
        shutil.rmtree(out)
    files_root = os.path.join(out, "files")
    os.makedirs(files_root, exist_ok=True)

    sys.path.insert(0, args.engine)
    try:
        from asset_engine import formats as fm  # type: ignore
    except Exception:
        fm = None

    records = {}

    def rec(p, dims=None, duration_ms=None, expect_error=False, expect_text=None):
        rel = os.path.relpath(p, files_root)
        ext = os.path.splitext(p)[1].lower()
        ent = {"ext": ext}
        if fm is not None:
            f = fm.get(ext)
            if f is not None:
                ent.update({"kind": f.kind, "subtype": f.subtype, "category": f.category, "mime": f.mime})
        if dims:
            ent["dims"] = list(dims)
        if duration_ms is not None:
            ent["duration_ms"] = duration_ms
        if expect_error:
            ent["expect_error"] = True
        if expect_text:
            ent["expect_text"] = expect_text
        records[rel] = ent

    make_images(files_root, rec)
    make_audio_video(files_root, rec)
    make_text(files_root, rec)
    make_pathological(files_root, rec)

    with open(os.path.join(out, "expectations.json"), "w", encoding="utf-8") as f:
        json.dump({"note": "generated by tools/make_l0.py", "files": records}, f, ensure_ascii=False, indent=2)
    make = os.path.join(out, "README.md")
    with open(make, "w", encoding="utf-8") as f:
        f.write("# L0_formats — 全格式合成夹具\n\n"
                "- 由 `tools/make_l0.py` 生成，全部为合成内容（无第三方版权），可随仓库分发。\n"
                "- `files/` 是被扫描的夹具树；`expectations.json` 记录每个文件的期望："
                "`ext/kind/subtype/category`（来自 asset-engine 的 `formats.py` 注册表）、"
                "`dims`/`duration_ms`（可提取时）、`expect_error`（畸形文件）。\n"
                "- 用途：`ae scan` 的格式覆盖 / extractor 回归 / 畸形输入 fuzz。\n"
                "- `patho/dups/` 三个重复样本：`base_hardlink.md`（同 inode）、"
                "`base_copy.md`（同 sha256 独立 inode）、`base_symlink.md`（**相对**符号链接）。\n\n"
                "```sh\npython3 tools/make_l0.py --out L0_formats\n```\n")
    total = sum(os.path.getsize(os.path.join(dp, fn)) for dp, _, fns in os.walk(out) for fn in fns)
    print(f"L0 written: {len(records)} files, {total/1e6:.2f} MB -> {out}")


if __name__ == "__main__":
    main()
