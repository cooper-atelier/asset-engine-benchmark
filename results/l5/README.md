# results/l5 — the sim→LoRA arms (ground truth known)

The ladder's v1 rung trains on moments the journal accrues in 8-10 weeks.
The simulator (`tools/simulate_users.py`) makes the wait measurable: virtual
users with task-side purposes, the engine's real recall + R0 render, and a
utility model whose R0-blind components (desc bge-m3 cosine **over the served
slate** + a per-(subject, asset) latent) are the headroom the adapter has to
learn. The sim's ground truth is KNOWN — so recovery/calibration here are
unit tests of the readout, not estimates.

**The round-28 review** (the sim→LoRA critical review, 7.5/10) recomputed
the round's own claims: the temporal holdout's "NDCG +15% — cleared" did not
survive (42/100 holdout purposes verbatim in train; the PAIRED LoRA−R0
NDCG@5 difference +0.041, CI [−0.011, +0.094]; sim SNR ≈0.21; desc_cos dead
on 90% of candidates). The sim regenerated with the **subject-level holdout**
(`--holdout-subjects 2` — the last two of ten subjects are the frozen eval
set: 403 of 2000 moments, ZERO purposes shared with train), desc_cos moved
onto the served slate (9.7% → 155/155 non-zero), and every eval JSON now
ships **moment-resampled 95% CIs** + per_moment + the none/skip/abstain AUCs
separately.

## The files

| file | what |
|---|---|
| `eval_r0.json` | the R0 control arm — the stored R0 vector, rank-normalised (no model call; the headroom floor) — the round-27 200-moment sim |
| `eval_v0_zeroshot.json` | the base model, zero-shot (MLX server) — the round-27 200-moment sim |
| `eval_lora_n*.json` | the LoRA arm per training size — the round-27 200-moment sim |
| `eval_*_holdout.json` | **the round-28 sim** (2000 moments, subject holdout): the arms on the FROZEN holdout (403 moments — subjects 8-9 never trained on) |
| the curve | `/tmp/ae_sim3k/curve/` — the n=20/50/100/200 points (frozen holdout, paired CIs vs R0); `results.json` + per-point `eval.json` |

Every file: `tools/eval_recovery.py --source {stored,server,one-shot}` over
the sim — `--eval-holdout` (round-28) or `--eval-from` (round-27) — with
per_moment breakdowns.

## Field semantics

