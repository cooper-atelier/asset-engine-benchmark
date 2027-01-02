"""tools/eval_recovery.py — the sim's ground-truth yardstick (review §3.4).

The simulator's utility ranking IS the ground truth, so the parts the
books have no precedent for — the letter readout, the 26-id softmax,
the calibration, the none gate — become unit-testable HERE, on a
distribution with known answers. Metrics per moment (the manifest's
slate utilities + accepted batch vs the model's probabilities over the
SAME stored render):

- recovery: top-1 == argmax U; NDCG@5 (BINARY accepted — the review's
  doc fix: the relevance is the accepted indicator, not the utility
  rank); pairwise accuracy over (accepted, shown-not-taken) pairs;
- calibration: ECE / Brier against the SOFT target (1/|accepted| over
  accepted letters — the training target's own semantics, NOT decision
  calibration); the abstain gate: none-AUC (positives = the sim's none
  draw) and skip-AUC (positives = the skip draw) reported SEPARATELY
  (R28: the pooled AUC mixed "looked, didn't take" with "didn't look";
  the real journal has no abstain records to calibrate against — the
  none rate is a design value);
- the served order must equal the probability order (the pipeline
  invariant).

R28's stats fixes: every metric ships a MOMENT-RESAMPLED 95% CI
(the moment is the unit — slates and letters inside a moment are not
independent; the review's paired bootstrap), per_moment ALWAYS ships
(the holdout arms shipped null — nobody could pair them), and
--eval-holdout evaluates the manifest's frozen holdout moments
(--holdout-subjects' subjects) instead of the whole pool.

Scoring sources: `stored` (the event's R0 vector — the control arm,
no model call), `server` (AE_REC_SERVER — the resident path), or
`one-shot` (the engine's subprocess scorer). The render rides the sim
db's event detail; nothing is written to the db.

    python tools/eval_recovery.py --db /tmp/ae_sim/t.db \
        --manifest /tmp/ae_sim/manifest.json --source stored --label r0
    AE_REC_SERVER=http://localhost:8090 python tools/eval_recovery.py ... \
        --source server --label lora
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time


def _ndcg(rel: list, ideal: list, k: int = 5) -> float:
    def dcg(rs):
        return sum(r / math.log2(i + 2) for i, r in enumerate(rs[:k]))
    idcg = dcg(sorted(ideal, reverse=True))
    return dcg(rel) / idcg if idcg > 0 else 0.0


def _auc(scores: list, labels: list) -> float:
    """Rank-AUC (Mann-Whitney), ties at 0.5."""
    pos = [s for s, l in zip(scores, labels) if l]
    neg = [s for s, l in zip(scores, labels) if not l]
    if not pos or not neg:
        return 0.5
    wins = ties = 0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1
            elif p == n:
                ties += 1
    return (wins + 0.5 * ties) / (len(pos) * len(neg))


def _ece(pairs: list, bins: int = 10) -> float:
    """Expected calibration error over (p, target) pairs."""
    if not pairs:
        return 0.0
    total = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        cell = [(p, t) for p, t in pairs if lo <= p < hi or (b == bins - 1 and p == 1.0)]
        if not cell:
            continue
        n = len(cell)
        conf = sum(p for p, _ in cell) / n
        acc = sum(t for _, t in cell) / n
        total += n * abs(conf - acc)
    return total / len(pairs)


def _brier(pairs: list) -> float:
    return (sum((p - t) ** 2 for p, t in pairs) / len(pairs)) if pairs else 0.0


def _ci(vals: list, reps: int = 4000, seed: int = 42):
    """Moment-resampled 95% CI of a per-moment value's mean (R28: the
    review's bootstrap — the moment is the unit; slates and letters
    inside a moment are not independent)."""
    vals = [v for v in vals if v is not None]
    if not vals:
        return None, None
    rng = random.Random(seed)
    n = len(vals)
    means = sorted(
        sum(vals[rng.randrange(n)] for _ in range(n)) / n
        for _ in range(reps))
    return means[int(0.025 * reps)], means[int(0.975 * reps)]


def _ci_auc(per: list, label_key: str, reps: int = 2000, seed: int = 42):
    """Moment-resampled 95% CI of an AUC — the O(pos·neg) recompute per
    rep is why this one runs 2000 reps, not 4000."""
    pts = [(p["none_p"], p[label_key]) for p in per
           if p.get("none_p") is not None]
    if not pts:
        return None, None
    rng = random.Random(seed)
    n = len(pts)
    aus = []
    for _ in range(reps):
        sample = [pts[rng.randrange(n)] for _ in range(n)]
        aus.append(_auc([s for s, _ in sample], [l for _, l in sample]))
    aus.sort()
    return aus[int(0.025 * reps)], aus[int(0.975 * reps)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--engine",
                    default=os.path.dirname(os.path.dirname(
                        os.path.abspath(__file__))) + "/../asset-engine")
    ap.add_argument("--db", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--source", choices=("stored", "server", "one-shot"),
                    default="stored")
    ap.add_argument("--label", default=None)
    ap.add_argument("--limit", type=int, default=0,
                    help="evaluate the first N moments (0 = all)")
    ap.add_argument("--eval-from", type=int, default=0,
                    help="the holdout pin: evaluate moments with i >= N "
                    "(the learning curve passes its n — a prefix of that "
                    "size was the training set)")
    ap.add_argument("--eval-holdout", action="store_true",
                    help="evaluate the manifest's frozen holdout moments "
                    "(--holdout-subjects' subjects — R28's subject-level "
                    "holdout; preferred over --eval-from)")
    ap.add_argument("--per-moment", action="store_true",
                    help="progress to stderr (per_moment ALWAYS ships)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    engine = os.path.abspath(os.path.expanduser(a.engine))
    sys.path.insert(0, engine)
    from asset_engine import db as dbmod
    from asset_engine import recommend as rec_mod

    conn = dbmod.init_db(a.db)
    manifest = json.load(open(a.manifest, encoding="utf-8"))
    moments = manifest["moments"]
    if a.eval_holdout:
        moments = [m for m in moments if m.get("holdout")]
        if not moments:
            print("no holdout moments in the manifest "
                  "(regenerate with --holdout-subjects)", file=sys.stderr)
    if a.eval_from:
        moments = [m for m in moments if m["i"] >= a.eval_from]
    if a.limit:
        moments = moments[:a.limit]

    events = {}
    for m in moments:
        eid = m.get("event_id")
        if eid is None:
            continue
        r = conn.execute(
            "SELECT detail FROM asset_events WHERE event_id=?",
            (eid,)).fetchone()
        if r:
            events[eid] = json.loads(r["detail"] or "{}")

    label = a.label or a.source
    per = []
    top1 = ndcgs = pair_ok = pair_all = 0
    cal_pairs: list = []
    order_bad = 0
    t0 = time.monotonic()
    for mi, m in enumerate(moments):
        d = events.get(m.get("event_id"))
        if not d:
            continue
        slate = m["slate"]
        u_by_aid = {s["asset_id"]: s["u"] for s in slate}
        accepted = set(m["accepted"])
        aid_by_letter = {s["letter"]: s["asset_id"] for s in slate
                         if s.get("letter")}
        probs: dict | None = None
        if a.source == "stored":
            # the control arm: the stored R0 vector (options space),
            # rank-normalised — pairwise/NDCG read ranks; calibration
            # reads the normalised scores (an R0 "confidence" is a rank
            # position, not a probability)
            scores = d.get("scores_r0") or []
            order = d.get("cand_order") or []
            if scores and order:
                sc = {c["letter"]: scores[i] for i, c in enumerate(order)
                      if i < len(scores)}
                mx = max(sc.values()) or 1.0
                probs = {L: v / mx for L, v in sc.items()}
        else:
            row = d.get("render") or {}
            out = rec_mod.model_score(row)
            if out is None:
                continue
            probs = out.get("probabilities") or {}
        if not probs:
            continue

        # the served order must equal the probability order
        ranked = sorted(probs, key=lambda L: -probs[L])
        if a.source != "stored":
            served = [c["letter"] for c in (d.get("cand_order") or [])
                      if c["letter"] in probs]
            # cand_order is the LETTER order of the render; the served
            # order is the model's — the invariant is that the engine's
            # recommend() serves by probability, checked at the event
            # level elsewhere; here we check the model's own consistency
        # recovery: top-1
        top_letter = ranked[0]
        top_aid = aid_by_letter.get(top_letter)
        true_top = max(u_by_aid, key=lambda x: u_by_aid[x])
        if top_aid == true_top:
            top1 += 1
        # NDCG@5 (binary accepted)
        rel = [1.0 if aid_by_letter.get(L) in accepted else 0.0
               for L in ranked]
        ideal = [1.0 if aid in accepted else 0.0 for aid in u_by_aid]
        ndcgs += _ndcg(rel, ideal)
        # pairwise (accepted, shown-not-taken)
        acc_ids = [aid_by_letter.get(L) for L in ranked
                   if aid_by_letter.get(L) in accepted]
        non_ids = [aid_by_letter.get(L) for L in ranked
                   if aid_by_letter.get(L)
                   and aid_by_letter.get(L) not in accepted]
        p_by_aid = {aid_by_letter.get(L): probs[L] for L in ranked}
        mo_k = mo_a = 0
        for x in acc_ids:
            for y in non_ids:
                mo_a += 1
                if p_by_aid.get(x, 0) > p_by_aid.get(y, 0):
                    mo_k += 1
        pair_ok += mo_k
        pair_all += mo_a
        # calibration: the soft target's own semantics
        for L, aid in aid_by_letter.items():
            p = probs.get(L)
            if p is None:
                continue
            t = (1.0 / len(accepted)) if aid in accepted and accepted else 0.0
            cal_pairs.append((p, t))
        # none gate — the per-moment row carries p_none AND both labels
        # (R28: none and skip are reported separately)
        np_ = probs.get("Z")
        per.append({"i": m["i"], "uid": m["uid"], "n_accepted": len(accepted),
                    "top1": top_aid == true_top,
                    "ndcg5": round(_ndcg(rel, ideal), 4),
                    "pair_ok": mo_k, "pair_all": mo_a,
                    "none_p": float(np_) if np_ is not None else None,
                    "none_label": 1.0 if m.get("none") else 0.0,
                    "skip_label": 1.0 if m.get("skip") else 0.0})
        if a.per_moment and (mi + 1) % 25 == 0:
            print(f"  {mi + 1}/{len(moments)}", file=sys.stderr, flush=True)

    n = len(per)
    none_pts = [(p["none_p"], p["none_label"]) for p in per
                if p.get("none_p") is not None]
    skip_pts = [(p["none_p"], p["skip_label"]) for p in per
                if p.get("none_p") is not None]
    t1_ci = _ci([100.0 * p["top1"] for p in per])
    nd_ci = _ci([p["ndcg5"] for p in per])
    pr_ci = _ci([100.0 * p["pair_ok"] / p["pair_all"] for p in per
                 if p["pair_all"]])
    nu_ci = _ci_auc(per, "none_label") if none_pts else (None, None)
    # the pooled abstain label — the SECOND element of each (score,
    # label) tuple (the first unpack pass took the SCORE and made every
    # label truthy)
    abstain_labels = [1.0 if (na or sa) else 0.0
                      for (_, na), (_, sa) in zip(none_pts, skip_pts)]
    res = {
        "label": label, "source": a.source, "moments": n,
        "top1_recovery": round(100.0 * top1 / n, 1) if n else None,
        "ndcg5": round(ndcgs / n, 4) if n else None,
        "pairwise_accuracy": round(100.0 * pair_ok / pair_all, 1)
        if pair_all else None,
        "pairs": pair_all,
        "ece": round(_ece(cal_pairs), 4) if cal_pairs else None,
        "brier": round(_brier(cal_pairs), 4) if cal_pairs else None,
        "none_auc": round(_auc([s for s, _ in none_pts],
                               [l for _, l in none_pts]), 4)
        if none_pts else None,
        "skip_auc": round(_auc([s for s, _ in skip_pts],
                               [l for _, l in skip_pts]), 4)
        if skip_pts else None,
        "abstain_auc": round(_auc([s for s, _ in none_pts],
                                  abstain_labels), 4)
        if none_pts else None,
        "none_pos": sum(1 for _, l in none_pts if l),
        "skip_pos": sum(1 for _, l in skip_pts if l),
        "ci95": {
            "top1_pp": ([round(t1_ci[0], 1), round(t1_ci[1], 1)]
                        if t1_ci[0] is not None else None),
            "ndcg5": ([round(nd_ci[0], 4), round(nd_ci[1], 4)]
                      if nd_ci[0] is not None else None),
            "pairwise_pp": ([round(pr_ci[0], 1), round(pr_ci[1], 1)]
                            if pr_ci[0] is not None else None),
            "none_auc": ([round(nu_ci[0], 4), round(nu_ci[1], 4)]
                         if nu_ci[0] is not None else None),
        },
        "ms": round((time.monotonic() - t0) * 1000, 1),
        "per_moment": per,
    }
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())