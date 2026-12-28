# bench/ — the CJK retrieval latency benchmark

`run_bench.py` times the same corpus + term list through five modes:

| mode | what it measures |
|---|---|
| `engine` | the asset-engine search path (v5 bigram body index) |
| `like` | the same db with both bigram indexes dropped — the LIKE tier only (the pre-v5 shape) |
| `fts61` | raw fts5/unicode61 over title+text — the whole-run tokenizer |
| `trigram` | raw fts5/trigram — the alternative CJK fix |
| `grep` | `grep -rlF` per term — the shell baseline |

The engine/like modes import asset_engine in-process; the checkout
resolves as `--engine` > `$AE_ENGINE` > the sibling `../asset-engine`.
The raw modes build their own sqlite and need no engine.

```sh
# the committed public set (6k docs, 20 terms)
python bench/run_bench.py --mode all --work /tmp/ae_bench6k --rebuild

# the latency profile (T2Retrieval, 118,605 docs / 103.6M chars — local)
python bench/run_bench.py --corpus datasets/cmteb-t2retrieval/corpus.tsv \
    --work /tmp/ae_bench_t2 --mode all --rebuild

# with the L2 ground truth (per-term full-set hit counts). With no
# --terms, the terms ARE the truth table's query column — the default
# terms.txt overlaps it at only 2 of 18 (bench/terms_l2.txt is that
# 18-term set, committed for explicit use)
python bench/run_bench.py --corpus datasets/cmteb-t2retrieval/corpus.tsv \
    --ground-truth L2_scale/queries_hot.tsv --mode engine --rebuild
```

`tests/test_bench_cjk.py` is the slice that runs wherever an engine
checkout resolves: the committed corpus, the 20 committed terms,
engine mode — `like_scan == 0` is the regression catcher (a query path
that slid back to corpus-scale LIKE scans reports it per term),
p95 < 600 ms the budget (the same commit measured 481 and 562 ms on
two M4 Pros; result JSONs record `machine` + `engine_rev` so a number
is only comparable against its own labels). Without
`../asset-engine` (or `$AE_ENGINE`) the module skips — the upstream CI
runs engine-free by design.

## Corpus

`terms_l2.txt` — the 18 query terms of the L2 latency truth table
(`results/l2/queries_hot.tsv`), for explicit `--terms` use with
`--ground-truth`; the default `terms.txt` overlaps that table at only
2 of 18, so `--ground-truth` without `--terms` reads the truth table's
own query column instead.

`corpus.tsv` — the first 6,000 docs of **MIRACL zh-mini**
(docid / title / text). MIRACL is Apache-2.0; the mini subset is built
from it with random (not BM25-hard-negative) distractors, so absolute
scores run high — fine for regression comparisons, not for leaderboard
claims (see `DATA_LICENSES.md`). `terms.txt` — the 20
highest-document-frequency CJK terms (2–3 chars, function-char
filtered, containment-deduped) of those 6,000 docs.

The 6k set is the reproducibility layer; at 6.7M chars (the full
zh-mini) it does not reproduce the latency cliff — the T2Retrieval
profile below does (103.6M chars, average 874 chars/doc). T2Retrieval's
license is unlabeled upstream → local-only, never committed.

## Corpus v2 layer map

The benchmark corpus (v2 layout, built by `tools/` per the README)
plugs in at four points:

| layer | what it is | where it lives now |
|---|---|---|
| **L0** | 105 synthetic format fixtures + `expectations.json` | `tools/make_l0.py` here; the extract/format contract's engine-side half is the engine repo's `tests/test_fuzz_formats.py` |
| **L1** | 7 text datasets + qrels (dev/holdout split) + `expect_miss` negative controls | `tools/eval_ae.py` (CLI-driven, any engine) and `tools/run_eval.py --miss-file` (in-process, asset-engine) — retrieval metrics + zero-row + miss rate |
| **L2** | T2Retrieval 118,605 docs + `queries_hot.tsv` (18 terms with full-corpus hit-count truth) | `tools/make_l2.py` + the latency profile above; `--ground-truth` checks the engine's hit counts against the truth |
| **L3** | 627 media assets (photo/vector/audio/font/3d + rights/tags/works/relations) + 115 slot needs + near-dup GT | `tools/apply_l3.py` builds a db, `tools/eval_tasks.py` scores slot hit / sheet / checkout / rights |

`queries_hot.tsv` stays corpus-side (its counts derive from the
local-only T2 corpus); the committed 6k subset + 20 terms are the
public reproducibility layer. The engine repo keeps only the golden
ranking set (`eval/golden.py` in the engine) and its fixture suite —
L4 reuses those.

## Numbers (2026-12-28, M4 Pro, 33k-asset production db for context)

6k public set (p50 / p95 ms, zero-row count, LIKE-tier terms):

| mode | p50 | p95 | zero | like-scan |
|---|---|---|---|---|
| engine | 7.2 | 8.0 | 0/20 | 0 |
| like | 11.1 | 11.5 | 0/20 | 20 |
| fts61 | 0.1 | 0.1 | 0/20 | – |
| trigram | 0.0 | 0.0 | **20/20** | – |
| grep | 196.7 | 201.3 | 0/20 | – |

T2Retrieval 118,605 docs / 103.6M chars:

| mode | p50 | p95 | max | zero | like-scan |
|---|---|---|---|---|---|
| engine | 432 | **481** | 924 | 0/20 | 0 |
| like | 811 | 863 | 881 | 0/20 | 20 |
| fts61 | 2.2 | 8.2 | 21 | 1/20 | – |
| trigram | 0.0 | 0.0 | 0.1 | **20/20** | – |
| grep | 5,868 | 11,736 | 20,408 | 0/20 | – |

(The result JSON records `machine` + `engine_rev` — the review machine
measured p50 535 / p95 562 / max 562 on the same commit and corpus, so
machine spread is real and a number is only comparable against its own
labels; hence the 600 ms test budget.)

Reading:

- **engine p95 481 ms < 500 ms budget** at 103.6M chars, with every
  term on the bigram path (like-scan 0). The pre-v5 shape (like mode)
  is 811–863 ms and the review-era numbers on the production db were
  数学 21.2 s / 几何 15.1 s before both fixes (batched bm25 + the body
  index); grep is 12–24× slower than the engine.
- **`--ground-truth`** (L2's `queries_hot.tsv`) compares the engine's
  full-set hit counts against the corpus-side truth per term — a
  membership regression shows up as a count mismatch before it shows
  up as a latency change.
- **trigram scores 20/20 zero rows** — every committed term is 2 chars
  and trigram cannot match under 3. That is the alternative fix's
  weakness, measured (engine repo: `docs/decisions/0003-cjk-retrieval.md`).
- **fts61 is fast and low-recall** — whole-run tokens match only
  sentence-initial/title positions; the zero-row and recall columns are
  where it loses, not the milliseconds.

## The diff

`run_bench.py --json` prints the full per-term arrays; save one run and
`--baseline`-diff future runs by hand, or let `tests/test_bench_cjk.py`
carry the slice. The v5 round's before/after (production db, the
review's six queries): 玫瑰窗 0.70→0.38 s, 笔记 0.55→0.31, 大学
0.75→0.33, 椭圆 4.76→0.31, 几何 15.1→0.30, 数学 21.2→0.28.