- `top1_recovery` — the model's argmax letter's asset == argmax U's asset,
  per moment (%). Chance ≈ 4% (1/25). The ceiling is well below 100%:
  argmax U includes the latent + noise draws (the review reconstructed the
  E[U] ranking's top-1 at ≈14%).
- `ndcg5` — **binary** NDCG@5: the relevance is the ACCEPTED INDICATOR (not
  the utility rank — the round-28 doc fix), the model's ranking vs the ideal.
- `pairwise_accuracy` — over all (accepted, shown-not-taken) pairs:
  p(accepted) > p(not-taken) (%). Chance 50%. Clustered by moment — the CI
  resamples moments, not pairs (the review: 9162 pairs from 100 clusters is
  a design effect, not a sample size).
- `ece` / `brier` — calibration against the SOFT target's own semantics
  (1/|accepted| over accepted letters — the training target; NOT decision
  calibration).
- `none_auc` / `skip_auc` / `abstain_auc` — the abstain gate's rank-AUC vs
  the sim's none draw / skip draw / pooled. The round-28 split: the pooled
  AUC mixed "looked, didn't take" with "didn't look" (7 of 19 old positives
  were skips); the real journal has NO abstain records (all 14 real moments
  are extract-derived) — the none rate is a DESIGN value, not calibrated.
  (The stored arm has no none probability — `null`.)
- `none_pos` / `skip_pos` — the positive counts (the AUCs' denominators).
- `ci95` — the moment-resampled 95% CIs (`top1_pp` / `ndcg5` / `pairwise_pp`
  / `none_auc`; 4000 resamples, seed 42 — the AUC CI runs 2000). The moment
  is the unit; slates and letters inside a moment are not independent.
- `per_moment[]` — `{i, uid, n_accepted, top1, ndcg5, pair_ok, pair_all,
  none_p, none_label, skip_label}` — ALWAYS shipped (the round-27 holdout
  arms shipped null — nothing could pair them).
- curve points add `paired_vs_r0` — per metric `{ci95, p_diff_gt0}` (the
  moment-PAIRED bootstrap vs the R0 arm, 4000 resamples — the review's test:
  a point estimate without it is not an effect).

## The reading (2027-01-02)

**The round-28 frozen holdout** (403 moments, subjects 8-9; v0 done, the
curve in flight):

| arm | top-1 | NDCG@5 | pairwise | ECE | none-AUC | skip-AUC |
|---|---:|---:|---:|---:|---:|---:|
| v0 zero-shot | 9.9% [7.2, 12.9] | 0.342 [0.314, 0.371] | 51.4% [49.9, 53.4] | 0.031 | 0.616 | 0.654 |
| R0 (the curve's arm) | in flight | in flight | in flight | — | — | — |
| v1 LoRA n=20…200 | in flight (paired CIs per point) | | | | | |

Abstain-AUC 0.637 (none+skip pooled; 50 positives of 403). The curve's
paired CIs vs R0 are the new claims, whatever they say.

**The round-27 numbers** (the 200-moment sim, temporal holdout — superseded;
kept as the review's subject). The review's paired recomputation of the
holdout slice: LoRA−R0 NDCG@5 **+0.041, CI [−0.011, +0.094]**, P(diff>0)
0.37 — a point estimate, not an effect; none-AUC [0.557, 0.821] the only
signal past 0.5:

| arm | top-1 | NDCG@5 | pairwise | ECE | none-AUC |
|---|---:|---:|---:|---:|---:|
| R0 | 9.0% | 0.271 | 52.5% | — | — |
| v0 zero-shot | 8.0% | 0.274 | 53.2% | 0.027 | 0.515 |
| v1 LoRA n=100 | 8.0% | 0.312 | 52.9% | 0.007 | 0.694 |

**Calibration** — batched **@ FULL slate**: 7.46 vs real 7.4. The 3k sim's
overall batched mean is 6.5 — thin slates (20% of moments recall < 24; the
wider template pool thins recall) truncate the batch, min(want, n); the
full-slate subset is the honest comparison (the real 7.4 was measured on
full slates).

**Power** — at the review's observed paired difference (+0.041, paired sd
0.268), n=100 gives ~35% power; 80% needs **~335 holdout moments**. The 3k
sim's 403 is the first set with the power for that effect size.

**The transfer test** (`results/recommend/transfer_v1_sim_n100.json`): the
adapter served on its own port, the REAL 14 moments backtested paired against
it — **1W / 1L / 0T**. Report-only AND near-uninformative: 13/14 real moments
offer no taken asset in the top-25 (`slate_moments: 0`), and the transfer db
was copied pre-round-27 (`engine_rev: e0d59c1-dirty`). "No catastrophic
sim→real regression" — coin-flip level, not a conclusion.

## Regenerating

```sh
cp -c <engine>/data/assets.db /tmp/ae_sim3k/t.db
python tools/simulate_users.py --db /tmp/ae_sim3k/t.db --users 2000 \
    --holdout-subjects 2 --wipe-journal --out /tmp/ae_sim3k/manifest.json
python tools/eval_recovery.py --db /tmp/ae_sim3k/t.db \
    --manifest /tmp/ae_sim3k/manifest.json --source stored \
    --eval-holdout --out results/l5/eval_r0_holdout.json
AE_REC_SERVER=http://localhost:8091 python tools/eval_recovery.py ... \
    --source server --eval-holdout --out results/l5/eval_v0_holdout.json
python tools/learning_curve.py --db /tmp/ae_sim3k/t.db \
    --manifest /tmp/ae_sim3k/manifest.json --ns 20,50,100,200 \
    --runs /tmp/ae_sim3k/curve --max-tokens 4096
```

The sim db's journal is wiped by the generator (the copy's journal is not the
sim's); the manifest IS the ground truth — regenerate both together, never
one. The calibration gate (batched @ full slate vs real 7.4) must pass before
any of these numbers mean anything.