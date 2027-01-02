"""tools/learning_curve.py — "are 200 moments enough?" made MEASURABLE.

The simulator's ground truth is known, so the sweep that the real
journal could only answer in 8-10 weeks becomes a machine run: for each
n in the sweep, train on the temporal prefix, evaluate recovery on the
held-out tail, and report with a moment-bootstrap CI. The saturation
point gives the REAL data requirement's lower bound (valid while the
sim is noisier than reality — the calibration table's job).

    python tools/learning_curve.py --db /tmp/ae_sim2000/t.db \
        --manifest /tmp/ae_sim2000/manifest.json --ns 20,50,100,200,500 \
        --runs /tmp/ae_sim2000/curve

Each point: run_v1 (export+split+train, reusing the pool) → a resident
server on the merged adapter → eval_recovery --source server
--per-moment → kill → bootstrap CI over moments. `stored` adds the R0
control arm (no server). Results ride curve/results.json — one row per
n, the curve is the table.

The eval moments are the FROZEN HOLDOUT SET (R28: the manifest's
--holdout-subjects moments, shared by every point and by the R0
control arm — the temporal tail was neither frozen nor leaked-checked;
`--eval-all` restores the old whole-manifest behavior). Every point
ships the PAIRED bootstrap against the R0 arm (moment-paired 95% CI
+ P(diff>0) — the review's test: a point estimate without it is not
an effect). `--accum` rides through to the trainer (the optimizer
step count is a knob, not an accident of micro-batch packing).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time


def _bootstrap_ci(per: list, key: str, reps: int = 1000, seed: int = 7):
    """Moment-level bootstrap 95% CI (moments are the unit — slates and
    letters inside a moment are not independent)."""
    vals = [m[key] for m in per if m.get(key) is not None]
    if not vals:
        return None, None
    rng = random.Random(seed)
    n = len(vals)
    means = []
    for _ in range(reps):
        s = [vals[rng.randrange(n)] for _ in range(n)]
        means.append(sum(s) / n)
    means.sort()
    return means[int(0.025 * reps)], means[int(0.975 * reps)]


def _paired(per_a: list, per_b: list, metric: str, reps: int = 4000,
            seed: int = 7):
    """Moment-PAIRED bootstrap of mean(B - A) over the shared moments
    (R28: the review's test — per_moment rows on both arms, resampled
    by moment index). metric: top1 | ndcg5 | pairwise."""
    ra = {p["i"]: p for p in per_a}

    def val(p):
        if metric == "top1":
            return 100.0 * p["top1"]
        if metric == "ndcg5":
            return p["ndcg5"]
        return (100.0 * p["pair_ok"] / p["pair_all"]) if p["pair_all"] \
            else None

    vals = []
    for p in per_b:
        q = ra.get(p["i"])
        vb, va = val(p), (val(q) if q else None)
        if vb is not None and va is not None:
            vals.append(vb - va)
    if not vals:
        return None, None, None
    rng = random.Random(seed)
    n = len(vals)
    means = sorted(
        sum(vals[rng.randrange(n)] for _ in range(n)) / n
        for _ in range(reps))
    p_gt0 = sum(1 for v in vals if v > 0) / n
    return means[int(0.025 * reps)], means[int(0.975 * reps)], p_gt0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--engine",
                    default=os.path.dirname(os.path.dirname(
                        os.path.abspath(__file__))) + "/../asset-engine")
    ap.add_argument("--db", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--ns", default="20,50,100,200",
                    help="comma list of training sizes")
    ap.add_argument("--runs", required=True, help="curve output root")
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--model-dir", default=None)
    ap.add_argument("--venv", default=None)
    ap.add_argument("--kernel", default=None)
    ap.add_argument("--port", type=int, default=8097)
    ap.add_argument("--no-stored", action="store_true",
                    help="skip the R0 control arm")
    ap.add_argument("--accum", type=int, default=1,
                    help="micro-batches per optimizer step (the step "
                         "count is a knob — R28: n=20 at accum 4 ran "
                         "2 steps)")
    ap.add_argument("--eval-all", action="store_true",
                    help="evaluate the WHOLE manifest (the old "
                         "behavior) instead of the frozen holdout set")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    engine = os.path.abspath(os.path.expanduser(a.engine))
    bench = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    runs = os.path.abspath(os.path.expanduser(a.runs))
    os.makedirs(runs, exist_ok=True)
    ns = [int(x) for x in a.ns.split(",") if x.strip()]
    manifest = json.load(open(a.manifest, encoding="utf-8"))
    total = len(manifest["moments"])
    # R28: the frozen holdout set — every point and the R0 control arm
    # evaluate the SAME subject-held-out moments
    has_holdout = any(m.get("holdout") for m in manifest["moments"])
    eval_holdout = has_holdout and not a.eval_all
    rows = []

    venv = a.venv or os.path.expanduser(
        "~/Documents/LLMs/StartLux-Decision-v1-venv/bin/python")
    kernel = a.kernel or os.path.expanduser("~/Documents/LLMs/"
                                            "StartLux-Decision-v1")
    model_dir = a.model_dir or os.path.expanduser(
        "~/Documents/LLMs/StartLux-Decision-v1-4B")

    def server_cmd(merged):
        return [venv, "-m", "startlux_decision.server",
                "--model", merged, "--port", str(a.port)]

    def wait_server(env_extra=None, timeout=180):
        import urllib.request
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            try:
                with urllib.request.urlopen(
                        f"http://localhost:{a.port}/v1/health", timeout=2):
                    return True
            except Exception:
                time.sleep(2)
        return False

    # the R0 control arm — no server, stored scores, the SAME frozen
    # holdout set as every point (the pairing needs it)
    r0_per = None
    if not a.no_stored:
        out = os.path.join(runs, "eval_r0.json")
        cmd = [sys.executable, os.path.join(bench, "tools",
                                            "eval_recovery.py"),
               "--engine", engine, "--db", a.db, "--manifest", a.manifest,
               "--source", "stored", "--label", "r0", "--per-moment",
               "--out", out]
        if eval_holdout:
            cmd.append("--eval-holdout")
        rc = subprocess.run(cmd)
        if rc.returncode == 0:
            r0_row = json.load(open(out))
            r0_per = r0_row.get("per_moment")
            rows.append(r0_row)

    for n in ns:
        if n > total:
            print(f"n={n}: manifest has {total} moments — skipping",
                  flush=True)
            continue
        rdir = os.path.join(runs, f"n{n}")
        train_log = os.path.join(rdir, "train.log")
        merged = os.path.join(rdir, "adapter", "merged")
        if not os.path.isdir(os.path.join(rdir, "adapter")):
            os.makedirs(rdir, exist_ok=True)
            cmd = [sys.executable, os.path.join(bench, "tools", "run_v1.py"),
                   "--engine", engine, "--db", a.db, "--runs", rdir,
                   "--n", str(n), "--epochs", str(a.epochs),
                   "--seed", str(a.seed), "--max-tokens", str(a.max_tokens),
                   "--model-dir", model_dir, "--venv", venv,
                   "--kernel", kernel, "--accum", str(a.accum)]
            if os.path.exists(a.manifest):
                cmd += ["--manifest", a.manifest]
            print(f"\n=== n={n}: train ===", flush=True)
            t0 = time.monotonic()
            with open(train_log, "w") as lf:
                rc = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT)
            print(f"    {time.monotonic() - t0:.0f}s  rc={rc.returncode}"
                  f"  (log: {train_log})", flush=True)
            if rc.returncode != 0:
                rows.append({"n": n, "error": "train failed",
                             "log": train_log})
                continue
        if not os.path.isdir(merged):
            print(f"n={n}: no merged model at {merged} — skipping eval",
                  flush=True)
            rows.append({"n": n, "error": "no merged model"})
            continue
        # serve + evaluate
        out = os.path.join(rdir, "eval.json")
        print(f"=== n={n}: serve + eval ===", flush=True)
        srv = subprocess.Popen(
            server_cmd(merged), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "PYTHONPATH": kernel})
        if not wait_server():
            srv.kill()
            rows.append({"n": n, "error": "server did not start"})
            continue
        try:
            cmd = [sys.executable, os.path.join(bench, "tools",
                                                "eval_recovery.py"),
                   "--engine", engine, "--db", a.db, "--manifest",
                   a.manifest, "--source", "server", "--label", f"lora_n{n}",
                   "--per-moment", "--out", out]
            if eval_holdout:
                # the FROZEN holdout set — never in any point's train/dev
                cmd.append("--eval-holdout")
            else:
                # the old pin: moments >= n were never in this point's
                # train/dev prefix
                cmd += ["--eval-from", str(n)]
            rc = subprocess.run(cmd, env={**os.environ,
                                          "AE_REC_SERVER":
                                              f"http://localhost:{a.port}"})
        finally:
            srv.kill()
            srv.wait()
        if rc.returncode == 0 and os.path.exists(out):
            res = json.load(open(out))
            per = res.get("per_moment") or []
            lo, hi = _bootstrap_ci(per, "top1")
            res["top1_ci95"] = [round(lo, 3), round(hi, 3)] if lo is not None \
                else None
            # the PAIRED test against the R0 arm (R28: the review's
            # bootstrap — a point estimate without it is not an effect)
            if r0_per:
                paired = {}
                for metric in ("top1", "ndcg5", "pairwise"):
                    plo, phi, pg = _paired(r0_per, per, metric)
                    paired[metric] = (
                        {"diff_mean": None, "ci95": None,
                         "p_diff_gt0": None} if plo is None else
                        {"ci95": [round(plo, 4), round(phi, 4)],
                         "p_diff_gt0": round(pg, 3)})
                res["paired_vs_r0"] = paired
            rows.append(res)
        else:
            rows.append({"n": n, "error": "eval failed"})

    # the curve table (the eval column is the frozen holdout set when
    # the manifest has one — every row shares it)
    print(f"\n{'n':>5}  {'top1%':>7}  {'CI95':>14}  {'ndcg5':>7}  "
          f"{'pair%':>6}  {'ece':>6}  {'none_auc':>8}  "
          f"{'paired ndcg CI':>18}  {'P(d>0)':>7}")
    for r in rows:
        if r.get("error"):
            print(f"{r.get('n', '?'):>5}  {r['error']}")
            continue
        ci = r.get("top1_ci95")
        cis = f"[{ci[0]},{ci[1]}]" if ci else "-"
        pv = (r.get("paired_vs_r0") or {}).get("ndcg5") or {}
        pci = pv.get("ci95")
        pcis = f"[{pci[0]},{pci[1]}]" if pci else "-"
        # str() on the optional numerics — the R0 stored arm has no
        # none probability (None), and the format crashed the table
        # (the dump comes after it, so results.json never landed)
        print(f"{r['n'] if 'n' in r else r['label']:>5}  "
              f"{str(r.get('top1_recovery')):>7}  {cis:>14}  "
              f"{str(r.get('ndcg5')):>7}  "
              f"{str(r.get('pairwise_accuracy')):>6}  "
              f"{str(r.get('ece')):>6}  {str(r.get('none_auc')):>8}  "
              f"{pcis:>18}  "
              f"{str(pv.get('p_diff_gt0', '-')):>7}")
    op = a.out or os.path.join(runs, "results.json")
    with open(op, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    print(f"\n-> {op}")
    return 0


if __name__ == "__main__":
    sys.exit(main())