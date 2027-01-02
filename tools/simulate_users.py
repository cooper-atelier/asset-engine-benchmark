"""tools/simulate_users.py — the v1 training plan's VIRTUAL USER.

The sim→LoRA pipeline's data generator (review §3.3): N virtual users,
each with a TASK-SIDE purpose (never derived from asset fields — the
R26-1 circularity rule), the engine's REAL recall + R0 render (a
recommend event: 25+none, seeded shuffle), and a utility model over
the slate whose features include the R0-BLIND ones — the description's
SEMANTIC cosine (bge-m3; the engine's desc index is lexical) and a
latent quality draw — so a trained adapter has headroom over "imitate
R0". Acceptance is a BATCH (the agent sees 25 rendered candidates and
takes several): softmax(U/τ) without replacement, batch size ~
NegBin(mean 7.4, cap 24), a small position bonus on early letters, a
none mechanism on weak slates, and a rare "didn't look" skip.

Ground truth rides the manifest (the utility ranking + the accepted
batch + the selection draws); the journal rides the sim db as
SYNTHETIC sessions — never the real gate, the dev/holdout split, or
the promotion count (the engine's exclusion; `--include-synthetic` on
the backtest is the sim's own read of its own journal).

Hard boundaries (review §3.1): sim moments never enter the 200-gate,
dev/holdout, or promotion; "better on the sim" is never written as
"better on the real" — the only real evidence is the transfer test.

The R28 review round's three structural fixes: ① SUBJECT-level holdout
(--holdout-subjects N — the last N subjects of the pool are the frozen
eval set; the temporal split's 42% verbatim purpose / 100% subject /
30/30 cell overlap dies here, because a holdout purpose NAMES a
subject training never saw); ② desc_cos computed over the SERVED
slate (the global top-300 touched 9.7% of R0's lexical candidates —
the semantic component was dead weight on 90% of the slate); ③ the
latent draw is per-(subject, asset), stable across the run — the
design text's own words. Plus --vec-k (the v2 candidate set) and a
wider template pool (purpose diversity).

  prep:  cp -c <engine>/data/assets.db /tmp/ae_sim3k/t.db   (APFS clone)
  run:   python tools/simulate_users.py --db /tmp/ae_sim3k/t.db \
             --users 2000 --holdout-subjects 2 --wipe-journal
  gate:  the calibration table lines up with the real stats — if not,
         fix the simulator, do NOT train
  train: ae session export --for-train (on the sim db) -> time split
         -> finetune/finetune_lora.py (the kernel's own trainer: the
         same render, the letter-softmax loss)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time

import numpy as np


# ------------------------------------------------------------------ vocabulary

# The task-side subject pool — written from TASK knowledge, not copied
# from asset fields (overlap with corpus tags is natural; a purpose
# that IS an asset description would make the recovery test circular)
SUBJECTS = [
    "哥特教堂的玫瑰窗", "中世纪大学与阿贝拉尔", "椭圆与圆锥曲线",
    "数学史里的几何证明", "星图与航海图", "植物图谱与标本",
    "手抄本的插图页", "建筑剖面与立面", "日晷与天文仪器",
    "文艺复兴的透视法",
]

PROJECTS = [
    "写作/大学起源", "卡片/中世纪", "封面/几何", "讲义/数学史",
    "壁纸/暗色纹理", "图版/建筑",
]

# Five task archetypes. weights: feature -> weight (the utility model).
# desc_cos + latent are the R0-blind components (the semantic anchor +
# the per-(user, asset) quality draw); the rest are features R0 can
# also see — deliberately, so the sim contains BOTH imitation headroom
# and semantic headroom.
ARCHETYPES = [
    {"name": "teaching-card",
     "weights": {"desc_cos": 0.35, "tag_overlap": 0.25, "latent": 0.20,
                 "kind_photo": 0.15, "kind_plate": 0.15, "kind_vector": 0.10,
                 "cc0_pd": 0.10, "wide": 0.05, "reuse": 0.10},
     "kinds": ("photo", "plate", "vector")},
    {"name": "background-texture",
     "weights": {"desc_cos": 0.30, "tag_overlap": 0.20, "latent": 0.25,
                 "kind_photo": 0.20, "wide": 0.15, "cc0_pd": 0.10,
                 "reuse": 0.05},
     "kinds": ("photo",)},
    {"name": "historical-evidence",
     "weights": {"desc_cos": 0.40, "tag_overlap": 0.30, "latent": 0.15,
                 "kind_plate": 0.10, "kind_doc": 0.10, "cc0_pd": 0.15,
                 "reuse": 0.05},
     "kinds": ("photo", "plate", "document", "vector")},
    {"name": "diagram-plate",
     "weights": {"desc_cos": 0.30, "tag_overlap": 0.25, "latent": 0.15,
                 "kind_vector": 0.20, "kind_plate": 0.15, "square": 0.10,
                 "cc0_pd": 0.10, "reuse": 0.05},
     "kinds": ("vector", "plate", "photo")},
    {"name": "cover-hero",
     "weights": {"desc_cos": 0.35, "tag_overlap": 0.20, "latent": 0.25,
                 "kind_photo": 0.20, "wide": 0.10, "cc0_pd": 0.05,
                 "reuse": 0.05},
     "kinds": ("photo", "plate")},
]

# Purpose templates per archetype — {s} = subject slot. Long-ish, task
# phrasing (the real purposes are task descriptions, not queries).
TEMPLATES = {
    "teaching-card": [
        "给{ s }主题做一套教学卡片，要能看清细节的图版，最好附来源说明",
        "课堂用：{ s }的讲解卡片，需要正面清楚的素材，版权越干净越好",
        "做{ s }的系列教学卡片，图文混排，挑信息密度高的图",
        "学生作业示范：围绕{ s }做卡片组，题材要对得上课程",
        "复习用的{ s }卡片：一张图一句说明，版式要稳",
        "给{ s }做导入页的配图卡片，学生一眼能看懂主题",
    ],
    "background-texture": [
        "找暗色纹理背景，{ s }的氛围，够宽能铺满屏幕",
        "PPT 底图：{ s }主题的暗色纹理，不要抢文字的风头",
        "网站头图背景，{ s }的质感，暗调、可压字",
        "暗色网站底纹：{ s }的气质，低对比，文字压得住",
        "幻灯片分隔页背景，{ s }的意象，暗调不抢戏",
    ],
    "historical-evidence": [
        "考证{ s }的史料证据图，年代和出处要能对上",
        "写{ s }的长文，需要一手图版佐证，来源清楚",
        "做{ s }的证据链：原始图版、题跋、出处说明",
        "做{ s }的图录：每张图版配出处，年代可考",
        "给{ s }写按语，需要能放大看细节的图版",
    ],
    "diagram-plate": [
        "给{ s }画图表版，线条干净，方构图优先",
        "讲义插图：{ s }的示意图版，矢量优先",
        "做{ s }的图解页，版式要整齐，细节经得起放大",
        "{ s }的结构示意图版，线条清晰，适合印刷",
        "课程图谱：{ s }的关键图版，方构图",
    ],
    "cover-hero": [
        "封面主视觉：{ s }，构图完整的一张，撑得住大标题",
        "书封候选：{ s }的氛围图，主视觉级",
        "做{ s }专题的封面，要一张能当主视觉的素材",
        "展览主视觉：{ s }，一张图说清主题",
        "报告封面：{ s }的意象，大气、留得住标题",
    ],
}

# The calibration targets — the real journal's stats (14 moments,
# test-excluded; the review §3.3): the sim must LAND HERE before it
# earns training data
REAL = {"accepted_mean": 7.4, "accepted_max": 24, "none_vs_taken": "12/14",
        "repeat_assets": 11}


# ------------------------------------------------------------------ features

def _size_bucket(w, h):
    if not w or not h:
        return ""
    r = w / h
    return "wide" if r >= 1.3 else ("square" if r >= 0.8 else "tall")


def _candidate_features(conn, aids):
    """One query: the row fields, rights, tags, meta dims — the features
    the utility model reads."""
    qm = ",".join("?" * len(aids))
    rows = {}
    for r in conn.execute(
            f"""SELECT a.asset_id, a.kind, a.category, a.subtype, a.topic,
                       a.width, a.height, a.meta, r.license, r.publishable
                  FROM assets a LEFT JOIN rights r ON r.asset_id=a.asset_id
                 WHERE a.asset_id IN ({qm})""", aids):
        try:
            meta = json.loads(r["meta"] or "{}") or {}
        except (ValueError, TypeError):
            meta = {}
        rows[r["asset_id"]] = {
            "kind": r["kind"] or "", "category": r["category"] or "",
            "subtype": r["subtype"] or "", "topic": r["topic"] or "",
            "bucket": _size_bucket(r["width"], r["height"]),
            "license": (r["license"] or "").upper(),
            "publishable": r["publishable"],
            "era": meta.get("era") or "", "medium": meta.get("medium") or "",
            "orient": meta.get("orient") or "",
        }
    from asset_engine import vec as vec_mod
    tags = vec_mod._tags_by_asset(conn, aids)
    for aid in aids:
        rows[aid]["tags"] = tags.get(aid, [])
    return rows


def _purpose_terms(purpose: str) -> set:
    """The purpose's lexical terms — CJK bigrams + latin words (the
    same tokenization the tag overlap reads)."""
    terms = set()
    run = ""
    for ch in purpose:
        if "\u4e00" <= ch <= "\u9fff":
            run += ch
        else:
            if len(run) >= 2:
                terms.update(run[i:i + 2] for i in range(len(run) - 1))
            run = ""
    if len(run) >= 2:
        terms.update(run[i:i + 2] for i in range(len(run) - 1))
    for w in purpose.replace("，", " ").replace("：", " ").split():
        for tok in w.strip("，。：、").split():
            if tok.isascii() and len(tok) > 2:
                terms.add(tok.lower())
    return terms


def _utility(feat, weights, terms, desc_cos, latent, reuse_n, rng):
    """U(a | purpose, archetype, project) — the weighted feature sum +
    the noise draw. The R0-blind components: desc_cos (semantic) and
    latent (the per-(user, asset) quality draw)."""
    u = 0.0
    u += weights["desc_cos"] * desc_cos
    if terms:
        # the tag LOCAL part — names are "ns:local", the purpose terms
        # are bare
        overlap = len(terms & {(t.split(":", 1)[-1]).lower()
                               for t in feat["tags"]})
        u += weights["tag_overlap"] * min(1.0, overlap / max(3, len(terms) // 4))
    u += weights["latent"] * latent
    u += weights.get(f"kind_{feat['kind']}", 0.0)
    u += weights.get(feat["bucket"], 0.0)
    lic = feat["license"]
    cc0_pd = 1.0 if (lic.startswith(("CC0", "PD"))
                     or lic in ("PUBLIC DOMAIN",)) else 0.0
    u += weights.get("cc0_pd", 0.0) * cc0_pd
    u += weights.get("reuse", 0.0) * math.log1p(reuse_n)
    u += rng.normal(0.0, 0.30)          # the noise — noisier than real
    return round(u, 4)


# The per-(subject, asset) latent cache — R28: the draw was per-MOMENT
# before (re-rolled every time a pair resurfaced); the design text
# always said per-(user, asset). Stable + deterministic per
# (seed, subject, asset) — reproducible manifests.
_LATENT_CACHE: dict = {}


def _latent(subject_idx: int, aid: int, seed: int) -> float:
    key = (seed, subject_idx, aid)
    v = _LATENT_CACHE.get(key)
    if v is None:
        v = float(np.random.default_rng([seed, subject_idx,
                                         aid]).uniform(0, 1))
        _LATENT_CACHE[key] = v
    return v


# ------------------------------------------------------------------ selection

def _batch_size(rng, cap=24, mean=7.4):
    """NegBin(mean 7.4) capped — the real distribution's shape (mean
    7.4, max 24). r=6: the same mean, tighter still (r=2 read a 5.6
    batch mean — too much zero-mass; r=4 read 6.6)."""
    p = 6.0 / (6.0 + mean)
    n = int(rng.negative_binomial(6, p))
    return min(max(n, 1), cap)


def _select(us, served_order, tau, rng, pos_bonus=0.25,
            none_p_weak=0.22, none_p_strong=0.08, skip_p=0.05):
    """The batch acceptance: none/skip mechanisms, then softmax(U/τ)
    without replacement with a small bonus on EARLY LETTERS (the
    position sensitivity the book's ch07 documents — the bonus rides
    the SERVED position, not the utility rank)."""
    n = len(us)
    if n == 0:
        return [], True, False
    if rng.random() < skip_p:
        return [], False, True
    max_u = max(us.values())
    p_none = none_p_weak if max_u < 0.75 else none_p_strong
    if rng.random() < p_none:
        return [], True, False
    want = _batch_size(rng)
    served_pos = {a: i for i, a in enumerate(served_order)}
    picked: list = []
    remaining = dict(us)
    for _ in range(min(want, n)):
        best, probs = None, []
        for a, u in remaining.items():
            p = math.exp((u - max(remaining.values())) / tau)
            p *= 1.0 + pos_bonus * (1.0 - served_pos[a] / max(1, n - 1))
            probs.append((p, a))
        total = sum(p for p, _ in probs) or 1.0
        x = rng.random() * total
        acc = 0.0
        for p, a in probs:
            acc += p
            if x <= acc:
                best = a
                break
        if best is None:
            best = probs[-1][1]
        picked.append(best)
        del remaining[best]
    return picked, False, False


# ------------------------------------------------------------------ the run

def simulate(conn, users_n, seed, out_path, wipe_journal, holdout_n=2,
             vec_k=0):
    from asset_engine import recommend as rec_mod
    from asset_engine import session as sess_mod
    from asset_engine import vec as vec_mod

    if wipe_journal:
        conn.execute("DELETE FROM asset_events")
        conn.execute("DELETE FROM sessions")
        conn.commit()

    model = vec_mod.active_model(conn)
    rng = np.random.default_rng(seed)
    manifest = {"seed": seed, "users": users_n, "vec_model": model,
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                              time.gmtime()),
                "real_targets": REAL, "moments": []}
    # reuse is PROJECT-scoped — the real repeats are continuity inside
    # one project (大学起源's 8 repeats live in sessions 1/2/4 of the
    # SAME project), not cross-project popularity. Global reuse made
    # the sim a popularity loop (220/277 distinct repeated).
    reuse: dict = {}
    tau = 0.6
    t0 = time.monotonic()
    for i in range(users_n):
        arch = ARCHETYPES[i % len(ARCHETYPES)]
        project = PROJECTS[(i // len(ARCHETYPES)) % len(PROJECTS)]
        tmpl = TEMPLATES[arch["name"]][i % len(TEMPLATES[arch["name"]])]
        # the subject must VARY across the (project, archetype) cells:
        # i*7 mod 10 has period 10 and cells repeat every 30 users —
        # the same subject in a cell meant the same purpose, slate and
        # picks (the structural repeat the first calibration measured).
        # i//30 is the cell iteration k; 7k mod 10 is injective for
        # k < 10, so every user in a cell gets a distinct subject
        s_idx = (i * 7 + i // 5 + i // 30) % len(SUBJECTS)
        subject = SUBJECTS[s_idx]
        # R28: the SUBJECT-level holdout — the last N subjects never
        # enter training; their moments are the frozen eval set. A
        # holdout purpose NAMES a subject training never saw, so the
        # temporal split's verbatim purpose / subject overlap dies.
        holdout = s_idx >= len(SUBJECTS) - holdout_n
        purpose = tmpl.replace("{ s }", subject)

        filters = {"expand": True, "any": True}
        if vec_k:
            filters["vec_k"] = vec_k
        s = sess_mod.open_session(conn, project=f"sim/{project}",
                                  purpose=purpose, synthetic=True,
                                  allow_multiple=True)
        out = rec_mod.recommend(conn, purpose, k=25, model="r0",
                                session=s["session_uid"],
                                filters=filters, seed=seed + i)
        event_id = out.get("event_id")
        # out["rows"] IS the served slate: letter + rank + asset per row
        rows = out.get("rows") or []
        aids = [r["asset_id"] for r in rows]
        if not aids:
            # empty recall — the user never saw a slate: drop the
            # session AND its event (no orphan)
            conn.execute("DELETE FROM asset_events WHERE session_id=?",
                         (s["session_id"],))
            conn.execute("DELETE FROM sessions WHERE session_id=?",
                         (s["session_id"],))
            conn.commit()
            continue
        served_order = [r["asset_id"] for r in rows]
        letter_by_aid = {r["asset_id"]: r.get("letter") for r in rows}

        # the R0-blind semantic anchor: one query embed per user, and
        # the cosine over the SERVED slate — R28: the global top-300
        # touched 9.7% of R0's lexical candidates (the semantic
        # component was dead weight on 90% of the slate); the slate's
        # own vectors are one dot-product away in the cached matrix
        desc_cos = {}
        if model:
            qv = vec_mod.embed_query(purpose)
            if qv:
                ids, mat = vec_mod._matrix(conn, model)
                if ids:
                    q = np.frombuffer(qv, dtype=np.float16).astype(
                        np.float32)
                    pos = {aid: j for j, aid in enumerate(ids)}
                    for aid in aids:
                        j = pos.get(aid)
                        if j is not None:
                            desc_cos[aid] = round(float(mat[j] @ q), 4)

        feats = _candidate_features(conn, aids)
        terms = _purpose_terms(purpose)
        us = {}
        for aid in aids:
            us[aid] = _utility(feats[aid], arch["weights"], terms,
                               desc_cos.get(aid, 0.0),
                               _latent(s_idx, aid, seed),
                               reuse.get((project, aid), 0), rng)
        picked, none_draw, skip_draw = _select(us, served_order, tau, rng)
        for aid in picked:
            reuse[(project, aid)] = reuse.get((project, aid), 0) + 1

        sess_row = sess_mod.resolve(conn, s["session_uid"])
        for aid in picked:
            sess_mod.record_event(conn, "extract", asset_id=aid,
                                  session=sess_row, implicit=False,
                                  purpose_note=purpose)
        conn.commit()
        sess_mod.close_session(conn, s["session_uid"])

        manifest["moments"].append({
            "i": i, "uid": s["session_uid"], "project": f"sim/{project}",
            "archetype": arch["name"], "purpose": purpose,
            "subject": subject, "subject_idx": s_idx, "holdout": holdout,
            "event_id": event_id, "seed": seed + i,
            "slate": [{"letter": letter_by_aid.get(aid), "asset_id": aid,
                       "u": us[aid], "kind": (feats.get(aid) or {}).get("kind"),
                       "served_pos": served_order.index(aid)}
                      for aid in aids],
            "accepted": picked,
            "batch": len(picked), "none": none_draw, "skip": skip_draw,
        })
        if (i + 1) % 25 == 0:
            print(f"  {i + 1}/{users_n} users  "
                  f"({time.monotonic() - t0:.0f}s)", flush=True)

    manifest["ms"] = round((time.monotonic() - t0) * 1000, 1)
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=1)

    # ------------------------------------------------ calibration table
    ms = manifest["moments"]
    batches = [m["batch"] for m in ms]
    n_acc = sum(batches)
    none_n = sum(1 for m in ms if m["none"])
    skip_n = sum(1 for m in ms if m["skip"])
    seen: dict = {}
    for m in ms:
        for a in m["accepted"]:
            seen[a] = seen.get(a, 0) + 1
    repeats = sum(1 for v in seen.values() if v >= 2)
    print(f"\nsim users {len(ms)}   moments {len(ms)}   "
          f"accepted {n_acc}   {manifest['ms'] / 1000:.0f}s")
    batched = [m for m in ms if not m["none"] and not m["skip"]]
    # the calibration statistic is batched @ FULL slate: a thin slate
    # truncates the batch (min(want, n)) — the real 7.4 was measured on
    # full slates, so the comparison is full-slate-only (R28's 3k run
    # read 6.5 overall / 7.46 full-slate)
    full = [m for m in batched if len(m["slate"]) >= 24]
    print(f"  accepted/moment  mean {n_acc / max(1, len(ms)):.1f}  "
          f"max {max(batches) if batches else 0}"
          f"   (batched: {n_acc / max(1, len(batched)):.1f} ;"
          f" batched @ full slate: "
          f"{sum(m['batch'] for m in full) / max(1, len(full)):.1f},"
          f" n={len(full)})"
          f"      (real: {REAL['accepted_mean']} / {REAL['accepted_max']})")
    print(f"  none {none_n} ({100.0 * none_n / max(1, len(ms)):.1f}%)   "
          f"skip {skip_n} ({100.0 * skip_n / max(1, len(ms)):.1f}%)"
          f"      (real none-vs-taken: {REAL['none_vs_taken']})")
    print(f"  repeat assets {repeats}  of {len(seen)} distinct"
          f"      (real: {REAL['repeat_assets']})")
    # R28: the independence + holdout accounting (the review's leakage
    # table, printed at generation time)
    purposes = {m["purpose"] for m in ms}
    ho = [m for m in ms if m.get("holdout")]
    ho_purp = {m["purpose"] for m in ho}
    tr_purp = {m["purpose"] for m in ms if not m.get("holdout")}
    print(f"  distinct purposes {len(purposes)} of {len(ms)}   "
          f"holdout: {len(ho)} moments, subjects "
          f"{sorted({m['subject_idx'] for m in ho})}, purposes shared "
          f"with train {len(ho_purp & tr_purp)}")
    if vec_k:
        print(f"  vec tier: k={vec_k} (v2 candidate set)")
    if out_path:
        print(f"  -> {out_path}")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--engine",
                    default=os.path.dirname(os.path.dirname(
                        os.path.abspath(__file__))) + "/../asset-engine")
    ap.add_argument("--db", required=True,
                    help="the SIM db (a copy of the engine db — the "
                         "journal is wiped with --wipe-journal)")
    ap.add_argument("--users", type=int, default=200)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default=None,
                    help="the ground-truth manifest (default: "
                         "<dir of db>/sim_manifest.json)")
    ap.add_argument("--wipe-journal", action="store_true",
                    help="DELETE sessions + asset_events in the sim db "
                         "first (the copy's journal is not the sim's)")
    ap.add_argument("--holdout-subjects", type=int, default=2,
                    help="the last N subjects of the pool are the "
                         "frozen eval set — never trained on (R28)")
    ap.add_argument("--vec-k", type=int, default=0,
                    help="the vec tier's k — the v2 candidate set "
                         "(0 = R0's lexical recall only)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    engine = os.path.abspath(os.path.expanduser(a.engine))
    sys.path.insert(0, engine)
    from asset_engine import db as dbmod
    conn = dbmod.init_db(a.db)
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.db)),
                                "sim_manifest.json")
    m = simulate(conn, a.users, a.seed, out, a.wipe_journal,
                 holdout_n=a.holdout_subjects, vec_k=a.vec_k)
    if a.json:
        print(json.dumps({"moments": len(m["moments"]),
                          "out": out}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())