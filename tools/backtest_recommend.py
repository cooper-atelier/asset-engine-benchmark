#!/usr/bin/env python3
"""tools/backtest_recommend.py — the recommendation ladder's journal-native
metrics (engine decision 0011, review §4.8).

    python tools/backtest_recommend.py [--db PATH] [--cap 25]
        [--flags expand,any] [--vec K] [--model v0] [--paired | --no-paired]
        [--out results/recommend/backtest.json] [--json]

Two layers:

  probe (read-only)  Every JOURNAL MOMENT — the engine's ONE rule
                     (journal_moments): a session with recommend events
                     yields one moment per recommend event (key
                     rec-<event_id>, slate = the stored candidates); an
                     extract-only session yields stated purposes; test
                     sessions are excluded — replays through the engine's
                     REAL recall (the REAL purposes are the probe;
                     --synthetic-file rides along as a SECONDARY tuning
                     set, reported under probe.synthetic, never gated),
                     measuring what the ladder was supposed to see:
                       coverage_recall   taken assets inside the top-cap
                          recall — the improvable lower bound, THE GATE
                       coverage_slate    taken assets inside the frozen
                          candidates the ladder ACTUALLY rendered — the
                          reranker's historical ceiling
                       accepted@k      moments with ≥1 taken asset in top-cap
                       none-vs-taken   moments where recall offered nothing
                                       but the agent took assets anyway —
                                       the browse layer's share
                       repeat          assets taken across ≥2 moments

  paired (WRITES recommend events)  Replays each moment through
                     recommend() with --model and reads the event's
                     scores/scores_r0 — both in OPTIONS space — into the
                     first taken asset's rank under the model vs under R0.
                     recommend() journals, so paired mode wants a COPY of
                     the db; probe is safe on the live journal.

The engine resolves as $AE_ENGINE > the sibling ../asset-engine (the
run_eval.py convention). Provenance: engine_rev + generated_at + inputs —
a score is only comparable if the engine revision is labeled.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone


def resolve_engine(explicit: str | None) -> str:
    cand = (explicit or os.environ.get("AE_ENGINE")
            or os.path.join(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))), "..", "asset-engine"))
    cand = os.path.abspath(cand)
    if not os.path.isdir(os.path.join(cand, "asset_engine")):
        sys.exit(f"no engine checkout at {cand} "
                 "(--engine / $AE_ENGINE / sibling ../asset-engine)")
    return cand


def engine_rev(engine: str, override: str | None = None) -> str | None:
    """--engine-rev > $AE_REV > git HEAD of the engine checkout
    (-dirty when the working tree has changes)."""
    if override:
        return override
    if os.environ.get("AE_REV"):
        return os.environ["AE_REV"]
    try:
        head = subprocess.run(
            ["git", "-C", engine, "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10)
        if head.returncode != 0:
            return None
        dirty = subprocess.run(["git", "-C", engine, "status", "--porcelain"],
                               capture_output=True, text=True,
                               timeout=20).stdout.strip()
        return head.stdout.strip() + ("-dirty" if dirty else "")
    except Exception:
        return None


def moments(conn, limit: int | None = None,
            include_synthetic: bool = False) -> list[dict]:
    """The journal's decision moments — the ENGINE's single rule
    (journal_moments): a session with recommend events yields one moment
    per recommend event (key = the event, slate = the stored candidates);
    an extract-only session yields stated purposes (inherited purposes
    create no moment); test AND synthetic sessions are excluded (the
    engine's journal_moments rule — review Q3/R26-3 + the R27 sim
    contract: the virtual user never enters the gate)."""
    from asset_engine import recommend as rec
    return rec.journal_moments(conn, limit=limit,
                               include_synthetic=include_synthetic)["moments"]


def repeat_assets(conn) -> int:
    """Assets taken across ≥2 moments — the reuse signal the ladder's
    shrinkage gate reads."""
    r = conn.execute("""SELECT COUNT(*) FROM (
        SELECT asset_id FROM asset_events
         WHERE kind IN ('extract','deposit') AND asset_id IS NOT NULL
         GROUP BY asset_id
        HAVING COUNT(DISTINCT session_id || '|' ||
                         COALESCE(purpose_note, '')) >= 2)""").fetchone()
    return r[0] if r else 0


def probe(conn, ms: list[dict], flags: dict, cap: int,
          queries: list[dict] | None = None) -> dict:
    """THE REAL PURPOSES are the probe (review R26-1/B-1): the journal's
    purpose_notes are the agent-written task descriptions — the real
    distribution. Synthetic queries (F2) ride `queries` as a SECONDARY
    tuning set, reported under their own label; they never enter the
    coverage gate (the gate is coverage_real). TWO coverage numbers
    (R26-2): coverage_recall — a fresh top-cap replay, the improvable
    lower bound v2 targets; coverage_slate — the assets the ladder
    ACTUALLY rendered (each recommend moment's frozen candidate list),
    the reranker's historical ceiling."""
    from asset_engine import search as search_mod
    per = []
    covered = taken_all = zero = 0
    slate_total = slate_covered = 0
    by_key = {m["key"]: m for m in ms}
    for m in ms:
        try:
            rows = search_mod.search(conn, query=m["purpose"], limit=cap,
                                     **flags)
        except Exception:
            rows = []
        ids = {r["asset_id"] for r in rows}
        taken = set(m["taken"])
        c = len(taken & ids)
        covered += c
        taken_all += len(taken)
        if c == 0:
            zero += 1
        entry = {"key": m["key"], "session_id": m["session_id"],
                 "purpose": m["purpose"][:80], "taken": len(taken),
                 "covered": c}
        if m.get("slate") is not None:
            sc = len(taken & set(m["slate"]))
            slate_total += len(taken)
            slate_covered += sc
            entry["slate_covered"] = sc
        per.append(entry)
    n = len(ms)
    out = {"source": "real", "moments": n, "acceptances": taken_all,
           "covered": covered,
           # the REAL purposes are the gate (R27-6): the synthetic set
           # rides probe.synthetic with gate:False, never this number
           "gate": True,
           "coverage_pct": round(100.0 * covered / taken_all, 1)
           if taken_all else None,
           "coverage_recall_pct": round(100.0 * covered / taken_all, 1)
           if taken_all else None,
           "coverage_slate_pct": round(100.0 * slate_covered / slate_total, 1)
           if slate_total else None,
           "slate_moments": sum(1 for m in ms if m.get("slate") is not None),
           "accepted_at_k": round(100.0 * (n - zero) / n, 1) if n else None,
           "none_vs_taken": zero,
           "repeat_assets": repeat_assets(conn),
           "flags": flags, "cap": cap, "per_moment": per}
    if queries:
        out["synthetic"] = _probe_synthetic(conn, queries, by_key, flags,
                                            cap, ms)
    return out


def _probe_synthetic(conn, queries: list[dict], by_key: dict, flags: dict,
                     cap: int, ms: list[dict]) -> dict:
    """The secondary tuning set (review R26-1): F2's generated queries,
    replayed against the moment they were generated from (`moment_key`)
    or — unkeyed — the whole acceptance pool. REPORTED, never gated: a
    synthetic query tuned to a template description rewards the retriever
    for matching its own generator (Goodhart), so the gate stays on the
    real purposes."""
    from asset_engine import search as search_mod
    pool = sorted({a for m in ms for a in m["taken"]})
    pool_set = set(pool)
    per = []
    covered = taken_all = 0
    for q in queries:
        text = (q.get("query") or "").strip()
        if not text:
            continue
        m = by_key.get(q.get("moment_key"))
        target = set(m["taken"]) if m else pool_set
        try:
            rows = search_mod.search(conn, query=text, limit=cap, **flags)
        except Exception:
            rows = []
        ids = {r["asset_id"] for r in rows}
        c = len(target & ids)
        covered += c
        taken_all += len(target)
        per.append({"query": text[:80], "moment_key": q.get("moment_key"),
                    "target": len(target), "covered": c})
    return {"source": "synthetic", "queries": len(per),
            "acceptances": taken_all, "covered": covered,
            "coverage_pct": round(100.0 * covered / taken_all, 1)
            if taken_all else None,
            "gate": False, "per_query": per}


def paired(conn, ms: list[dict], model: str, cap: int) -> dict | None:
    """Replay each moment through recommend() and compare the first taken
    asset's rank under the model vs under R0 (both vectors are in OPTIONS
    space; ranks are seed-invariant — letters only relabel)."""
    from asset_engine import recommend as rec
    import asset_engine.session as sess_mod
    back = sess_mod.open_session(conn, project=None,
                                 purpose="recommend backtest (paired)")
    wins = losses = ties = 0
    gains = []
    per = []
    no_model = False
    for i, m in enumerate(ms):
        out = rec.recommend(conn, m["purpose"], model=model, k=cap,
                            project=m["project"], seed=1000 + i,
                            session=back["session_uid"])
        eid = out.get("event_id")
        d = (json.loads(conn.execute(
                "SELECT detail FROM asset_events WHERE event_id=?",
                (eid,)).fetchone()[0]) if eid else {})
        sv, sr = d.get("scores"), d.get("scores_r0")
        if sv is None or sr is None:
            no_model = True
            per.append({"purpose": m["purpose"][:60], "model": "n/a"})
            continue
        order = d.get("cand_order") or []
        letter_of = {c["asset_id"]: c["letter"] for c in order}
        opts = {o["id"]: i for i, o in enumerate(
            (d.get("render") or {}).get("options") or [])}

        def rank_of(vec, asset):
            """The asset's position when the options are sorted by the
            vector (best first) — the rank the rung would have served it
            at. Both vectors are in OPTIONS space, so the sort is the
            served order."""
            letter = letter_of.get(asset)
            if letter is None:
                return None
            i = opts.get(letter)
            if i is None:
                return None
            order_idx = sorted(range(len(vec)), key=lambda j: -vec[j])
            return order_idx.index(i)

        rv = min((x for x in (rank_of(sv, a) for a in m["taken"])
                  if x is not None), default=None)
        rr = min((x for x in (rank_of(sr, a) for a in m["taken"])
                  if x is not None), default=None)
        if rv is None and rr is None:
            per.append({"purpose": m["purpose"][:60], "verdict": "absent"})
            continue
        if rv is None:
            losses += 1
            verdict = "r0-only"
        elif rr is None:
            wins += 1
            gains.append(999)
            verdict = "v0-only"
        elif rv < rr:
            wins += 1
            gains.append(rr - rv)
            verdict = "v0"
        elif rr < rv:
            losses += 1
            gains.append(rv - rr)
            verdict = "r0"
        else:
            ties += 1
            verdict = "tie"
        per.append({"purpose": m["purpose"][:60], "r0_rank": rr,
                    "model_rank": rv, "verdict": verdict})
    n = wins + losses + ties
    return {"model": model, "moments": len(ms), "wins": wins,
            "losses": losses, "ties": ties, "no_model": no_model,
            "win_rate": round((wins + 0.5 * ties) / n, 3) if n else None,
            "median_rank_gain": (sorted(gains)[len(gains) // 2]
                                 if gains else None),
            "backtest_session": back["session_uid"], "per_moment": per}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--engine", help="engine checkout ($AE_ENGINE > "
                    "sibling ../asset-engine)")
    ap.add_argument("--db", help="journal db (default: <engine>/data/"
                    "assets.db; paired mode wants a COPY)")
    ap.add_argument("--cap", type=int, default=25)
    ap.add_argument("--include-synthetic", action="store_true",
                    help="the SIM's own backtest: count the simulator's "
                    "synthetic moments (the real gate always excludes "
                    "them)")
    ap.add_argument("--flags", default="expand,any",
                    help="comma list of recall flags (expand,any,exact,"
                         "substring)")
    ap.add_argument("--vec", type=int, default=0,
                    help="vector-recall quota (the v2 tier): vec_k rides "
                         "the probe's flags — needs `ae vec build` in the "
                         "db (0 = lexical only)")
    ap.add_argument("--model", default="v0", choices=("r0", "v0"))
    ap.add_argument("--limit", type=int, help="most recent N moments")
    ap.add_argument("--synthetic-file",
                    help="JSONL of {\"query\": ..., \"moment_key\": ...} — "
                         "the F2 tuning set, reported under probe.synthetic "
                         "(NEVER the coverage gate)")
    ap.add_argument("--paired", dest="paired", action="store_true",
                    default=True)
    ap.add_argument("--no-paired", dest="paired", action="store_false")
    ap.add_argument("--engine-rev", default=None)
    ap.add_argument("--out")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    engine = resolve_engine(args.engine)
    sys.path.insert(0, engine)
    db = args.db or os.path.join(engine, "data", "assets.db")
    if not os.path.exists(db):
        sys.exit(f"no journal db at {db}")

    from asset_engine import db as dbmod
    conn = dbmod.connect(db)
    flags = {}
    for f in args.flags.split(","):
        f = f.strip()
        if f == "any":
            flags["any_"] = True
        elif f:
            flags[f] = True
    if args.vec:
        flags["vec_k"] = args.vec

    synth = None
    if args.synthetic_file:
        synth = []
        with open(args.synthetic_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    synth.append(json.loads(line))

    t0 = time.monotonic()
    ms = moments(conn, args.limit,
                 include_synthetic=args.include_synthetic)
    # schema_ver 2 (review Q8): moment_key + dual coverage (recall vs
    # slate) + real/synthetic labels + readout/experiment provenance —
    # fields that change what the numbers MEAN
    res = {"schema_ver": 2,
           "engine_rev": engine_rev(engine, args.engine_rev),
           "engine": engine, "db": db,
           "generated_at": datetime.now(timezone.utc)
           .strftime("%Y-%m-%dT%H:%M:%SZ"),
           "probe": probe(conn, ms, flags, args.cap, queries=synth)}
    res["paired"] = (paired(conn, ms, args.model, args.cap)
                     if args.paired and ms else None)
    res["ms"] = round((time.monotonic() - t0) * 1000, 1)

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
        return 0
    p = res["probe"]
    if p["coverage_slate_pct"] is not None:
        slate = (f"  slate {p['coverage_slate_pct']}% over "
                 f"{p['slate_moments']} recommend moment(s)")
    else:
        # n/a is a fact, not a failure: most moments predate the
        # recommend event, so no frozen candidate list exists to score
        slate = (f"  slate n/a (0/{p['moments']} moments have a "
                 f"frozen candidate list)")
    print(f"probe   {p['covered']}/{p['acceptances']} acceptances in the "
          f"top-{p['cap']} recall ({p['coverage_pct']}%) over {p['moments']} "
          f"moments — accepted@k {p['accepted_at_k']}%, none-vs-taken "
          f"{p['none_vs_taken']}, repeat {p['repeat_assets']}{slate}")
    syn = p.get("synthetic")
    if syn:
        print(f"synth   {syn['covered']}/{syn['acceptances']} over "
              f"{syn['queries']} tuning queries ({syn['coverage_pct']}%) "
              f"— reported, never gated")
    pr = res.get("paired")
    if pr:
        print(f"paired  {pr['model']}: {pr['wins']}W/{pr['losses']}L/"
              f"{pr['ties']}T  win_rate {pr['win_rate']}"
              + ("  [no model path — scores null]" if pr["no_model"] else ""))
    if args.out:
        print(f"-> {args.out}   ({res['ms']} ms)")
    return 0


if __name__ == "__main__":
    sys.exit(main())