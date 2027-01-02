"""tools/run_v1.py — the sim→LoRA pipeline (review §3.6 P2).

export (the engine, --include-synthetic) → temporal train/dev split →
the kernel's own trainer (the bench copy with the MPS device line) →
a merged model directory ready to serve. One command, no hand-edited
jsonl between the steps.

R28: `--manifest` excludes the sim's frozen holdout moments (the
--holdout-subjects' event_ids) from train/dev — the holdout set is
the eval set, never training data; `--accum` makes the optimizer step
count a knob (the default 4 left n=20 with 2 steps — the review's
"the curve point never trained").

    python tools/run_v1.py --db /tmp/ae_sim/t.db --runs /tmp/ae_sim/runs/v1_n100 --n 100

The trainer renders every question exactly as the SERVER renders it
(same kernel, same jevfmt) and the loss is the CE between the target
and the softmax over the option letters — the readout the model is
served with — so train/serve identity holds by construction (and the
event manifest's kernel_ver/prompt_template_hash pin it at the record
level). Serve + evaluate:

    <startlux-venv>/bin/python -m startlux_decision.server \
        --model <runs>/merged --port 8090
    AE_REC_SERVER=http://localhost:8090 ae recommend ... 
    python tools/backtest_recommend.py --db <sim db> --include-synthetic --paired
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

DEFAULT_MODEL_DIR = os.path.expanduser(
    "~/Documents/LLMs/StartLux-Decision-v1-4B")
DEFAULT_VENV = os.path.expanduser(
    "~/Documents/LLMs/StartLux-Decision-v1-venv/bin/python")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--engine",
                    default=os.path.dirname(os.path.dirname(
                        os.path.abspath(__file__))) + "/../asset-engine")
    ap.add_argument("--db", required=True, help="the SIM db")
    ap.add_argument("--runs", required=True, help="output run directory")
    ap.add_argument("--n", type=int, default=0,
                    help="temporal prefix of the pool (0 = all)")
    ap.add_argument("--dev-frac", type=float, default=0.15)
    ap.add_argument("--manifest", default=None,
                    help="the sim manifest — its holdout moments' "
                         "event_ids are excluded from train/dev (R28's "
                         "frozen eval set)")
    ap.add_argument("--accum", type=int, default=1,
                    help="micro-batches per optimizer step (R28: the "
                         "step count is a knob, not an accident)")
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--alpha", type=int, default=32)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-tokens", type=int, default=8192,
                    help="padded tokens per micro-batch (the MPS "
                    "reference kernels prefer fewer, bigger batches)")
    ap.add_argument("--model-dir", default=DEFAULT_MODEL_DIR)
    ap.add_argument("--venv", default=DEFAULT_VENV,
                    help="the python carrying torch+peft (the model venv)")
    ap.add_argument("--kernel",
                    default=os.path.expanduser("~/Documents/LLMs/"
                                               "StartLux-Decision-v1"),
                    help="the kernel source tree (PYTHONPATH for the "
                         "trainer — the bench copy lives outside it)")
    a = ap.parse_args(argv)
    engine = os.path.abspath(os.path.expanduser(a.engine))
    ae = os.path.join(engine, ".venv/bin/ae")
    runs = os.path.abspath(os.path.expanduser(a.runs))
    os.makedirs(runs, exist_ok=True)

    # 1. export — the engine's own builder, the sim's own flag
    pool = os.path.join(runs, "pool.jsonl")
    t0 = time.monotonic()
    rc = subprocess.run(
        [ae, "session", "export", "--for-train", "--include-synthetic",
         "--format", "startlux", "--db", a.db, "--out", pool, "--json"],
        capture_output=True, text=True)
    if rc.returncode != 0:
        print(rc.stderr or rc.stdout, file=sys.stderr)
        return rc.returncode
    rep = json.loads(rc.stdout)
    lines = [json.loads(l) for l in open(pool, encoding="utf-8")
             if l.strip()]
    print(f"export   {rep['events']} events "
          f"({rep['accepted']} accepted)  {time.monotonic() - t0:.1f}s")

    # R28: the frozen holdout set never enters train/dev — the manifest
    # marks which moments are the eval set (subject-held-out subjects)
    if a.manifest:
        man = json.load(open(a.manifest, encoding="utf-8"))
        ho = {m["event_id"] for m in man["moments"] if m.get("holdout")}
        n0 = len(lines)
        lines = [r for r in lines
                 if (r.get("meta") or {}).get("event_id") not in ho]
        print(f"holdout  {n0 - len(lines)} holdout moments excluded "
              f"(train pool {len(lines)})")

    # 2. temporal split — dev is the RECENT tail (the promotion rule:
    # a temporal holdout, never a random slice)
    lines.sort(key=lambda r: r["meta"]["created_at"])
    if a.n and a.n < len(lines):
        lines = lines[:a.n]
    n_dev = max(1, round(len(lines) * a.dev_frac)) if len(lines) > 2 \
        else 0
    train, dev = lines[:len(lines) - n_dev], lines[len(lines) - n_dev:]
    tp = os.path.join(runs, "train.jsonl")
    dp = os.path.join(runs, "dev.jsonl")
    for path, part in ((tp, train), (dp, dev)):
        with open(path, "w", encoding="utf-8") as f:
            for r in part:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"split    train {len(train)}  dev {len(dev)}  "
          f"(temporal, dev = the recent tail)")

    # 3. train — the kernel's trainer, MPS device, PYTHONPATH at the
    # kernel tree (the bench copy lives outside it)
    out = os.path.join(runs, "adapter")
    # --dev always (an empty dev file evaluates to None — the trainer
    # handles it)
    cmd = [a.venv, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "finetune_lora.py"),
           "--model", a.model_dir, "--train", tp, "--dev", dp,
           "--out", out, "--epochs", str(a.epochs), "--rank", str(a.rank),
           "--alpha", str(a.alpha), "--lr", str(a.lr), "--seed",
           str(a.seed), "--max-tokens", str(a.max_tokens),
           "--accum", str(a.accum)]
    print(f"train    {a.venv} -> {out}  (epochs {a.epochs}, rank "
          f"{a.rank})", flush=True)
    t1 = time.monotonic()
    # The MPS bring-up is flaky on this machine (the hybrid model's
    # conv1d/gated-delta reference kernels + bf16 autocast + gradient
    # checkpointing segfault nondeterministically — sometimes at the
    # shard load, sometimes at the first forward). A retry survives;
    # faulthandler leaves the stack when one doesn't.
    env = {**os.environ,
           "PYTHONPATH": os.path.abspath(a.kernel),
           "PYTORCH_ENABLE_MPS_FALLBACK": "1",
           "PYTHONFAULTHANDLER": "1"}
    rc = None
    for attempt in range(3):
        rc = subprocess.run(cmd, env=env)
        if rc.returncode == 0:
            break
        print(f"train    attempt {attempt + 1} died (rc "
              f"{rc.returncode}) — retrying", flush=True)
        time.sleep(5)
    if rc.returncode != 0:
        return rc.returncode
    print(f"train    done in {time.monotonic() - t1:.0f}s")

    # 4. the serve + evaluate recipe (printed — the server is a process)
    merged = os.path.join(out, "merged")
    print(f"""
serve + evaluate:
  {a.venv} -m startlux_decision.server --model {merged} --port 8090
  AE_REC_SERVER=http://localhost:8090  (the engine's model_score server path)
  python tools/backtest_recommend.py --db {a.db} --include-synthetic --paired
""")
    return 0


if __name__ == "__main__":
    sys.exit(main())