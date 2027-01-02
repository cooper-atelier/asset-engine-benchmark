# asset-engine-benchmark

A **rebuild-from-source, multi-layer benchmark for local asset libraries** — built for
[asset-engine](https://github.com/cooper-atelier/asset-engine), usable for any engine that can
answer "search this corpus" and "take this asset out with its rights trail".

**No corpus data is committed — with one exception:** `bench/corpus.tsv`, the first 6,000 docs of
MIRACL zh-mini (Apache-2.0, 2.2 MB), the public latency/regression set the CJK test slice runs
against. Everything else is **scripts** — the fetchers (Hugging Face mirror + open museum/archive
APIs), the assemblers (engine-ready tree + database), the metric definitions and harnesses, the
reference baseline, and the recorded scores — rebuilt on demand and verified by sha256.

- 中文说明：[`README.zh-CN.md`](README.zh-CN.md)
- Data licenses & the public/local split: [`DATA_LICENSES.md`](DATA_LICENSES.md)
- Corpus-level documentation (zh): [`docs/`](docs/) — corpus README, v2 design draft, public subset

---

## Why a benchmark, and why this shape

A local asset engine has to be good at **two different jobs**, and most "search benchmarks" only
measure one of them:

1. **Text retrieval** — does the right document come back, ranked, for a Chinese/Japanese/English
   query, and does the engine say something *true* when it returns nothing?
2. **Asset work** — can an agent find *usable material* (image / vector / audio / font / 3D), see it
   (contact sheet), check rights, and take it out with a credits trail — without over-matching or
   silently losing provenance?

So the benchmark has layers, and every layer has a **negative control** (queries that must return
zero rows, assets that must *not* be folded as near-duplicates, licences that must be excluded by
`--publishable`).

| Layer | What it is | Size (rebuilt) | What it measures |
|---|---|---|---|
| **L0** | Synthetic fixture for every `kind`/`subtype` in the engine's format registry + malformed/edge files (truncated, zero-byte, wrong extension, deep paths, hardlink / copy / symlink duplicates) | 105 files, 1.5 MB | extractor coverage, malformed-input safety, sha256/inode/symlink handling (`expectations.json` holds the expected `kind/subtype/dims/duration_ms/expect_error`) |
| **L1** | Text retrieval: 7 datasets (zh/ja/en) with `corpus.tsv` + `queries*.tsv` + graded `qrels`, a deterministic **dev/holdout** split, keyword/BEIR/natural-language query variants, a docid map, and two negative controls | 419 MB | nDCG@10, Recall@10/@100, MRR@10, **zero-row rate**, **zero-row wrong-claim rate** (a 0-row answer that blames the corpus), p50/p95 latency |
| **L2** | Scale/latency: T2Retrieval (118,605 docs / 103.6 M chars) with 18 hot terms and their true hit counts | 265 MB tsv | scan time, DB size, per-term latency; the CJK cliff |
| **L3** | Multimodal asset layer: 627 assets (photo / audio / font / vector / animation / 3D / video) from Met, Cleveland Museum, Wikimedia Commons, COCO, FSD50K, Objaverse, Google Fonts, Openverse + synthetic rights samples; with rights, tags, works, relations, near-duplicate ground truth, hard negatives, 115 slot needs and 16 tasks | 154 MB | slot hit/precision, rights coverage, `--publishable` correctness, checkout + credits, contact sheet, works, facets, orientation filter, kind coverage |
| **L4** | Contract/invariant inputs (reuses the engine's own test suite + L0 fuzz inputs) | — | schema/invariant regressions |

---

## Quickstart

### Requirements

- Python ≥ 3.10 (`pillow` + `numpy` for the L0 fixtures, `pyarrow` for the BEIR parquet → TSV step; `sqlite3` is stdlib)
- `ffmpeg` on PATH (L0 audio/video fixtures)
- an `ae` binary for the engine-side evaluations (`--ae /path/to/asset-engine/.venv/bin/ae`, or `AE_BIN=…`)

### 1 · Build the corpus (network)

```sh
# L1 text datasets (HF mirror; the fetcher bypasses the system proxy and verifies LFS sha256)
python tools/hf_mirror_fetch.py --repo C-MTEB/T2Retrieval \
    --path data/corpus-00000-of-00001-8afe7b7a7eca49e3.parquet --out datasets/cmteb-t2retrieval
python tools/parquet_to_tsv.py            # parquet / BEIR qrels -> corpus/queries/qrels TSV
python tools/build_miracl_mini.py --lang zh --shards-glob '_tmp_miracl_zh/docs-*.jsonl.gz' \
    --out datasets/miracl --distractors 50000 --seed 20261227
python tools/miracl_mini_to_tsv.py
python tools/l1_patch.py --datasets datasets      # query variants, dev/holdout, expect_hit/miss, docid_map, dataset.json

# L0 synthetic fixtures
python tools/make_l0.py --out L0_formats --engine /path/to/asset-engine

# L2 scale profile
python tools/make_l2.py queries
python tools/make_l2.py bench --tier 118605 --queries-limit 6 --ae "$AE_BIN"

# L3 multimodal assets (stages are independent; `assemble` rebuilds metadata from _raw without re-downloading)
python tools/l3_fetch.py met cma commons openverse coco fsd50k objaverse fonts synth_rights derive assemble
python tools/make_slots_l3.py                    # 115 slot needs + auto qrels
```

### 2 · Assemble into an engine

```sh
# L1: eval_ae.py materialises the doc tree itself (53,786 docs ≈ 5 s) and scans it
# L3: one command builds the whole asset DB
python tools/apply_l3.py --db /tmp/ae_l3.db --ae "$AE_BIN"
#   scan -> adopt-manifest (kind/category/rights/tags/title) -> meta era/medium -> works -> relations
```

### 3 · Evaluate

```sh
# L1 retrieval + the two zero-row metrics + latency (writes metrics json and a TREC run)
python tools/eval_ae.py --dataset datasets/miracl-zh-mini \
  --queries datasets/miracl-zh-mini/queries_kw.tsv \
  --qrels   datasets/miracl-zh-mini/qrels_dev.tsv --split dev \
  --miss-file datasets/miracl-zh-mini/expect_miss.tsv \
  --ae "$AE_BIN" --out results/l1/miracl-zh-mini_dev_queries_kw.json

# score a query-model variant on the same qrels (repeatable; note the `=` so argparse keeps it)
python tools/eval_ae.py … --search-arg=--any --search-arg=--expand

# the in-process sibling (same metrics, no ae subprocess; needs an engine
# checkout). --corpus takes a materialized doc tree OR a dataset dir
# (corpus.tsv inside — auto-materialized under --work); the JSON records
# corpus_type + engine_rev/inputs_sha256/generated_at
python tools/run_eval.py --corpus datasets/miracl-zh-mini \
  --queries datasets/miracl-zh-mini/queries_kw.tsv \
  --qrels   datasets/miracl-zh-mini/qrels_dev.tsv \
  --max-queries 30 --miss-file datasets/miracl-zh-mini/expect_miss.tsv \
  --work /tmp/ae_eval --out /tmp/miracl-zh-mini.json

# L3 task/metric level
python tools/eval_tasks.py --db /tmp/ae_l3.db --ae "$AE_BIN" --out results/l3/eval_tasks.json

# the ladder's journal-native metrics: probe (dual coverage / accepted@k /
# none-vs-taken / repeat) + the paired R0-vs-v0 rank win-rate from the
# stored options-space scores. Probe is read-only; paired WRITES recommend
# events — point --db at a COPY. Engine: $AE_ENGINE > ../asset-engine.
# --synthetic-file adds the F2 tuning set under probe.synthetic (reported,
# never gated — the gate is the REAL purposes)
python tools/backtest_recommend.py --db /tmp/ae_rec/db_copy --paired \
  --out results/recommend/backtest.json

# reference baseline (SQLite FTS5 bigram BM25, no engine involved)
python tools/eval_retrieval.py --corpus datasets/beir-scifact/corpus.tsv \
  --queries datasets/beir-scifact/queries.tsv --qrels datasets/beir-scifact/qrels.tsv \
  --db /tmp/scifact.fts.db --run /tmp/scifact.run --out /tmp/scifact.json
```

### 4 · Verify (and repair relocation damage)

```sh
python tools/make_manifest.py --root . --out manifest.json   # sha256 of every file
python tools/verify.py                                       # manifest + L0 parity + L3 license/split + dups
python tools/verify.py --repair                              # after copying the corpus elsewhere
```

`verify.py --repair` exists because **copying a built corpus breaks two fixtures**: an absolute
symlink in L0, and the L3 hardlinks (they come back as independent copies with identical bytes).
The repair rewrites the symlink as relative and re-links the hardlinks from `_raw/_derive_extra.json`.

---

## Scoring an engine (the contract)

Any engine can be scored; the harnesses only assume:

1. **L1** — given `corpus.tsv` (docid/title/text), `queries*.tsv`, `qrels*.tsv`, produce a ranked
   list of docids per query. The harness materialises one `.md` per doc (`# title` + body) and maps
   results back through **all locations of an asset** (sha256 dedupe hides docids behind
   non-primary locations) with `urllib.parse.unquote(basename)`.
2. **L3** — a database with the assets, rights, tags, works and relations that `apply_l3.py`
   produces; `eval_tasks.py` then asks the CLI the same questions an agent would.
3. **Journal** — `backtest_recommend.py` replays the engine's OWN session journal, on the engine's
   single moment rule (`journal_moments`): a session with recommend events yields one moment per
   recommend event (key `rec-<event_id>`, slate = the stored candidate list); an extract-only
   session yields stated purposes (`ext-…`; inherited purposes create no moment); test sessions
   are excluded. The probe reports TWO coverage numbers — `coverage_recall` (a fresh top-cap
   replay, the improvable lower bound the embedder targets) and `coverage_slate` (the assets the
   ladder ACTUALLY rendered — the reranker's historical ceiling). The probe half is read-only; the
   paired half writes recommend events, so it wants a DB copy.

Every result JSON records its provenance so scores stay comparable across **engine updates and
corpus updates**:

```json
{ "engine_rev": "b56ce7f-dirty", "search_args": [], "generated_at": "…",
  "inputs_sha256": {"corpus.tsv": "…", "queries_kw.tsv": "…", "qrels_dev.tsv": "…", "dataset.json": "…"} }
```

`engine_rev` = `--engine-rev` > `$AE_REV` > git HEAD of the `ae` checkout, suffixed `-dirty` when
the working tree has changes (an uncommitted engine must not look like a release).
`eval_tasks.py` records `engine_rev` + `corpus_rev` (sha256 prefix of `L3_media/metadata/assets.jsonl`).

To publish a score: drop the JSON under `results/<layer>/` and add a row to the tables below.
**Tune on `dev` only** (`qids_dev.txt` = `sha1(qid)[:8] % 10 < 3`); report on `holdout`.

---

## Recorded results

### L1 · reference baseline (SQLite FTS5 bigram BM25 — no engine)

| dataset | queries | nDCG@10 | Recall@10 | MRR@10 | latency/query |
|---|---:|---:|---:|---:|---:|
| cmteb-t2retrieval (zh) | 22,812 | 0.6245 | 0.6121 | 0.7791 | 25.9 ms |
| cmteb-duretrieval (zh) | 2,000 | 0.5708 | 0.5830 | 0.7166 | 13.5 ms |
| cmteb-mmarco (zh) | 6,980 | 0.4807 | 0.6067 | 0.4462 | 10.8 ms |
| miracl-zh-mini (zh) | 393 | 0.4069 | 0.6132 | 0.3740 | 3.9 ms |
| miracl-ja-mini (ja) | 860 | 0.5673 | 0.7828 | 0.5427 | 23.8 ms |
| beir-scifact (en) | 300 | 0.6694 | 0.7989 | 0.6352 | 7.8 ms |
| beir-nfcorpus (en) | 323 | 0.3091 | 0.1494 | 0.5140 | 1.9 ms |

### L1 · asset-engine, dev subsets (40/30/40 queries)

| dataset / query file | engine | nDCG@10 | Recall@10 | MRR@10 | zero-row | wrong "corpus lacks" | p95 | strict miss 0-row |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| beir-scifact / `queries_kw` | R22 `b56ce7f` | 0.6988 | 0.7958 | 0.6824 | 7.5% | 7.5% | 0.085 s | — |
| beir-scifact / `queries_kw` | R23 `8e32d68` | 0.6988 | 0.7958 | 0.6824 | 7.5% | **2.5%** | 0.115 s | **20/20** |
| miracl-zh-mini / `queries_kw` | R22 `b56ce7f` | 0.2752 | 0.4861 | 0.2403 | 10.0% | 10.0% | 0.521 s | — |
| miracl-zh-mini / `queries_kw` | R23 `8e32d68` | **0.3936** | **0.5667** | **0.4164** | **3.3%** | **0%** | **0.176 s** | **20/20** |
| beir-nfcorpus / `queries_beir` (long NL) | R22 / R23 `8e32d68` | 0.2110 | 0.1101 | 0.3542 | **45.0%** | 45% → 15% | 0.077 → 0.096 s | 20/20 |

Reading: the R22 rows are the **pre-fix** baseline (engine without the body-bigram index); the R23
rows are the **post-fix** engine, re-run at `8e32d68` — every `results/l1/*.json` now carries
`engine_rev` + `inputs_sha256` + `generated_at`, so each row is attributable to a revision. Chinese
retrieval went from 0.2752 → 0.3936 nDCG@10 and the 0-row wrong-claim ("the corpus lacks this
subject, fetch externally") from 10% → 0%. The nfcorpus long-query 45% zero-row rate is **AND
semantics** — `--any` exists for it, but see "known limits".

### L2 · scale/latency (T2Retrieval, 118,605 docs / 103.6 M chars, `--limit 3`)

| engine | scan | DB | 数学 | 几何 | 椭圆 | 日本 | 经济 | 中国 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| R22 (no body index) | 90.1 s | 648 MB | 4.2 s | 2.2 s | 2.3 s | 12.1 s | 33.9 s | >300 s (timeout) |

The CJK cliff reproduced here; on the v5 engine the same shape runs in 0.2–0.7 s on a 145 M-char
production library (independent cross-check, 2026-12-28).

### L3 · asset layer (R23 `8e32d68`)

| metric | value |
|---|---:|
| assets / rights coverage | 627 / **100%** |
| slots (reviewed) | 115 (20) |
| slot_hit@10 / slot_precision@10 | **0.9913** / **0.6522** |
| slot 0-row rate | 0.0% |
| `--publishable` violations | 0 (16 non-publishable assets excluded) |
| checkout + CREDITS | 3 assets, 7 credit lines (license + sha256) |
| contact sheet | 208 KB |
| works | 3 × 8 parts |
| facets | era 15 · medium 40 · license 22 · tag 40 |
| orient=portrait | 20/20 |
| kinds | photo 537 · audio 30 · font 20 · vector 17 · animation 14 · 3d 8 · video 1 |

`slot_hit` is high because the needs are generated from the same metadata fields (an upper bound for
the metadata→retrieval path); **`slot_precision` 0.65 is the usable signal**.

### L4 · recommend ladder (journal-native — production journal, schema_ver 2)

| metric | value |
|---|---:|
| moments / acceptances | 14 / 110 (the verification session excluded) |
| coverage_recall (top-25, `--expand --any`) | **4.5%** (5/110) |
| coverage_slate | pending resolved recommend moments in the prod journal |
| accepted@k (≥1 taken asset in top-25) | 14.3% (2/14) |
| none-vs-taken (moments recall offered nothing) | 12/14 |
| repeat assets (taken across ≥2 moments) | 11 |
| paired v0 vs R0 (prior-round baseline, comparable moments) | 1W / 1L / 0T — 13/15 absent |

The paired win-rate only means something where recall offered an answer: in 13 of 15 moments a
taken asset never made the 25 candidates — the coverage problem showing through the ladder. This
is the regression baseline for the recall-first re-scope (the embedder), not a ranking verdict.
`results/recommend/backtest.json` (schema_ver 2) carries the per-moment breakdown + provenance;
`results/recommend/README.md` defines every field. The committed baseline (2027-01-01, prod
journal): 14 moments (the verification session excluded), 110 acceptances, coverage 4.5%,
accepted@k 14.3%, none-vs-taken 12 — slate coverage appears once the prod journal holds
recommend events with resolutions.

### L5 · sim→LoRA (the virtual user — v1's training data, ground truth known)

The ladder's v1 rung trains on ~200 resolved moments the journal accrues in 8–10 weeks. The
simulator makes the wait measurable: N **virtual users** with task-side purposes (never
asset-derived — the circularity rule), the engine's **real recall + R0 render** (a recommend
event per user), and a utility model over the slate whose R0-BLIND components (the description's
bge-m3 cosine + a per-(user, asset) latent) give the adapter headroom over imitating R0. Batch
acceptance (NegBin mean 7.4, cap 24), position bonus on early letters, none/skip mechanisms.
Ground truth (the utility ranking + the accepted batch) rides a manifest; the journal rides the
sim db as **synthetic sessions** — never the real gate, the dev/holdout split, or the promotion
count. **Subject-level holdout** (the round-28 fix): the last two of ten subjects are the frozen
eval set — 403 of 2000 moments, ZERO purposes shared with train. The calibration gate: the sim's
stats must line up with the real ones — batched **@ full slate** 7.46 vs real 7.4 (thin slates
truncate the batch — min(want, n) — so the overall 6.5 is an artifact) — *lines up, or fix the
simulator, do NOT train*.

```sh
# prep: a COPY of the engine db (APFS clone is instant)
cp -c $(ENGINE)/data/assets.db /tmp/ae_sim3k/t.db

make sim  SIMDB=/tmp/ae_sim3k/t.db USERS=2000 HOLDOUT=2   # the virtual user (frozen holdout)
make v1   SIMDB=/tmp/ae_sim3k/t.db N=200                  # export → split → train
make curve SIMDB=/tmp/ae_sim3k/t.db NS=20,50,100,200      # the n-sweep (frozen holdout, paired CIs)
make recovery SOURCE=server SIMDB=/tmp/ae_sim3k/t.db      # recovery/calibration
```

The pipeline: `simulate_users.py` → `run_v1.py` (the engine's own export — `--include-synthetic`
+ **`--manifest`**, the holdout moments never enter train/dev — then the kernel's
`finetune_lora.py`, bench copy with the MPS device line: the same-kernel render + letter-softmax
CE the server serves with) → `eval_recovery.py` (recovery: top-1/NDCG@5/pairwise against the
known ground truth; calibration: ECE/Brier against the soft target; the none/skip/abstain AUCs;
**moment-resampled 95% CIs** on every metric; `--eval-holdout`) → `learning_curve.py` (the
**frozen holdout** shared by every point and the R0 arm + the **paired** bootstrap vs R0 per
point + `--accum`). The transfer test — the sim-trained adapter backtested `--paired` on the
REAL moments — is report-only either way ("better on the sim" is never written as "better on the
real"). Boundaries: sim moments never enter the 200-gate, dev/holdout, or promotion;
`--include-synthetic` is the sim's own read of its own journal.

**The round-28 review** (the sim→LoRA critical review; 7.5/10 — engineering 9.0 / method 6.5 /
result credibility 6.0) recomputed the round's own claims and the temporal holdout's "NDCG +15%
— cleared" did not survive: 42/100 holdout purposes verbatim in train (100/100 subjects and
30/30 cells seen — nearest-neighbour interpolation), the PAIRED LoRA−R0 NDCG@5 difference +0.041
with CI [−0.011, +0.094] (P(diff>0) 0.37; none-AUC [0.557, 0.821] the only signal past 0.5;
~335 holdout moments needed for 80% power), sim SNR ≈0.21, desc_cos **dead on 90% of candidates**
(the global top-300 against a lexical slate — 9.7% non-zero), and n=20 trained **2 optimizer
steps** on the reference kernels (~17 min/microbatch — flash-linear-attention's ops import
triton, which has **no macOS wheel**, so the wrapper fell back silently). The three structural
fixes landed: subject holdout, desc_cos over the served slate (155/155 non-zero), and the
training path's knobs (`--accum`, `--max-tokens 4096` — 1.9× cheaper per token).

**The round-27 arms** (the 200-moment sim — superseded by the round-28 review; kept as its
subject, `results/l5/`):

| arm | top-1 recovery | NDCG@5 | pairwise | ECE | none-AUC |
|---|---:|---:|---:|---:|---:|
| R0 (stored, the control arm) | 7.5% | 0.299 | 52.6% | — | — |
| v0 zero-shot (the base model, MLX server) | 8.5% | 0.262 | 51.9% | 0.027 | 0.568 |
| v1 LoRA n=100 (trained on the sim, 2 epochs) | 10.5% | 0.333 | 53.7% | 0.006 | 0.593 |

Holdout slice (moments ≥ 100): R0 9.0/0.271/52.5; v0 8.0/0.274/53.2/0.027/0.515; LoRA 8.0/
0.312/52.9/0.007/0.694. The review's paired recomputation: NDCG@5 +0.041, CI [−0.011, +0.094] —
"cleared" was a point estimate.

**The learning curve, final** (403 frozen holdout moments — subjects 8-9 never trained on;
`results/l5/eval_curve_3k.json`; every CI moment-resampled):

| arm | top-1 recovery | NDCG@5 | pairwise | ECE | none-AUC | skip-AUC |
|---|---:|---:|---:|---:|---:|---:|
| R0 (stored control) | 15.9% [12.4, 19.4] | 0.417 [0.382, 0.452] | 54.3% [52.9, 56.0] | (0.119 rank-norm) | — | — |
| v0 zero-shot | 9.9% [7.2, 12.9] | 0.342 [0.314, 0.371] | 51.4% [49.9, 53.4] | 0.031 | 0.616 | 0.654 |
| v1 LoRA n=20 | 14.6% [11.2, 18.1] | 0.389 [0.355, 0.423] | 50.2% [48.4, 51.8] | 0.005 | 0.622 | 0.476 |
| v1 LoRA n=50 | 11.4% [8.4, 14.6] | 0.388 [0.354, 0.421] | 49.9% [47.5, 50.9] | 0.006 | 0.629 | 0.531 |
| v1 LoRA n=100 | 13.4% [10.2, 16.9] | 0.393 [0.360, 0.428] | 50.5% [48.7, 51.9] | 0.006 | 0.605 | 0.544 |
| v1 LoRA n=200 | 14.4% [10.9, 17.9] | **0.407** [0.374, 0.440] | 51.2% [49.2, 52.8] | 0.006 | **0.659** | 0.567 |

**Paired (LoRA − R0) NDCG@5** (moment-paired bootstrap): n=20 [−0.051, −0.006] → n=50 [−0.053,
−0.006] → n=100 [−0.048, +0.001] → **n=200 [−0.032, +0.012]** — the gap closes monotonically and
n=200 is the first point whose CI contains zero: the crossover sits just past 200 moments, or the
asymptote is at/below R0. The abstain gate is the cleanest rising signal (skip-AUC 0.476 → 0.567,
abstain 0.578 → 0.636 with n; none and skip reported separately — the real journal has no abstain
records, the none rate is a design value). Calibration is learned by n=20 (ECE 0.031 → 0.005, 6×)
and flat after.

**The honest answer to "did the SLM help?"** — vs the zero-shot readout: yes (NDCG +0.065, top-1
+4.5 pp, ECE 5×, all abstain AUCs up). Vs the R0 control: **not yet at n=200** — R0's lexical
ranking keeps its edge (the slate is R0's own candidates; the utility is built from R0-visible
features) and the adapter converges toward it without crossing inside the measured range. The
crossover is just past the curve's resolution (SNR 0.2, 403 moments) — the follow-ups are triton
speed (more n), a v2 candidate set, or SNR tuning, not "train a bit more."

**The transfer test (P4, ran):** the adapter serves on its own port, the REAL 14 moments backtest
paired against it — **1W / 1L / 0T** (`results/recommend/transfer_v1_sim_n100.json`). Report-only
by design AND near-uninformative: 13 of the 14 real moments offer no taken asset in the top-25
(`slate_moments: 0` — the coverage problem showing through), and the transfer db was copied
pre-round-27 (`engine_rev: e0d59c1-dirty`) — the paired test is a coin flip, and "no catastrophic
sim→real ranking regression" is a reading, not a conclusion. Promotion needs the real journal's
own paired A/B.

**Reproducing the transfer test:**

```sh
cp -c $(ENGINE)/data/assets.db /tmp/ae_p4/t.db        # paired WRITES — a copy
<venv>/bin/python -m startlux_decision.server \
    --model <runs>/v1_n100/adapter/merged --port 8092
AE_REC_SERVER=http://localhost:8092 python tools/backtest_recommend.py \
    --db /tmp/ae_p4/t.db --paired --out results/recommend/transfer_v1_sim.json
```

---

> **CI**: `docs/github-actions-ci.yml` is a ready GitHub Actions workflow (compile every tool +
> offline smoke tests). It lives outside `.github/workflows/` because the token that created this
> repo had no `workflow` scope; move it into `.github/workflows/ci.yml` (or run `gh auth refresh -s workflow`
> and re-add it) to enable it.

## Repository layout

```
tools/                      build · assemble · evaluate · verify (flat, so the scripts' ROOT assumptions hold)
  hf_mirror_fetch.py        HF mirror download (proxy bypass, LFS sha256, resume)
  parquet_to_tsv.py         parquet / BEIR qrels -> corpus/queries/qrels TSV
  build_miracl_mini.py      MIRACL mini corpus (judged docs + 50k sampled distractors, seeded)
  miracl_mini_to_tsv.py     mini jsonl -> TSV
  l1_patch.py               query variants, dev/holdout, expect_hit, expect_miss(+_nl), docid_map, dataset.json
  make_l0.py                L0 synthetic fixtures + expectations.json
  make_l2.py                L2 query table / tiered latency bench
  l3_fetch.py               L3 fetch + derive + assemble (met|cma|commons|openverse|coco|fsd50k|objaverse|fonts|synth_rights|derive|assemble)
  make_slots_l3.py          L3 slot needs + auto qrels
  materialize_docs.py       TSV -> one .md per doc
  apply_l3.py               L3 -> asset-engine DB (scan + adopt-manifest + era/medium + works + relations)
  eval_retrieval.py         reference baseline (SQLite FTS5 bigram BM25) + nDCG/Recall/MRR
  eval_ae.py                L1 harness for asset-engine (+ zero-row metrics, provenance, --search-arg)
  run_eval.py               L1 harness, in-process against an asset-engine checkout ($AE_ENGINE > ../asset-engine)
  backtest_recommend.py     ladder journal metrics: probe (read-only) + paired R0-vs-v0 ($AE_ENGINE > ../asset-engine)
  gen_corpus.py             deterministic synthetic corpus (smoke/dev, seeded)
  eval_tasks.py             L3 task/metric harness (--l3-dir when run from this repo)
  make_manifest.py          manifest.json (sha256 of every file)
  verify.py                 self-check (+ --repair for relocation damage)
bench/                      the five-mode CJK latency benchmark + the committed 6k public corpus + 20 terms
results/                    recorded metrics (baseline, l1, l2, l3, recommend) — no corpus data
docs/                       corpus README, v2 design draft, public-subset table (zh)
tests/                      offline smoke tests (no network, no engine required —
                            the two engine-touching modules skip without a checkout)
```

---

## Updating the corpus (and keeping scores comparable)

1. re-run the fetch/derive stages you need (`l3_fetch.py <stage>`, `hf_mirror_fetch.py`, …);
2. `python tools/l1_patch.py --datasets datasets` (or `--only-expect-miss` for the negative controls);
3. `python tools/make_slots_l3.py` if L3 metadata changed;
4. `python tools/make_manifest.py --root . --out manifest.json` then `python tools/verify.py`;
5. re-run the harnesses — every result JSON carries `inputs_sha256` / `corpus_rev`, so a score is
   always attributable to an exact corpus state.

---

## Known limits

- **No AIC** (`api.artic.edu` TLS fails direct and via proxy, 2026-12-28) — L3 uses Met + CMA + Commons instead.
- **Audio/video variety is thin**: 30 FSD50K wavs + 1 webm; Commons ogg/flac/midi/mp4 could not be
  fetched (`cirrussearch-too-busy-error`). Duration coverage for those containers needs extra fetching.
- **Commons search throttles** intermittently; **HF mirror 429s** on bursts (the fetcher retries).
- **COCO images are not licence-verified per image** (Flickr CC-BY mix) — treat as attribution-class
  and re-check before redistribution.
- **MIRACL mini distractors are randomly sampled**, so absolute scores are inflated; use it for
  relative comparisons only.
- **C-MTEB datasets have no licence on HF** → local only.
- **`expect_miss.tsv` is model-independent by construction** (scripts/bigrams absent from the
  corpora). `expect_miss_nl.tsv` is calibrated for AND/whole-term models only: under a CJK
  bigram-OR model those queries legitimately return rows (measured 20/20 on the v5 engine) — that is
  a *model* signal, not a corpus defect.
- **L3 `category` vocabulary is the corpus's own** (`photos`/`audio`/`fonts`/`vector`/`animation`/`3d`/`video`),
  not the engine's native `svg`/`images`/`animations`/`videos` — `--category svg` errors out.
- **L3 refs are sha256 or path**, not the metadata `asset` names.
- **`.aeignore` must stay in `L3_media/`** or metadata/annotations get scanned as assets.

## License

- **Scripts in this repository**: to be decided by the maintainer (MIT suggested) — see `LICENSE` if present.
- **Corpus data**: per source, see [`DATA_LICENSES.md`](DATA_LICENSES.md). qrels / slots / tasks are
  for **evaluation only** — never train on them; report final numbers on `holdout`.
