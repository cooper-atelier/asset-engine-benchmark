# results/recommend — the ladder's journal-native metrics

`backtest_recommend.py` replays the engine's OWN session journal over a DB.
The committed `backtest.json` is the regression baseline for the
recall-first re-scope (the v2 embedder), not a ranking verdict.

## schema_ver 2 — field semantics

Fields marked ▲ changed meaning since schema_ver 1; a consumer comparing
across versions must stratify on `schema_ver`.

| field | meaning |
|---|---|
| `schema_ver` | ▲ 2 — moment keys, dual coverage, real/synthetic labels, provenance fields |
| `engine_rev` | `--engine-rev` > `$AE_REV` > git HEAD of the engine checkout (`-dirty` when the tree has changes) |
| `engine` / `db` / `generated_at` | provenance: which checkout, which journal, when |
| `ms` | wall time of the run |
| `probe` | the read-only half (no events written) |
| `probe.source` | ▲ `"real"` — the gate's set: the journal's REAL purposes |
| `probe.moments` | decision moments (the engine's `journal_moments` rule — below) |
| `probe.acceptances` | assets taken across those moments |
| `probe.covered` / `coverage_pct` | taken assets inside the fresh top-cap recall |
| `probe.coverage_recall_pct` | ▲ same number, explicitly labeled — the improvable LOWER bound the embedder targets; THE GATE |
| `probe.coverage_slate_pct` | ▲ the assets the ladder ACTUALLY rendered (each recommend moment's frozen `detail.candidates`) — the reranker's historical CEILING. `null` until the journal holds resolved recommend moments |
| `probe.slate_moments` | how many moments carry a frozen slate |
| `probe.accepted_at_k` | ▲ moments with ≥1 taken asset in the recall (per-moment, not per-asset) |
| `probe.none_vs_taken` | moments where recall offered nothing but the agent took assets anyway — the browse layer's share |
| `probe.repeat_assets` | assets taken across ≥2 moments — the reuse signal R0's shrinkage gate reads |
| `probe.flags` / `probe.cap` | the recall configuration replayed |
| `probe.per_moment[]` | ▲ `key` (`rec-<event_id>` or `ext-<session>-<purpose>`), `session_id`, `purpose`, `taken`, `covered`, `slate_covered` (slate moments only) |
| `probe.synthetic` | ▲ the F2 tuning set (`--synthetic-file`): `source: "synthetic"`, `gate: false` — REPORTED, never gated. A synthetic query tuned to a template description rewards the retriever for matching its own generator (Goodhart); the gate stays on the real purposes |
| `paired` | the write half — WRITES recommend events (wants a DB COPY) |
| `paired.model` | the rung replayed (`v0`) |
| `paired.wins/losses/ties` | first-taken-asset rank, model vs R0, both vectors in OPTIONS space (seed-invariant — letters only relabel) |
| `paired.win_rate` | `(wins + 0.5·ties) / n` — reads ONLY where recall offered an answer; `absent` moments (taken asset in neither vector) are excluded from the rate, listed per-moment |
| `paired.median_rank_gain` | median rank improvement on won moments (`999` = v0-only) |
| `paired.per_moment[]` | `verdict`: `v0` / `r0` / `tie` / `v0-only` / `r0-only` / `absent` |

## The moment rule (the engine's, one definition)

`journal_moments` (engine `recommend.py`) — shared by the doctor probe,
the export, and this tool:

- a session WITH recommend events → one moment PER recommend event
  (key `rec-<event_id>`; taken = the window resolution; slate = the
  stored candidate list);
- an extract-only session → `(session, purpose)` groups over extract/
  deposit events whose purpose was STATED — `purpose_inherited` events
  create no moment (an inherited purpose is the session's, not a
  decision's);
- test sessions (`sessions.meta.test`) and cross-project attaches are
  excluded.

## Regenerating

```sh
make backtest-recommend BTDB=/path/to/db_copy        # paired (writes)
python tools/backtest_recommend.py --db DATA/assets.db --no-paired \
  --synthetic-file /tmp/synth.jsonl --out results/recommend/backtest.json
```

Read-only (`--no-paired`) is safe on the live journal; paired mode wants a
copy. The baseline was regenerated 2027-01-01 against the prod journal:
14 moments, 110 acceptances, coverage 4.5%, accepted@k 14.3%,
none-vs-taken 12, repeat 11 (the verification session excluded; slate
coverage `null` until prod holds resolved recommend moments).

## The R27 coverage arms (2027-01-02)

`coverage_r27_vec{10,25}.json` — the reproducible root-relative index
(schema v7, text_ver 2), BARE queries, the same 14 test-excluded
moments: **4.5% → 16.4% (k=10) → 21.8% (k=25)** (`gate: true`).
`coverage_r27_vec{10,25}_instructed.json` — the A/B arm with the bge-m3
retrieval instruction on the query side: 10.9% / 11.8%. The instruction
is tuned for passage retrieval and these docs are short path+tags+desc
lines, so the lever (`AE_VEC_QUERY_PREFIX`) defaults EMPTY — the
instructed arm is recorded, not the default.