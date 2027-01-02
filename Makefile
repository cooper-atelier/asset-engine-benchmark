# asset-engine-benchmark — build · assemble · evaluate · verify
PY ?= python3
AE ?= ae
ENGINE ?= /tmp/asset-engine
DS ?= datasets/miracl-zh-mini
QF ?= queries_kw
BTDB ?= $(ENGINE)/data/assets.db
SIMDB ?= /tmp/ae_sim/t.db
USERS ?= 200
HOLDOUT ?= 2            # the last N subjects are the frozen eval set (R28)
MAXTOK ?= 4096          # padded tokens per micro-batch (1.9x cheaper per token than 16384)
ACCUM ?= 1              # micro-batches per optimizer step (the step count is a knob)
V1RUNS ?= /tmp/ae_sim/runs
N ?= 100
NS ?= 20,50,100,200

.PHONY: help l0 l1-patch l1-miss l2-queries l2-bench bench l3-fetch l3-slots l3-apply \
        eval-l1 eval-l3 backtest-recommend sim v1 curve recovery baseline verify repair manifest smoke

help:
	@grep -E '^[a-z0-9-]+:.*?##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'

l0:            ## L0 synthetic fixtures (+ expectations.json)
	$(PY) tools/make_l0.py --out L0_formats --engine $(ENGINE)

l1-patch:      ## L1 query variants, dev/holdout, expect_hit/miss, docid_map, dataset.json
	$(PY) tools/l1_patch.py --datasets datasets

l1-miss:       ## rewrite only the two negative controls (expect_miss.tsv / expect_miss_nl.tsv)
	$(PY) tools/l1_patch.py --datasets datasets --only-expect-miss

l2-queries:    ## L2 hot-term table (with true hit counts)
	$(PY) tools/make_l2.py queries

l2-bench:      ## L2 tiered latency bench (needs $(AE))
	$(PY) tools/make_l2.py bench --tier 118605 --queries-limit 6 --ae $(AE)

bench:         ## five-mode CJK latency bench (engine mode needs ../asset-engine or $AE_ENGINE)
	$(PY) bench/run_bench.py --mode all --rebuild

l3-fetch:      ## L3 fetch + derive + assemble (network; stages are independent)
	$(PY) tools/l3_fetch.py met cma commons openverse coco fsd50k objaverse fonts synth_rights derive assemble

l3-slots:      ## L3 slot needs + auto qrels
	$(PY) tools/make_slots_l3.py

l3-apply:      ## L3 -> asset-engine DB (needs $(AE))
	$(PY) tools/apply_l3.py --db /tmp/ae_l3.db --ae $(AE)

eval-l1:       ## L1 metrics for $(DS)/$(QF).tsv (dev split)
	$(PY) tools/eval_ae.py --dataset $(DS) --queries $(DS)/$(QF).tsv \
	  --qrels $(DS)/qrels_dev.tsv --split dev --miss-file $(DS)/expect_miss.tsv \
	  --ae $(AE) --out results/l1/$(notdir $(DS))_dev_$(QF).json

eval-l3:       ## L3 task/metric metrics (needs a DB from l3-apply)
	$(PY) tools/eval_tasks.py --db /tmp/ae_l3.db --ae $(AE) --out results/l3/eval_tasks.json

backtest-recommend:  ## ladder journal metrics (BTDB; --no-paired is read-only, paired wants a COPY)
	$(PY) tools/backtest_recommend.py --db $(BTDB) --paired --out results/recommend/backtest.json

sim:          ## the virtual user (SIMDB = a COPY of the engine db; --wipe-journal)
	$(PY) tools/simulate_users.py --db $(SIMDB) --users $(USERS) \
	  --holdout-subjects $(HOLDOUT) --wipe-journal --engine $(ENGINE) \
	  --out $(SIMDB).manifest.json

v1:           ## sim→LoRA: export → split → train (the kernel's trainer, MPS;
              ##   --manifest keeps the holdout moments out of train/dev)
	$(PY) tools/run_v1.py --db $(SIMDB) --runs $(V1RUNS) --n $(N) \
	  --manifest $(SIMDB).manifest.json --max-tokens $(MAXTOK) \
	  --accum $(ACCUM) --engine $(ENGINE)

curve:        ## the learning-curve n-sweep (frozen holdout + paired CIs per point)
	$(PY) tools/learning_curve.py --db $(SIMDB) --manifest $(SIMDB).manifest.json \
	  --ns $(NS) --runs $(V1RUNS)/curve --max-tokens $(MAXTOK) \
	  --engine $(ENGINE)

recovery:     ## recovery/calibration vs the sim's known ground truth (SOURCE=stored|server|one-shot)
	SOURCE=$${SOURCE:-stored} $(PY) tools/eval_recovery.py --db $(SIMDB) \
	  --manifest $(SIMDB).manifest.json --source $$SOURCE --engine $(ENGINE) \
	  --per-moment --out $(V1RUNS)/eval_$$SOURCE.json

baseline:      ## reference baseline (SQLite FTS5 bigram BM25) on beir-scifact
	$(PY) tools/eval_retrieval.py --corpus datasets/beir-scifact/corpus.tsv \
	  --queries datasets/beir-scifact/queries.tsv --qrels datasets/beir-scifact/qrels.tsv \
	  --db /tmp/scifact.fts.db --run /tmp/scifact.run --out /tmp/scifact.json

verify:        ## self-check (manifest sha256, L0 parity, L3 licence/split, dups)
	$(PY) tools/verify.py

repair:        ## fix relocation damage (absolute symlink, degraded hardlinks)
	$(PY) tools/verify.py --repair

manifest:      ## regenerate manifest.json
	$(PY) tools/make_manifest.py --root . --out manifest.json

smoke:         ## offline tests (no network, no engine)
	$(PY) -m pytest tests/ -q
