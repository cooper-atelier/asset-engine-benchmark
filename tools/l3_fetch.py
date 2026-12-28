#!/usr/bin/env python3
"""L3 媒体资产层：抓取 + 派生 + 汇总元数据。
子阶段（可单独运行）:
  met | cma | commons | openverse | coco | fsd50k | objaverse | fonts | synth_rights | derive | assemble

产物目录: L3_media/  (assets_public/, assets_localonly/, assets_derived/, metadata/, annotations/)
抓取部分把每个来源的行写到 L3_media/_raw/<source>.jsonl，assemble 汇总成 metadata/*.jsonl。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

UA = "corpus-builder/1.0 (asset-engine benchmark; local research)"
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
L3 = os.path.join(ROOT, "L3_media")
RAW = os.path.join(L3, "_raw")
MIRROR = "https://hf-mirror.com"
PROXY = "http://127.0.0.1:7890"


# ------------------------------------------------------------------ http helpers (curl-based)
def _curl(args, timeout=90):
    cmd = ["curl", "-sS", "-L", "--max-time", str(int(timeout)), "-A", UA] + args
    p = subprocess.run(cmd, capture_output=True)
    return p.returncode, p.stdout, p.stderr


def _curl_buf(url, timeout=60, proxy=None):
    args = ["-o", "-", url]
    if proxy:
        args = ["-x", proxy] + args
    rc, out, err = _curl(args, timeout)
    if rc != 0 or not out:
        raise RuntimeError(f"curl rc={rc} {err[-120:]!r}")
    return out


def fetch(url: str, timeout: int = 60, proxy: str | None = None, retries: int = 3, data: bool = False):
    last = None
    for i in range(retries):
        try:
            b = _curl_buf(url, timeout, proxy)
            return b if data else b.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.0 + i)
    raise RuntimeError(f"fetch failed: {url}: {last}")


def jget(url, **kw):
    return json.loads(fetch(url, **kw))


def save_file(url, dest, proxy=None, expect_bytes: bool = True, timeout=90):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return dest
    tmp = dest + ".part"
    args = ["-o", tmp, url]
    if proxy:
        args = ["-x", proxy] + args
    last = None
    for i in range(3):
        try:
            rc, out, err = _curl(args, timeout)
            if rc != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
                raise RuntimeError(f"curl rc={rc} {err[-120:]!r}")
            os.replace(tmp, dest)
            return dest
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"save failed: {url}: {last}")


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def strip_html(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"&nbsp;", " ", s)
    s = re.sub(r"&amp;", "&", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def ord_century(year: int) -> str:
    if year is None:
        return "unknown"
    if year <= 0:
        return "BCE"
    c = (year - 1) // 100 + 1
    suf = "th" if 10 <= c % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(c % 10, "th")
    return f"{c}{suf} century"


def era_from_year(y):
    try:
        y = int(y)
    except Exception:
        return None
    if y <= 0:
        return "BCE"
    if y < 500:
        return "1st-5th century"
    c = (y - 1) // 100 + 1
    # 粗粒度：先 14-15 / 16-17 / 18-19 三档之外按世纪
    return ord_century(y)


def emit(source, rows):
    os.makedirs(RAW, exist_ok=True)
    path = os.path.join(RAW, f"{source}.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"[{source}] wrote {len(rows)} rows -> {path}")


def add_asset(row, src_rel, **kw):
    """填公共字段（sha256/bytes/file 路径等）。
    src_rel: 相对 L3_media 的路径（例如 assets_public/photo/met-436535.jpg）"""
    p = os.path.join(L3, src_rel)
    row = dict(row)
    row["file"] = src_rel
    row["sha256"] = sha256_file(p)
    row["bytes"] = os.path.getsize(p)
    row.update(kw)
    return row


def img_dims(p):
    try:
        from PIL import Image
        with Image.open(p) as im:
            return list(im.size)
    except Exception:
        return [None, None]


# ================================================================== MET
MET_TERMS = [
    ("stained glass", "photo"), ("rose window", "photo"), ("woodblock print", "plate"),
    ("illuminated manuscript", "plate"), ("armor", "photo"), ("portrait", "photo"),
    ("landscape", "photo"), ("vase", "photo"), ("coin", "photo"), ("textile", "photo"),
    ("photograph", "photo"), ("drawing", "plate"), ("print", "plate"), ("sculpture", "photo"),
    ("jade", "photo"), ("celadon", "photo"), ("astrolabe", "photo"), ("clock", "photo"),
    ("carpet", "photo"), ("robe", "photo"), ("calligraphy", "plate"), ("book of hours", "plate"),
    ("cameo", "photo"), ("silver", "photo"), ("fan", "photo"), ("cabinet", "photo"),
    ("kylix", "photo"), ("amphora", "photo"), ("mirror", "photo"), ("helmet", "photo"),
]


def stage_met(per_term=2):
    rows = []
    seen = set()
    for term, subkind in MET_TERMS:
        q = urllib.parse.quote(term)
        try:
            res = jget(f"https://collectionapi.metmuseum.org/public/collection/v1.1/search?q={q}&hasImages=true&isPublicDomain=true")
        except Exception as e:
            print("  met search fail", term, e); continue
        ids = (res.get("objectIDs") or [])[: per_term * 3]
        got = 0
        for oid in ids:
            if oid in seen:
                continue
            try:
                o = jget(f"https://collectionapi.metmuseum.org/public/collection/v1/objects/{oid}", timeout=45)
            except Exception:
                continue
            if not o.get("isPublicDomain") or not o.get("primaryImageSmall"):
                continue
            dest_rel = f"assets_public/photo/met-{oid}.jpg"
            try:
                save_file(o["primaryImageSmall"], os.path.join(L3, dest_rel), proxy=PROXY)
            except Exception as e:
                print("  met img fail", oid, e); continue
            seen.add(oid)
            dims = img_dims(os.path.join(L3, dest_rel))
            medium0 = (o.get("medium") or "").split(";")[0].strip().lower() or None
            place = (o.get("culture") or "").strip() or None
            period = (o.get("period") or o.get("dynasty") or "").strip() or None
            year = o.get("objectBeginDate")
            era = era_from_year(year)
            tags = [f"subject:{term}"]
            if place:
                tags.append(f"place:{place}")
            if era:
                tags.append(f"era:{era}")
            if medium0:
                tags.append(f"medium:{medium0}")
            row = {
                "asset": f"met-{oid}", "source": "met", "source_id": str(oid),
                "source_url": o.get("objectURL") or f"https://www.metmuseum.org/art/collection/search/{oid}",
                "title": o.get("title") or "", "creator": o.get("artistDisplayName") or "",
                "date_text": o.get("objectDate") or "", "era": era, "medium": medium0,
                "classification": o.get("classification") or "", "place": place,
                "kind": "photo", "category": "photos", "subtype": "raster",
                "width": dims[0], "height": dims[1], "duration_ms": None,
                "license": "CC0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                "license_class": "public", "attribution_required": False,
                "credit": f"The Metropolitan Museum of Art, {o.get('creditLine') or ''}".strip(", "),
                "publishable": True, "redistributable": True, "split": "public",
                "tags": tags, "styles": [period] if period else [],
                "department": o.get("department") or "",
                "notes": "Met Open Access (isPublicDomain=true)",
            }
            row = add_asset(row, dest_rel)
            rows.append(row)
            got += 1
            if got >= per_term:
                break
        print(f"  met {term}: +{got}", flush=True)
    emit("met", rows)


# ================================================================== CMA (Cleveland)
CMA_TERMS = ["stained glass", "portrait", "landscape", "armor", "print", "drawing",
             "sculpture", "textile", "japan", "china", "egypt", "greek", "roman",
             "medieval", "manuscript", "buddhist", "africa", "islamic", "photo", "gothic"]


def stage_cma(per_term=3):
    rows = []
    seen = set()
    for term in CMA_TERMS:
        q = urllib.parse.quote(term)
        try:
            d = jget(f"https://openaccess-api.clevelandart.org/api/artworks/?q={q}&cc0=1&has_image=1&limit={per_term*4}")
        except Exception as e:
            print("  cma search fail", term, e); continue
        got = 0
        for o in d.get("data", []):
            oid = o.get("id")
            if oid in seen:
                continue
            web = ((o.get("images") or {}).get("web") or {})
            url = web.get("url")
            if not url or o.get("share_license_status") != "CC0":
                continue
            dest_rel = f"assets_public/photo/cma-{oid}.jpg"
            try:
                save_file(url, os.path.join(L3, dest_rel))
            except Exception as e:
                print("  cma img fail", oid, e); continue
            seen.add(oid)
            dims = img_dims(os.path.join(L3, dest_rel))
            tech = (o.get("technique") or "").split(";")[0].strip().lower() or None
            place = ", ".join(o.get("culture") or []) or None
            cdate = o.get("creation_date") or ""
            m = re.search(r"(1[0-9]{3}|20[0-9]{2}|-?\d{1,3})", cdate)
            era = era_from_year(int(m.group(1))) if m else None
            tags = [f"subject:{term}"]
            if place:
                tags.append(f"place:{place}")
            if era:
                tags.append(f"era:{era}")
            if tech:
                tags.append(f"medium:{tech}")
            row = {
                "asset": f"cma-{oid}", "source": "cma", "source_id": str(oid),
                "source_url": o.get("url") or f"https://www.clevelandart.org/art/{o.get('accession_number')}",
                "title": o.get("title") or "", "creator": ", ".join(
                    c.get("description") or "" for c in (o.get("creators") or [])),
                "date_text": cdate, "era": era, "medium": tech,
                "classification": o.get("type") or "", "place": place,
                "kind": "photo", "category": "photos", "subtype": "raster",
                "width": dims[0], "height": dims[1], "duration_ms": None,
                "license": "CC0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                "license_class": "public", "attribution_required": False,
                "credit": "Cleveland Museum of Art, Open Access (CC0)",
                "publishable": True, "redistributable": True, "split": "public",
                "tags": tags, "styles": [],
                "notes": f"CMA Open Access; accession {o.get('accession_number')}",
            }
            rows.append(add_asset(row, dest_rel))
            got += 1
            if got >= per_term:
                break
        print(f"  cma {term}: +{got}", flush=True)
    emit("cma", rows)


# ================================================================== COMMONS
COMMONS_PHOTO_TERMS = ["rose window", "gothic cathedral", "stained glass window", "illuminated manuscript",
                       "gothic architecture", "coat of arms", "wax seal", "university medieval",
                       "monastery cloister", "gothic vault", "astrolabe", "medieval manuscript page"]
COMMONS_SVG_TERMS = ["gothic tracery", "rose window diagram", "coat of arms svg", "chess piece diagram",
                     "geometric tracery", "architectural plan", "alchemy symbol", "clock face"]
COMMONS_GIF_TERMS = ["animation", "rotating", "loop"]
COMMONS_AUDIO_TERMS = ["gregorian chant", "organ music", "medieval music", "bell", "choir"]
COMMONS_VIDEO_TERMS = ["timelapse", "procession", "church interior"]
COMMONS_MIDI_TERMS = ["midi", "chorale"]
COMMONS_PDF_TERMS = ["medieval manuscript facsimile", "exhibition catalogue"]


def _license_class(short_name: str, lic: str):
    s = (short_name or "").lower() + " " + (lic or "").lower()
    if "nc" in s.replace("nc-", "").split() or "-nc" in s or "by-nc" in s:
        return "nc", True
    if "cc0" in s or "public domain" in s or s.strip().startswith("pd") or lic == "pd":
        return "public", False
    if "by-sa" in s or "share" in s:
        return "sharealike", False
    if "by" in s:
        return "attribution", False
    if "copyright" in s:
        return "incopyright", True
    return "unknown", True


def commons_search(q, ns=6, limit=8):
    url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=search"
           f"&gsrsearch={urllib.parse.quote(q)}&gsrnamespace={ns}&gsrlimit={limit}"
           "&prop=imageinfo&iiprop=url|size|mime|extmetadata&iiurlwidth=800")
    d = None
    for attempt in range(5):
        try:
            d = jget(url, timeout=60)
        except Exception as e:
            print("  commons search err", q, e); d = None
        if isinstance(d, dict) and "error" not in d:
            break
        time.sleep(2.5 * (attempt + 1))
    if not isinstance(d, dict) or "error" in d:
        return []
    pages = (d.get("query") or {}).get("pages") or {}
    out = []
    for p in pages.values():
        ii = (p.get("imageinfo") or [{}])[0]
        out.append({"title": p.get("title"), "index": p.get("index", 0), "ii": ii})
    out.sort(key=lambda x: x["index"])
    return out


def commons_category(cat, limit=12):
    url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=categorymembers"
           f"&gcmtitle={urllib.parse.quote('Category:'+cat)}&gcmtype=file&gcmlimit={limit}"
           "&prop=imageinfo&iiprop=url|size|mime|extmetadata&iiurlwidth=800")
    d = None
    for attempt in range(4):
        try:
            d = jget(url, timeout=60)
        except Exception:
            d = None
        if isinstance(d, dict) and "error" not in d:
            break
        time.sleep(2.0 * (attempt + 1))
    if not isinstance(d, dict):
        return []
    pages = (d.get("query") or {}).get("pages") or {}
    out = [{"title": p.get("title"), "index": p.get("index", 0), "ii": (p.get("imageinfo") or [{}])[0]} for p in pages.values()]
    out.sort(key=lambda x: x["index"])
    return out


def stage_commons():
    rows = []
    seen = set()
    plan = [
        ("photo", COMMONS_PHOTO_TERMS, {"image/jpeg", "image/png"}, 5, "filetype:bitmap"),
        ("svg", COMMONS_SVG_TERMS, {"image/svg+xml"}, 2, "filetype:drawing"),
        ("gif", COMMONS_GIF_TERMS, {"image/gif"}, 2, "filemime:image/gif"),
        ("audio", COMMONS_AUDIO_TERMS, {"audio/ogg", "audio/flac", "audio/mpeg", "audio/wav"}, 2, "filetype:audio"),
        ("video", COMMONS_VIDEO_TERMS, {"video/webm", "video/ogg", "video/mp4"}, 1, "filetype:video"),
        ("midi", COMMONS_MIDI_TERMS, {"audio/midi", "audio/x-midi"}, 2, "filemime:audio/midi"),
        ("pdf", COMMONS_PDF_TERMS, {"application/pdf"}, 1, "filetype:office"),
    ]
    CATS = ["Rose windows", "Stained glass windows", "Gothic architecture", "Illuminated manuscripts",
            "Coats of arms", "Wax seals", "Medieval universities", "Cathedral cloisters"]
    queue = []
    for c in CATS:
        for it in commons_category(c, limit=10):
            queue.append((it, "photo", {"image/jpeg", "image/png"}, c))
    for sub, terms, mimes, per_term, qual in plan:
        for term in terms:
            for it in commons_search(f"{term} {qual}", limit=per_term * 4):
                queue.append((it, sub, mimes, term))
    for it, sub, mimes, term in queue:
        if True:
                ii = it["ii"]; mime = ii.get("mime") or ""
                if mime not in mimes:
                    continue
                title = it["title"] or ""
                if title in seen:
                    continue
                size = ii.get("size") or 0
                # 体积上限：图片 <= 2.5 MB（thumb 优先）；其他 <= 4 MB
                if sub in ("photo", "gif") and size > 6_000_000:
                    continue
                if sub in ("audio", "video", "pdf") and size > 5_000_000:
                    continue
                url = ii.get("thumburl") if sub in ("photo", "gif") and ii.get("thumburl") else ii.get("url")
                if not url:
                    continue
                ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/svg+xml": ".svg",
                       "image/gif": ".gif", "audio/ogg": ".ogg", "audio/flac": ".flac",
                       "audio/mpeg": ".mp3", "audio/wav": ".wav", "video/webm": ".webm",
                       "video/ogg": ".ogv", "video/mp4": ".mp4", "audio/midi": ".mid",
                       "audio/x-midi": ".mid", "application/pdf": ".pdf"}.get(mime, ".bin")
                safe = re.sub(r"[^A-Za-z0-9_.-]", "_", title.replace("File:", ""))[:60]
                aid = "commons-" + hashlib.sha1(title.encode()).hexdigest()[:10]
                cat = {"photo": "photos", "svg": "svg", "gif": "images", "audio": "audio",
                       "video": "videos", "midi": "music", "pdf": "docs"}[sub]
                dest_rel = f"assets_public/{cat}/{aid}{ext}"
                try:
                    save_file(url, os.path.join(L3, dest_rel), proxy=PROXY)
                except Exception as e:
                    print("  commons dl fail", title, e); continue
                p = os.path.join(L3, dest_rel)
                if os.path.getsize(p) < 200:
                    os.remove(p); continue
                seen.add(title)
                em = (ii.get("extmetadata") or {})
                g = lambda k: strip_html(((em.get(k) or {}).get("value") or ""))
                short = g("LicenseShortName"); lic = ((em.get("License") or {}).get("value") or "")
                lclass, nonfree = _license_class(short, lic)
                if lclass in ("incopyright", "unknown", "nc"):
                    os.remove(p); seen.discard(title); continue   # Commons 应只有自由许可
                lic_url = g("LicenseUrl") or ""
                artist = g("Artist") or g("Credit") or ""
                tags = [f"subject:{term}"]
                cats = g("Categories")
                if cats:
                    for c in cats.split("|")[:3]:
                        c = c.strip()
                        if c and not c.lower().startswith(("cc-", "self-published", "files ")):
                            tags.append(f"tag:{c[:40]}")
                dims = img_dims(p) if sub in ("photo", "gif") else [ii.get("width"), ii.get("height")]
                row = {
                    "asset": aid, "source": "commons", "source_id": title,
                    "source_url": f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}",
                    "title": title.replace("File:", ""), "creator": artist,
                    "date_text": g("DateTimeOriginal"), "era": None,
                    "medium": sub, "classification": sub, "place": None,
                    "kind": {"photo": "photo", "svg": "vector", "gif": "animation", "audio": "audio",
                             "video": "video", "midi": "music", "pdf": "doc"}[sub],
                    "category": cat, "subtype": None,
                    "width": dims[0] if dims else None, "height": dims[1] if dims else None,
                    "duration_ms": None,
                    "license": short or lic or "unknown", "license_url": lic_url,
                    "license_class": lclass,
                    "attribution_required": lclass in ("attribution", "sharealike"),
                    "credit": f"{short}; {artist[:120]}".strip("; "),
                    "publishable": True, "redistributable": True, "split": "public",
                    "tags": tags, "styles": [],
                    "notes": f"Wikimedia Commons; {mime}; {size} bytes original",
                }
                rows.append(add_asset(row, dest_rel))
                print(f"  commons {sub}: {title[:60]} [{short}]", flush=True)
    emit("commons", rows)


# ================================================================== OPENVERSE (NC, local only, via proxy)
def stage_openverse(proxy="http://127.0.0.1:7890", n=10):
    rows = []
    for lic in ("by-nc", "by-nc-sa"):
        for q in ("rose window", "cathedral", "manuscript", "monastery", "university"):
            if len(rows) >= n:
                break
            try:
                u = f"https://api.openverse.org/v1/images/?q={urllib.parse.quote(q)}&license={lic}&page_size=5"
                d = json.loads(fetch(u, proxy=proxy, timeout=40))
            except Exception as e:
                print("  openverse fail", lic, q, e); continue
            for r in d.get("results", []):
                if len(rows) >= n:
                    break
                tw, th = r.get("width") or 0, r.get("height") or 0
                if tw and tw < 400:
                    continue
                url = r.get("thumbnail") or r.get("url")
                if not url:
                    continue
                aid = "ov-" + hashlib.sha1((r.get("id") or url).encode()).hexdigest()[:10]
                dest_rel = f"assets_localonly/nc/{aid}.jpg"
                try:
                    save_file(url, os.path.join(L3, dest_rel), proxy=proxy)
                except Exception as e:
                    print("  openverse dl fail", e); continue
                dims = img_dims(os.path.join(L3, dest_rel))
                row = {
                    "asset": aid, "source": "openverse", "source_id": r.get("id") or "",
                    "source_url": r.get("foreign_landing_url") or r.get("url") or "",
                    "title": r.get("title") or "", "creator": r.get("creator") or "",
                    "date_text": "", "era": None, "medium": "photo", "classification": "photo",
                    "place": None, "kind": "photo", "category": "photos", "subtype": "raster",
                    "width": dims[0], "height": dims[1], "duration_ms": None,
                    "license": f"CC {r.get('license','').upper()} {r.get('license_version','')}".strip(),
                    "license_url": r.get("license_url") or "",
                    "license_class": "nc", "attribution_required": True,
                    "credit": f"{r.get('creator') or ''} / {r.get('source') or ''} (NC)".strip(),
                    "publishable": False, "redistributable": False, "split": "local",
                    "tags": [f"subject:{q}", "license_class:nc"], "styles": [],
                    "notes": "Openverse (CC BY-NC / BY-NC-SA) → local-only rights sample",
                }
                rows.append(add_asset(row, dest_rel))
                print(f"  openverse {lic}: {row['title'][:50]}", flush=True)
    emit("openverse", rows)


# ================================================================== COCO (images via mirror) + COCO-CN annotations
def stage_coco(n=120):
    meta = json.loads(fetch(f"{MIRROR}/api/datasets/merve/coco?blobs=true"))
    val = {s["rfilename"].split("/")[-1].replace(".jpg", "")
           for s in meta["siblings"] if s["rfilename"].startswith("val2017/") and s["rfilename"].endswith(".jpg")}
    cn = [json.loads(l) for l in open(os.path.join(ROOT, "datasets/coco-cn/coco-cn.jsonl"), encoding="utf-8")]
    cand = [x for x in cn if x["image_id"].startswith("COCO_val2014_") and x["image_id"].replace("COCO_val2014_", "") in val and x.get("captions_zh")]
    random.Random(7).shuffle(cand)
    rows = []
    for x in cand[:n]:
        num = x["image_id"].replace("COCO_val2014_", "")
        url = f"{MIRROR}/datasets/merve/coco/resolve/main/val2017/{num}.jpg"
        dest_rel = f"assets_public/photo/coco-{num}.jpg"
        try:
            save_file(url, os.path.join(L3, dest_rel))
        except Exception as e:
            print("  coco dl fail", num, e); continue
        dims = img_dims(os.path.join(L3, dest_rel))
        caps = x.get("captions_zh") or [""]
        tags = [f"subject:{t}" for t in (x.get("tags_zh") or [])[:4]]
        row = {
            "asset": f"coco-{num}", "source": "coco", "source_id": num,
            "source_url": f"https://cocodataset.org/#explore?id={num}",
            "title": caps[0][:80], "creator": "COCO / Flickr", "date_text": "", "era": None,
            "medium": "photograph", "classification": "photo", "place": None,
            "kind": "photo", "category": "photos", "subtype": "raster",
            "width": dims[0], "height": dims[1], "duration_ms": None,
            "license": "CC-BY-family (per-image Flickr; unverified)", "license_url": "",
            "license_class": "attribution", "attribution_required": True,
            "credit": "MS COCO / Flickr (see COCO-CN annotations)", "publishable": True,
            "redistributable": True, "split": "public",
            "tags": tags, "styles": [],
            "description": " ".join(caps[:2]),
            "notes": "image via hf-mirror merve/coco val2017; captions/tags from COCO-CN (MIT)",
        }
        rows.append(add_asset(row, dest_rel))
        if len(rows) % 20 == 0:
            print(f"  coco {len(rows)}/{n}", flush=True)
    emit("coco", rows)


# ================================================================== FSD50K
def stage_fsd50k(n=30):
    # labels: clips/dev/*.wav ; labels dir listing
    meta = json.loads(fetch(f"{MIRROR}/api/datasets/Fhrozen/FSD50k?blobs=true"))
    clips = [s["rfilename"] for s in meta["siblings"] if s["rfilename"].startswith("clips/dev/") and s["rfilename"].endswith(".wav")]
    labels = [s["rfilename"] for s in meta["siblings"] if s["rfilename"].startswith("labels/")]
    print("  fsd50k labels files:", labels[:5])
    lab = {}
    for lf in labels:
        if lf.endswith(".csv"):
            try:
                txt = fetch(f"{MIRROR}/datasets/Fhrozen/FSD50k/resolve/main/{lf}", timeout=40)
            except Exception:
                continue
            for line in txt.splitlines():
                p = line.split(",")
                if len(p) >= 2 and p[0].strip().isdigit() or (p and p[0].strip() in {os.path.basename(c).replace(".wav", "") for c in clips[:0]}):
                    pass
            # label csv 形如: fname,labels...
            for line in txt.splitlines()[1:]:
                p = line.split(",")
                if len(p) >= 2:
                    lab[p[0].strip()] = p[1].strip().strip('"')
    random.Random(11).shuffle(clips)
    rows = []
    for c in clips:
        if len(rows) >= n:
            break
        fn = os.path.basename(c); fid = fn.replace(".wav", "")
        dest_rel = f"assets_public/audio/fsd50k-{fid}.wav"
        try:
            save_file(f"{MIRROR}/datasets/Fhrozen/FSD50k/resolve/main/{c}", os.path.join(L3, dest_rel))
        except Exception as e:
            print("  fsd dl fail", fid, e); continue
        if os.path.getsize(os.path.join(L3, dest_rel)) < 500:
            os.remove(os.path.join(L3, dest_rel)); continue
        labs = lab.get(fid, "unknown")
        tags = [f"subject:{x.strip()}" for x in labs.split(",")[:3]]
        rows.append(add_asset({
            "asset": f"fsd50k-{fid}", "source": "fsd50k", "source_id": fid,
            "source_url": "https://zenodo.org/record/4060432",
            "title": f"FSD50K clip {fid} ({labs})", "creator": "FSD50K contributors",
            "date_text": "", "era": None, "medium": "wav", "classification": "audio",
            "place": None, "kind": "audio", "category": "audio", "subtype": "wav",
            "width": None, "height": None, "duration_ms": None,
            "license": "CC-BY-4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "license_class": "attribution", "attribution_required": True,
            "credit": "FSD50K (Fonseca et al., 2021), CC-BY 4.0",
            "publishable": True, "redistributable": True, "split": "public",
            "tags": tags, "styles": [], "notes": "FSD50K via hf-mirror (Fhrozen/FSD50k)",
        }, dest_rel))
    emit("fsd50k", rows)


# ================================================================== OBJAVERSE
def stage_objaverse(n=8):
    time.sleep(5)
    tree = json.loads(fetch(f"{MIRROR}/api/datasets/allenai/objaverse/tree/main/glbs/000-000?limit=60"))
    glbs = ["glbs/000-000/" + x["path"].split("/")[-1] for x in tree if x.get("path", "").endswith(".glb") and (x.get("size") or 0) < 6_000_000]
    random.Random(3).shuffle(glbs)
    rows = []
    for g in glbs:
        if len(rows) >= n:
            break
        aid = "obj-" + os.path.basename(g).replace(".glb", "")[:10]
        dest_rel = f"assets_public/3d/{aid}.glb"
        try:
            save_file(f"{MIRROR}/datasets/allenai/objaverse/resolve/main/{g}", os.path.join(L3, dest_rel))
        except Exception as e:
            print("  obj dl fail", g, e); continue
        if os.path.getsize(os.path.join(L3, dest_rel)) > 8_000_000:
            os.remove(os.path.join(L3, dest_rel)); continue
        rows.append(add_asset({
            "asset": aid, "source": "objaverse", "source_id": os.path.basename(g),
            "source_url": "https://objaverse.allenai.org/",
            "title": f"Objaverse object {os.path.basename(g)}", "creator": "Objaverse contributors",
            "date_text": "", "era": None, "medium": "glb", "classification": "3d",
            "place": None, "kind": "3d", "category": "3d", "subtype": "glb",
            "width": None, "height": None, "duration_ms": None,
            "license": "ODC-By-1.0", "license_url": "https://opendatacommons.org/licenses/by/1-0/",
            "license_class": "attribution", "attribution_required": True,
            "credit": "Objaverse (Allen Institute for AI), ODC-By 1.0",
            "publishable": True, "redistributable": True, "split": "public",
            "tags": [f"subject:3d-model"], "styles": [], "notes": "hf-mirror allenai/objaverse",
        }, dest_rel))
    emit("objaverse", rows)


# ================================================================== FONTS
FONT_FAMILIES = ["inter", "robotoslab", "spacegrotesk", "ibmplexmono", "playfairdisplay", "merriweather", "lora", "oswald",
                 "librebaskerville", "notosanssc", "notoserifsc", "jetbrainsmono", "firasans", "bebasneue", "crimsonpro",
                 "josefinsans", "cormorantgaramond", "archivo", "dmsans", "worksans", "rubik", "poppins", "montserrat", "raleway"]


def stage_fonts(n=20):
    rows = []
    for fam in FONT_FAMILIES:
        if len(rows) >= n:
            break
        try:
            d = jget(f"https://api.github.com/repos/google/fonts/contents/ofl/{fam}")
        except Exception as e:
            print("  font list fail", fam, e); continue
        if not isinstance(d, list):
            print("  font list skip", fam, str(d)[:80]); continue
        files = [x for x in d if x.get("name", "").lower().endswith((".ttf", ".otf")) and (x.get("size") or 0) < 2_500_000]
        if not files:
            continue
        f0 = files[0]
        name = f0["name"]
        dest_rel = f"assets_public/font/{fam}-{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}"
        try:
            save_file(f0["download_url"], os.path.join(L3, dest_rel))
        except Exception as e:
            print("  font dl fail", fam, e); continue
        lic = "OFL-1.1" if any(x.get("name", "").lower().startswith("ofl") for x in d) else "Apache-2.0"
        rows.append(add_asset({
            "asset": f"font-{fam}", "source": "google-fonts", "source_id": fam,
            "source_url": f"https://github.com/google/fonts/tree/main/ofl/{fam}",
            "title": fam, "creator": "Google Fonts contributors", "date_text": "", "era": None,
            "medium": "font", "classification": "font", "place": None,
            "kind": "font", "category": "fonts", "subtype": "font",
            "width": None, "height": None, "duration_ms": None,
            "license": lic, "license_url": "https://openfontlicense.org/" if lic == "OFL-1.1" else "https://www.apache.org/licenses/LICENSE-2.0",
            "license_class": "sharealike" if lic == "OFL-1.1" else "attribution",
            "attribution_required": True, "credit": f"{fam} — {lic}",
            "publishable": True, "redistributable": True, "split": "public",
            "tags": [f"subject:typeface", f"style:{fam}"], "styles": [fam],
            "notes": "github google/fonts (raw)",
        }, dest_rel))
    emit("fonts", rows)


# ================================================================== synthetic rights fixtures (local)
def stage_synth_rights():
    from PIL import Image, ImageDraw
    specs = [("nc-synthetic-1", "nc", "CC-BY-NC-4.0", False, "synthetic"),
             ("nc-synthetic-2", "nc", "CC-BY-NC-SA-4.0", False, "synthetic"),
             ("incopyright-synthetic-1", "incopyright", "In Copyright", False, "synthetic"),
             ("incopyright-synthetic-2", "incopyright", "In Copyright - US", False, "synthetic"),
             ("unknown-synthetic-1", "unknown", "unknown", False, "synthetic"),
             ("unknown-synthetic-2", "unknown", "", False, "synthetic")]
    rows = []
    for i, (aid, lclass, lic, pub, _) in enumerate(specs):
        im = Image.new("RGB", (160, 120), (30 * i, 80, 160))
        d = ImageDraw.Draw(im)
        d.rectangle([10, 10, 150, 110], outline=(240, 240, 240), width=3)
        d.text((18, 52), aid[:20], fill=(255, 255, 255))
        dest_rel = f"assets_localonly/rights_synth/{aid}.png"
        os.makedirs(os.path.dirname(os.path.join(L3, dest_rel)), exist_ok=True)
        im.save(os.path.join(L3, dest_rel))
        rows.append(add_asset({
            "asset": aid, "source": "synthetic-rights", "source_id": aid,
            "source_url": "", "title": f"rights fixture: {lclass}",
            "creator": "corpus builder (synthetic)", "date_text": "", "era": None,
            "medium": "png", "classification": "rights-fixture", "place": None,
            "kind": "photo", "category": "photos", "subtype": "raster",
            "width": 160, "height": 120, "duration_ms": None,
            "license": lic, "license_url": "", "license_class": lclass,
            "attribution_required": lclass == "nc",
            "credit": f"synthetic fixture ({lclass})",
            "publishable": False, "redistributable": False, "split": "local",
            "tags": [f"subject:rights-fixture", f"license_class:{lclass}"], "styles": [],
            "notes": "synthetic image + synthetic licence class, for rights-logic tests ONLY (not a real rights claim)",
        }, dest_rel))
    emit("synth_rights", rows)


# ================================================================== DERIVE
def stage_derive():
    from PIL import Image
    # 汇聚已有 public 图片
    rows = []
    for f in sorted(os.listdir(RAW)):
        for line in open(os.path.join(RAW, f), encoding="utf-8"):
            r = json.loads(line)
            if r.get("kind") == "photo" and r.get("split") == "public" and os.path.exists(os.path.join(L3, r["file"])):
                rows.append(r)
    rnd = random.Random(5)
    bases = [r for r in rows if r["file"].endswith((".jpg", ".png"))]
    rnd.shuffle(bases)
    bases = bases[:24]
    derived = []
    groups = []   # near_dup_groups.tsv: group, role, asset, base
    for b in bases:
        src = os.path.join(L3, b["file"])
        base_id = b["asset"]
        try:
            im = Image.open(src).convert("RGB")
        except Exception:
            continue
        variants = {
            "small": (im.resize((max(16, im.width // 2), max(16, im.height // 2))), ".jpg", {"quality": 85}),
            "q60": (im, ".jpg", {"quality": 55}),
            "crop5": (im.crop((int(im.width * .05), int(im.height * .05), int(im.width * .95), int(im.height * .95))), ".jpg", {"quality": 85}),
            "gray": (im.convert("L"), ".jpg", {"quality": 85}),
        }
        gid = f"nd-{base_id}"
        groups.append((gid, "original", base_id, base_id))
        for vn, (img, ext, kw) in variants.items():
            aid = f"{base_id}--{vn}"
            dest_rel = f"assets_derived/near_dup/{base_id}--{vn}{ext}"
            os.makedirs(os.path.dirname(os.path.join(L3, dest_rel)), exist_ok=True)
            p = os.path.join(L3, dest_rel)
            img.save(p, **kw)
            d = dict(b)
            d.update({"asset": aid, "file": dest_rel, "source": "derived", "source_id": f"{base_id}/{vn}",
                      "title": f"{b['title']} [{vn}]", "kind": "photo", "category": "photos", "subtype": "raster",
                      "license": b.get("license"), "license_class": b.get("license_class"),
                      "publishable": b.get("publishable", True), "split": "public",
                      "tags": list(b.get("tags", [])) + ["derived:true", f"variant:{vn}"],
                      "derived_from": base_id, "near_dup_group": gid,
                      "notes": f"derived from {base_id} ({vn}) — near-duplicate ground truth",
                      "width": img.width, "height": img.height})
            d = add_asset(d, dest_rel)
            derived.append(d)
            groups.append((gid, vn, aid, base_id))

    # hash-named export caches (20) — distinct bytes (resaved png), no tags
    caches = []
    for i, b in enumerate(bases[:20]):
        try:
            im = Image.open(os.path.join(L3, b["file"])).convert("RGB")
        except Exception:
            continue
        hname = hashlib.sha1(f"cache-{b['asset']}".encode()).hexdigest()[:12]
        dest_rel = f"assets_derived/cache/{hname}.png"
        os.makedirs(os.path.dirname(os.path.join(L3, dest_rel)), exist_ok=True)
        im.save(os.path.join(L3, dest_rel))
        d = {"asset": f"cache-{hname}", "source": "derived-cache", "source_id": hname,
             "source_url": "", "title": "", "creator": "", "date_text": "", "era": None,
             "medium": "png", "classification": "cache", "place": None,
             "kind": "photo", "category": "photos", "subtype": "raster",
             "width": im.width, "height": im.height, "duration_ms": None,
             "license": "CC0", "license_url": "", "license_class": "public",
             "attribution_required": False, "credit": "",
             "publishable": True, "redistributable": True, "split": "public",
             "tags": [], "styles": [],
             "notes": "hash-named export cache (uncurated noise for --hero/--curated)", "derived_from": b["asset"]}
        caches.append(add_asset(d, dest_rel))

    # duplicates: 10 拷贝到第二路径（同 sha256 → 多 location）；6 个硬链接
    dups, links = [], []
    for i, b in enumerate(bases[:10]):
        src = os.path.join(L3, b["file"])
        ext = os.path.splitext(src)[1]
        dest_rel = f"assets_derived/dups/{b['asset']}-copy{ext}"
        os.makedirs(os.path.dirname(os.path.join(L3, dest_rel)), exist_ok=True)
        dstp = os.path.join(L3, dest_rel)
        if i < 6 and not os.path.exists(dstp):
            try:
                os.link(src, dstp)
                links.append(dest_rel)
            except OSError:
                shutil.copy(src, dstp); dups.append(dest_rel)
        else:
            if not os.path.exists(dstp):
                shutil.copy(src, dstp); dups.append(dest_rel)

    # hard negatives: same subject tag, different assets (pairs)
    by_subj = {}
    for r in rows:
        for t in r.get("tags", []):
            if t.startswith("subject:"):
                by_subj.setdefault(t, []).append(r["asset"])
    hard_neg = []
    for subj, ids in by_subj.items():
        ids = sorted(set(ids))
        for i in range(0, min(len(ids) - 1, 3), 2):
            a, b = ids[i], ids[i + 1]
            hard_neg.append({"a": a, "b": b, "reason": f"same-subject:{subj}"})

    # near_dup_groups / hard_negatives files
    ann = os.path.join(L3, "annotations")
    os.makedirs(ann, exist_ok=True)
    with open(os.path.join(ann, "near_dup_groups.tsv"), "w", encoding="utf-8") as f:
        f.write("group\trole\tasset\tbase\n")
        for g in groups:
            f.write("\t".join(g) + "\n")
    with open(os.path.join(ann, "hard_negatives.tsv"), "w", encoding="utf-8") as f:
        f.write("asset_a\tasset_b\treason\n")
        for h in hard_neg:
            f.write(f"{h['a']}\t{h['b']}\t{h['reason']}\n")

    emit("derived", derived + caches)
    # 额外：dups/links 只在 metadata 里记关系，不重复加 asset 行（同 sha256）
    with open(os.path.join(RAW, "_derive_extra.json"), "w", encoding="utf-8") as f:
        json.dump({"dups": dups, "hardlinks": links, "n_groups": len(groups), "n_hard_neg": len(hard_neg)}, f, indent=2)
    print(f"[derive] {len(derived)} derived + {len(caches)} caches + {len(dups)} dup copies + {len(links)} hardlinks; {len(hard_neg)} hard-neg pairs")


# ================================================================== ASSEMBLE
def stage_assemble():
    rows = []
    seen = set()
    for fn in sorted(os.listdir(RAW)):
        if not fn.endswith(".jsonl"):
            continue
        for line in open(os.path.join(RAW, fn), encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if r["asset"] in seen:
                continue
            seen.add(r["asset"]); rows.append(r)
    md = os.path.join(L3, "metadata")
    os.makedirs(md, exist_ok=True)
    with open(os.path.join(md, "assets.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    # tags.jsonl / rights.jsonl / works.jsonl / relations.jsonl
    with open(os.path.join(md, "tags.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            for t in r.get("tags", []):
                f.write(json.dumps({"asset": r["asset"], "tag": t, "source": "auto"}, ensure_ascii=False) + "\n")
            for s in r.get("styles", []):
                f.write(json.dumps({"asset": r["asset"], "tag": f"style:{s}", "source": "auto"}, ensure_ascii=False) + "\n")
    with open(os.path.join(md, "rights.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({k: r.get(k) for k in ("asset", "license", "license_class", "license_url",
                                                       "attribution_required", "credit", "publishable",
                                                       "redistributable", "split", "source_url")},
                               ensure_ascii=False) + "\n")
    with open(os.path.join(md, "relations.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            if r.get("derived_from"):
                f.write(json.dumps({"src": r["asset"], "dst": r["derived_from"],
                                    "type": "variant-of", "note": r.get("notes", "")}, ensure_ascii=False) + "\n")
    # works：3 组
    works = [
        {"work_id": "w-stained-glass", "title": "Stained glass & rose windows (set)", "kind": "series",
         "parts": [r["asset"] for r in rows if "subject:stained glass" in r.get("tags", []) or "subject:rose window" in r.get("tags", [])][:8]},
        {"work_id": "w-commons-vector", "title": "Commons vector/print plates", "kind": "series",
         "parts": [r["asset"] for r in rows if r.get("source") == "commons" and r.get("kind") in ("vector", "photo")][:8]},
        {"work_id": "w-coco-cn", "title": "COCO-CN sample set", "kind": "series",
         "parts": [r["asset"] for r in rows if r.get("source") == "coco"][:8]},
    ]
    with open(os.path.join(md, "works.jsonl"), "w", encoding="utf-8") as f:
        for w in works:
            f.write(json.dumps(w, ensure_ascii=False) + "\n")
    # adopt-manifest 端（ae adopt-manifest 直接吃）
    man_path = os.path.join(md, "manifest_for_ae.jsonl")
    with open(man_path, "w", encoding="utf-8") as f:
        for r in rows:
            m = {
                "sha256": r["sha256"], "id": r["asset"], "kind": r["kind"], "category": r["category"],
                "subtype": r.get("subtype"), "width": r.get("width"), "height": r.get("height"),
                "license": r.get("license"), "credit": r.get("credit"),
                "attribution_required": bool(r.get("attribution_required")),
                "publishable": bool(r.get("publishable", True)),
                "title": r.get("title") or "", "description": r.get("description") or "",
                "tags": [t for t in r.get("tags", []) if not t.startswith("license_class:")],
                "styles": r.get("styles", []),
            }
            f.write(json.dumps({k: v for k, v in m.items() if v not in (None, "", [])}, ensure_ascii=False) + "\n")
    # 统计
    stats = {
        "n_assets": len(rows),
        "by_source": {}, "by_kind": {}, "by_license_class": {}, "by_split": {},
    }
    for r in rows:
        stats["by_source"][r["source"]] = stats["by_source"].get(r["source"], 0) + 1
        stats["by_kind"][r["kind"]] = stats["by_kind"].get(r["kind"], 0) + 1
        stats["by_license_class"][r.get("license_class")] = stats["by_license_class"].get(r.get("license_class"), 0) + 1
        stats["by_split"][r.get("split")] = stats["by_split"].get(r.get("split"), 0) + 1
    with open(os.path.join(md, "l3_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=2))



def stage_commons_extra():
    """补 audio / midi / pdf / video（按扩展名收，Commons 的 MIME 常是 application/ogg 等）"""
    rows = []
    seen = set()
    plan = [("audio", ["gregorian chant", "organ music", "choir"], (".ogg", ".oga", ".flac", ".mp3", ".wav", ".opus"), 3),
            ("midi", ["chorale", "midi"], (".mid", ".midi"), 3),
            ("video", ["timelapse", "procession"], (".webm", ".ogv", ".mp4"), 2),
            ("pdf", ["exhibition catalogue", "manuscript facsimile"], (".pdf",), 2)]
    for sub, terms, exts, per_term in plan:
        got = 0
        for term in terms:
            if got >= per_term * len(terms):
                break
            for it in commons_search(term, limit=20):
                ii = it["ii"]; url = ii.get("url") or ""
                u = url.lower()
                if not any(u.endswith(e) for e in exts):
                    continue
                title = it["title"] or ""
                if title in seen:
                    continue
                size = ii.get("size") or 0
                if size > 6_000_000 or size == 0:
                    continue
                ext = "." + u.rsplit(".", 1)[-1]
                safe = re.sub(r"[^A-Za-z0-9_.-]", "_", title.replace("File:", ""))[:60]
                aid = "commons-" + hashlib.sha1(title.encode()).hexdigest()[:10]
                dest_rel = f"assets_public/{sub}/{aid}{ext}"
                try:
                    save_file(url, os.path.join(L3, dest_rel), proxy=PROXY)
                except Exception as e:
                    print("  commons-extra dl fail", title, e); continue
                if os.path.getsize(os.path.join(L3, dest_rel)) < 500:
                    os.remove(os.path.join(L3, dest_rel)); continue
                seen.add(title)
                em = (ii.get("extmetadata") or {})
                g = lambda k: strip_html(((em.get(k) or {}).get("value") or ""))
                short = g("LicenseShortName"); lic = ((em.get("License") or {}).get("value") or "")
                lclass, nonfree = _license_class(short, lic)
                if lclass in ("incopyright", "unknown", "nc"):
                    os.remove(os.path.join(L3, dest_rel)); seen.discard(title); continue
                rows.append(add_asset({
                    "asset": aid, "source": "commons", "source_id": title,
                    "source_url": f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}",
                    "title": title.replace("File:", ""), "creator": g("Artist") or "",
                    "date_text": g("DateTimeOriginal"), "era": None, "medium": sub,
                    "classification": sub, "place": None, "kind": sub if sub != "audio" else "audio",
                    "category": {"audio": "audio", "midi": "music", "video": "videos", "pdf": "docs"}[sub],
                    "subtype": ext.lstrip("."), "width": None, "height": None, "duration_ms": None,
                    "license": short or lic, "license_url": g("LicenseUrl"), "license_class": lclass,
                    "attribution_required": lclass in ("attribution", "sharealike"),
                    "credit": f"{short}; {g('Artist')[:100]}".strip("; "),
                    "publishable": True, "redistributable": True, "split": "public",
                    "tags": [f"subject:{term}"], "styles": [],
                    "notes": f"Wikimedia Commons; {ii.get('mime')}; {size} bytes original",
                }, dest_rel))
                got += 1
                print(f"  commons-extra {sub}: {title[:50]}", flush=True)
    emit("commons_extra", rows)

STAGES = {"met": stage_met, "cma": stage_cma, "commons": stage_commons, "commons_extra": stage_commons_extra, "openverse": stage_openverse,
          "coco": stage_coco, "fsd50k": stage_fsd50k, "objaverse": stage_objaverse,
          "fonts": stage_fonts, "synth_rights": stage_synth_rights, "derive": stage_derive,
          "assemble": stage_assemble}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stages", nargs="+", help="|".join(STAGES.keys()) + " | all")
    args = ap.parse_args()
    stages = list(STAGES) if args.stages == ["all"] else args.stages
    for s in stages:
        print(f"===== stage {s}", flush=True)
        STAGES[s]()


if __name__ == "__main__":
    main()
