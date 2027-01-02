# results/l5 — the sim→LoRA arms (ground truth known)

The ladder's v1 rung trains on moments the journal accrues in 8-10 weeks.
The simulator (`tools/simulate_users.py`) makes the wait measurable: virtual
users with task-side purposes, the engine's real recall + R0 render, and a
utility model whose R0-blind components (desc bge-m3 cosine + a per-(user,
asset) latent) are the headroom the adapter has to learn. The sim's ground
truth is KNOWN — so recovery/calibration here are unit tests of the readout,
not estimates.

## The files

| file | what |
|---|---|
| `eval_r0.json` | the R0 control arm — the stored R0 vector, rank-normalised (no model call; the headroom floor) |
| `eval_v0_zeroshot.json` | the base model, zero-shot (MLX server; the readout's pre-training check) |
| `eval_*_holdout.json` | the same arms on the holdout slice (moments ≥ 100 — never in the n=100 run's train/dev) |
| `eval_lora_n*.json` | the LoRA arm per training size (the learning curve's points) |

Every file: `tools/eval_recovery.py --source {stored,server,one-shot}` over
the 200-moment sim (1199 acceptances), with `--per-moment` breakdowns.

## Field semantics

- `top1_recovery` — the model's argmax letter's asset == argmax U's asset,
  per moment (%). Chance ≈ 4% (1/25).
- `ndcg5` — binary NDCG@5 (accepted = 1) of the model's ranking against the
  true utility ranking.
- `pairwise_accuracy` — over all (accepted, shown-not-taken) pairs:
  p(accepted) > p(not-taken) (%). Chance 50%.
- `ece` / `brier` — calibration against the SOFT target's own semantics
  (1/|accepted| over accepted letters — the training target).
- `none_auc` — the none gate's rank-AUC: p_none vs the simulator's none/skip
  draws. (The stored arm has no none probability — `null`.)
- `top1_ci95` — the moment-bootstrap 95% CI (moments are the unit; slates
  and letters inside a moment are not independent) — learning-curve points.
- `per_moment[]` — `{i, uid, n_accepted, top1, ndcg5, none_p}` per moment.

## The reading (2027-01-02)

All 200 moments:

| arm | top-1 | NDCG@5 | pairwise | ECE | none-AUC |
|---|---:|---:|---:|---:|---:|
| R0 (stored) | 7.5% | 0.299 | 52.6% | — | — |
| v0 zero-shot | 8.5% | 0.262 | 51.9% | 0.027 | 0.568 |
| v1 LoRA n=100 | 10.5% | 0.333 | 53.7% | 0.006 | 0.593 |

Holdout slice (moments ≥ 100, never trained on):

| arm | top-1 | NDCG@5 | pairwise | ECE | none-AUC |
|---|---:|---:|---:|---:|---:|
| R0 | 9.0% | 0.271 | 52.5% | — | — |
| v0 zero-shot | 8.0% | 0.274 | 53.2% | 0.027 | 0.515 |
| v1 LoRA n=100 | 8.0% | 0.312 | 52.9% | 0.007 | 0.694 |

The base model reads ≈ R0 on the sim's utility — expected: the utility is
built from features R0 reads directly. The v0 column is the stop condition's
pre-training check: the readout works (honest probabilities), so a LoRA column
that fails to beat these numbers is a PIPELINE bug, not a model limit.

The LoRA column clears it: on the honest holdout, NDCG@5 +15% over R0/v0,
calibration 4× better, none-gate +0.18 AUC — the adapter learned the sim's
utility structure including the R0-blind components; top-1/pairwise sit inside
R0's noise band. The all-200 view's bigger top-1 win is inflated by the 100
seen moments.

**The transfer test** (`results/recommend/transfer_v1_sim_n100.json`): the
adapter served on its own port, the REAL 14 moments backtested paired against
it — **1W / 1L / 0T**. Report-only by design (13/14 real moments offer no
taken asset in the top-25 — the coverage problem showing through); the reading
is "no catastrophic sim→real ranking regression," not "no gain."

## Regenerating

```sh
cp -c <engine>/data/assets.db /tmp/ae_sim/t.db
python tools/simulate_users.py --db /tmp/ae_sim/t.db --users 200 \
    --wipe-journal --out /tmp/ae_sim/manifest.json      # the calibration gate
python tools/eval_recovery.py --db /tmp/ae_sim/t.db \
    --manifest /tmp/ae_sim/manifest.json --source stored --per-moment \
    --out results/l5/eval_r0.json
AE_REC_SERVER=http://localhost:8091 python tools/eval_recovery.py ... --source server
```

The sim db's journal is wiped by the generator (the copy's journal is not the
sim's); the manifest IS the ground truth — regenerate both together, never
one. The calibration gate (batch mean 7.2 vs real 7.4, none 11.5%, max 20)
must pass before any of these numbers mean anything.