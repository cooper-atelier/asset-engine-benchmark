# asset-engine-benchmark

一个**从源码重建的多层素材库基准**，为 [asset-engine](https://github.com/cooper-atelier/asset-engine)
而建；任何能「检索这个语料」并「带权利把素材取出去」的引擎都可以用它打分。

**本仓库不提交语料数据——只有一处例外：** `bench/corpus.tsv`，MIRACL zh-mini 前 6,000 篇
（Apache-2.0，2.2 MB），即 CJK 测试切片所跑的公开延迟/回归集。其余全部是**脚本**：
**抓取语料的脚本**（HF 镜像 + 开放博物馆/档案 API）、**把语料组装成引擎可用形态的脚本**、
**指标定义与评测 harness**、**参照基线**、**已记录的成绩**——按需重建，并用 sha256 校验。

- English: [`README.md`](README.md)
- 数据许可与 public/local 划分：[`DATA_LICENSES.md`](DATA_LICENSES.md)
- 语料层文档（中文）：[`docs/`](docs/) —— 语料库 README、v2 设计草案、公开子集表

---

## 为什么要分层

本地素材引擎要同时做好两件事，而多数「检索 benchmark」只测其中一件：

1. **文本检索** —— 中/日/英查询能不能把对的文档排上来；返回 0 行时，引擎说的话**是否属实**。
2. **素材工作** —— agent 能不能找到**可用的素材**（图/矢量/音频/字体/3D）、看见它（联系表）、核对权利、
   带署名取出去——并且不过度匹配、不悄悄丢 provenance。

所以每一层都带**负控**：必须 0 行的 query、**不该**被折成近重复的资产、必须被 `--publishable` 排除的许可。

| 层 | 是什么 | 重建后规模 | 测什么 |
|---|---|---|---|
| **L0** | 引擎 formats 注册表里每个 `kind`/`subtype` 的合成夹具 + 畸形/边角文件（截断、0 字节、错扩展名、深路径、硬链接/副本/符号链接重复） | 105 文件 / 1.5 MB | 抽取器覆盖、畸形输入安全、sha256/inode/符号链接处理（`expectations.json` 给出期望 `kind/subtype/dims/duration_ms/expect_error`） |
| **L1** | 文本检索：7 个数据集（中/日/英），`corpus.tsv` + `queries*.tsv` + 分级 `qrels`，确定性 **dev/holdout** 划分、关键词/BEIR/自然语言三种 query 变体、docid 映射、两个负控 | 419 MB | nDCG@10、Recall@10/@100、MRR@10、**0 行率**、**0 行误判率**（0 行却怪语料没有）、p50/p95 延迟 |
| **L2** | 规模/延迟：T2Retrieval（118,605 篇 / 1.036 亿字符）+ 18 个高频词及真实命中数 | 265 MB tsv | scan 时间、DB 体积、逐词延迟；CJK 悬崖 |
| **L3** | 多模态素材层：627 个资产（photo/audio/font/vector/animation/3d/video），来自 Met、Cleveland、Commons、COCO、FSD50K、Objaverse、Google Fonts、Openverse + 合成权利样本；带 rights/tags/works/relations、近重复 GT、难负例、115 条 slot 需求、16 条任务 | 154 MB | slot 命中/精度、rights 覆盖、`--publishable` 正确性、checkout+credits、联系表、works、facets、朝向过滤、kind 覆盖 |
| **L4** | 契约/不变量输入（复用引擎自带 tests + L0 fuzz 输入） | — | schema/不变量回归 |

---

## 快速开始

### 依赖

- Python ≥ 3.10（`pillow` + `numpy`（L0 夹具）、`pyarrow`（BEIR parquet→TSV）；`sqlite3` 为标准库）
- PATH 里要有 `ffmpeg`（L0 音视频夹具）
- 引擎侧评测需要一个 `ae` 可执行文件（`--ae /path/to/asset-engine/.venv/bin/ae` 或 `AE_BIN=…`）

### 1 · 构建语料（需要网络）

```sh
# L1 文本数据集（HF 镜像；fetcher 进程内绕过系统代理并校验 LFS sha256）
python tools/hf_mirror_fetch.py --repo C-MTEB/T2Retrieval \
    --path data/corpus-00000-of-00001-8afe7b7a7eca49e3.parquet --out datasets/cmteb-t2retrieval
python tools/parquet_to_tsv.py            # parquet / BEIR qrels -> corpus/queries/qrels TSV
python tools/build_miracl_mini.py --lang zh --shards-glob '_tmp_miracl_zh/docs-*.jsonl.gz' \
    --out datasets/miracl --distractors 50000 --seed 20261227
python tools/miracl_mini_to_tsv.py
python tools/l1_patch.py --datasets datasets      # query 变体、dev/holdout、expect_hit/miss、docid_map、dataset.json

# L0 合成夹具
python tools/make_l0.py --out L0_formats --engine /path/to/asset-engine

# L2 规模档
python tools/make_l2.py queries
python tools/make_l2.py bench --tier 118605 --queries-limit 6 --ae "$AE_BIN"

# L3 多模态资产（各阶段可单独跑；`assemble` 只用 _raw 重建 metadata，不重下文件）
python tools/l3_fetch.py met cma commons openverse coco fsd50k objaverse fonts synth_rights derive assemble
python tools/make_slots_l3.py                    # 115 条 slot 需求 + 自动 qrels
```

### 2 · 组装进引擎

```sh
# L1：eval_ae.py 自己物化文档树（53,786 篇 ≈ 5 s）并 scan
# L3：一条命令建好整个素材库
python tools/apply_l3.py --db /tmp/ae_l3.db --ae "$AE_BIN"
#   scan -> adopt-manifest（kind/category/rights/tags/title）-> meta era/medium -> works -> relations
```

### 3 · 评测

```sh
# L1 检索 + 两个 0 行指标 + 延迟（写 metrics json 与 TREC run）
python tools/eval_ae.py --dataset datasets/miracl-zh-mini \
  --queries datasets/miracl-zh-mini/queries_kw.tsv \
  --qrels   datasets/miracl-zh-mini/qrels_dev.tsv --split dev \
  --miss-file datasets/miracl-zh-mini/expect_miss.tsv \
  --ae "$AE_BIN" --out results/l1/miracl-zh-mini_dev_queries_kw.json

# 在同一份 qrels 上给 query 模型变体打分（可重复；注意用 `=`，否则 argparse 会吃掉）
python tools/eval_ae.py … --search-arg=--any --search-arg=--expand

# 进程内同胞 harness（同指标、不起 ae 子进程；需要 engine checkout）。
# --corpus 收两种形态：物化后的文档树，或数据集目录（内含 corpus.tsv——
# 自动在 --work 下物化；直接扫数据集目录只会索引 manifest 行，静默 0 分）。
# 结果 JSON 记录 corpus_type + engine_rev/inputs_sha256/generated_at
python tools/run_eval.py --corpus datasets/miracl-zh-mini \
  --queries datasets/miracl-zh-mini/queries_kw.tsv \
  --qrels   datasets/miracl-zh-mini/qrels_dev.tsv \
  --max-queries 30 --miss-file datasets/miracl-zh-mini/expect_miss.tsv \
  --work /tmp/ae_eval --out /tmp/miracl-zh-mini.json

# L3 任务/指标层
python tools/eval_tasks.py --db /tmp/ae_l3.db --ae "$AE_BIN" --out results/l3/eval_tasks.json

# 推荐梯子的日志原生指标：probe（双口径覆盖率 / accepted@k / none-vs-taken / 重复）
# + paired R0-vs-v0 名次胜率（读存储的 options 空间分数）。probe 只读；
# paired 会写 recommend 事件 —— --db 指一份副本。引擎：$AE_ENGINE > ../asset-engine。
# --synthetic-file 附加 F2 调优集到 probe.synthetic（只报告、永不进门槛 ——
# 门槛看真实 purpose）
python tools/backtest_recommend.py --db /tmp/ae_rec/db_copy --paired \
  --out results/recommend/backtest.json

# 参照基线（SQLite FTS5 bigram BM25，与引擎无关）
python tools/eval_retrieval.py --corpus datasets/beir-scifact/corpus.tsv \
  --queries datasets/beir-scifact/queries.tsv --qrels datasets/beir-scifact/qrels.tsv \
  --db /tmp/scifact.fts.db --run /tmp/scifact.run --out /tmp/scifact.json
```

### 4 · 自检（并修复搬运损伤）

```sh
python tools/make_manifest.py --root . --out manifest.json   # 每个文件的 sha256
python tools/verify.py                                       # manifest + L0 对齐 + L3 许可/split + 重复样本
python tools/verify.py --repair                              # 语料被拷到别处之后
```

`verify.py --repair` 存在的原因：**拷贝已构建的语料会弄坏两个夹具** —— L0 的绝对符号链接会断，
L3 的硬链接会退化成「字节相同的独立副本」。repair 会把符号链接改成相对、并按 `_raw/_derive_extra.json` 重新硬链接。

---

## 给引擎打分（契约）

任何引擎都能被评测，harness 只假设：

1. **L1** —— 给定 `corpus.tsv`(docid/title/text)、`queries*.tsv`、`qrels*.tsv`，为每个 query 产出 docid 排序。
   harness 把每篇物化成一个 `.md`（`# 标题` + 正文），并通过**一个 asset 的全部 locations** 映射回 docid
   （sha256 去重会把 docid 藏到非主 location 后面），用 `urllib.parse.unquote(basename)`。
2. **L3** —— 一个由 `apply_l3.py` 产出的库（含 assets/rights/tags/works/relations）；`eval_tasks.py` 会用
   agent 真正会问的问题去问 CLI。
3. **日志** —— `backtest_recommend.py` 回放引擎自己的 session journal，用引擎的唯一定义
   （`journal_moments`）：有 recommend 事件的 session 每个 recommend 事件出一个 moment
   （键 `rec-<event_id>`，slate = 存储的候选表）；纯 extract 的 session 按**明示** purpose
   分组（继承的 purpose 不成 moment）；测试 session 排除。probe 报**两个**覆盖率 ——
   `coverage_recall`（新鲜 top-cap 回放，可改进的下界，embedder 的目标、门槛看它）与
   `coverage_slate`（梯子实际渲染过的候选 —— 重排器的历史上限）。probe 半边只读；
   paired 半边会写 recommend 事件，所以要一份库副本。

每个结果 JSON 都记录 provenance，使成绩在**引擎更新与语料更新**之间仍可比较：

```json
{ "engine_rev": "b56ce7f-dirty", "search_args": [], "generated_at": "…",
  "inputs_sha256": {"corpus.tsv": "…", "queries_kw.tsv": "…", "qrels_dev.tsv": "…", "dataset.json": "…"} }
```

`engine_rev` = `--engine-rev` > `$AE_REV` > `ae` 所在 checkout 的 git HEAD；工作树有改动时加 `-dirty`
（未提交的引擎不该看起来像发布版）。`eval_tasks.py` 记录 `engine_rev` + `corpus_rev`（`L3_media/metadata/assets.jsonl` 的 sha256 前缀）。

发布成绩：把 JSON 放到 `results/<layer>/`，并在下面的表里加一行。**只在 `dev` 上调参**
（`qids_dev.txt` = `sha1(qid)[:8] % 10 < 3`），**最终报告用 `holdout`**。

---

## 已记录的成绩

### L1 · 参照基线（SQLite FTS5 bigram BM25 —— 不涉及引擎）

| 数据集 | queries | nDCG@10 | Recall@10 | MRR@10 | 单查询延迟 |
|---|---:|---:|---:|---:|---:|
| cmteb-t2retrieval (zh) | 22,812 | 0.6245 | 0.6121 | 0.7791 | 25.9 ms |
| cmteb-duretrieval (zh) | 2,000 | 0.5708 | 0.5830 | 0.7166 | 13.5 ms |
| cmteb-mmarco (zh) | 6,980 | 0.4807 | 0.6067 | 0.4462 | 10.8 ms |
| miracl-zh-mini (zh) | 393 | 0.4069 | 0.6132 | 0.3740 | 3.9 ms |
| miracl-ja-mini (ja) | 860 | 0.5673 | 0.7828 | 0.5427 | 23.8 ms |
| beir-scifact (en) | 300 | 0.6694 | 0.7989 | 0.6352 | 7.8 ms |
| beir-nfcorpus (en) | 323 | 0.3091 | 0.1494 | 0.5140 | 1.9 ms |

### L1 · asset-engine，dev 子集（40/30/40 条 query）

| 数据集 / query 文件 | 引擎 | nDCG@10 | Recall@10 | MRR@10 | 0 行率 | 0 行却怪语料 | p95 | 严格负控 0 行 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| beir-scifact / `queries_kw` | R22 `b56ce7f` | 0.6988 | 0.7958 | 0.6824 | 7.5% | 7.5% | 0.085 s | — |
| beir-scifact / `queries_kw` | R23 `8e32d68` | 0.6988 | 0.7958 | 0.6824 | 7.5% | **2.5%** | 0.115 s | **20/20** |
| miracl-zh-mini / `queries_kw` | R22 `b56ce7f` | 0.2752 | 0.4861 | 0.2403 | 10.0% | 10.0% | 0.521 s | — |
| miracl-zh-mini / `queries_kw` | R23 `8e32d68` | **0.3936** | **0.5667** | **0.4164** | **3.3%** | **0%** | **0.176 s** | **20/20** |
| beir-nfcorpus / `queries_beir`（长问句） | R22 / R23 `8e32d68` | 0.2110 | 0.1101 | 0.3542 | **45.0%** | 45% → 15% | 0.077 → 0.096 s | 20/20 |

读法：R22 行是**修复前**基线（无 body 索引）；R23 行是**修复后**引擎，在 `8e32d68` 上重跑——每个
`results/l1/*.json` 现在都带 `engine_rev` + `inputs_sha256` + `generated_at`，每行成绩都可归因到一个版本。
中文检索 nDCG@10 从 0.2752 → 0.3936，「0 行却怪语料没有、去外部抓」的误判从 10% → 0%。nfcorpus 长问句
45% 的 0 行来自 **AND 语义**——`--any` 就是为它准备的（见「已知限制」）。

### L2 · 规模/延迟（T2Retrieval，118,605 篇 / 1.036 亿字符，`--limit 3`）

| 引擎 | scan | DB | 数学 | 几何 | 椭圆 | 日本 | 经济 | 中国 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| R22（无 body 索引） | 90.1 s | 648 MB | 4.2 s | 2.2 s | 2.3 s | 12.1 s | 33.9 s | >300 s（超时） |

CJK 悬崖在这里复现；在 v5 引擎上，同一形状在 1.45 亿字符的生产库上是 0.2–0.7 s（2026-12-28 独立交叉验证）。

### L3 · 素材层（R23 `8e32d68`）

| 指标 | 值 |
|---|---:|
| 资产 / rights 覆盖 | 627 / **100%** |
| slots（人工复核） | 115（20） |
| slot_hit@10 / slot_precision@10 | **0.9913** / **0.6522** |
| slot 0 行率 | 0.0% |
| `--publishable` 违规 | 0（16 个不可发布资产被排除） |
| checkout + CREDITS | 3 件，7 行 credits（license + sha256） |
| 联系表 | 208 KB |
| works | 3 组 × 8 parts |
| facets | era 15 · medium 40 · license 22 · tag 40 |
| orient=portrait | 20/20 |
| kinds | photo 537 · audio 30 · font 20 · vector 17 · animation 14 · 3d 8 · video 1 |

`slot_hit` 高是因为 need 与元数据同源（对「元数据→检索」链路是上界）；**`slot_precision` 0.65 才是可用信号**。

### L4 · 推荐梯子（日志原生 —— 生产 journal，schema_ver 2）

| 指标 | 值 |
|---|---:|
| moments / 接受数 | 14 / 110（验证 session 已排除） |
| coverage_recall（top-25，`--expand --any`） | **4.5%**（5/110） |
| coverage_slate | 待生产日志出现已决议的 recommend moment |
| accepted@k（top-25 内 ≥1 个被取资产） | 14.3%（2/14） |
| none-vs-taken（召回什么都没给出的 moment） | 12/14 |
| 重复资产（跨 ≥2 个 moment 被取） | 11 |
| paired v0 vs R0（上一轮基线，可比较的 moment） | 1W / 1L / 0T —— 13/15 缺席 |

paired 胜率只在召回给出过答案的地方有意义：15 个 moment 里有 13 个，被取资产根本挤不进
25 个候选 —— 覆盖率问题透过梯子显形。这是 recall-first 重定范围（embedder）的回归基线，
不是排序结论。字段语义在 `results/recommend/README.md`（schema_ver 2：moment 键、双口径
覆盖率、real/synthetic 标签、provenance），逐 moment 明细 + provenance 在
`results/recommend/backtest.json`。

### L5 · sim→LoRA（虚拟用户 —— v1 的训练数据，ground truth 已知）

梯子的 v1 级要训练约 200 个已决议 moment —— 日志要攒 8–10 周。模拟器把这段等待变成可测量的：
N 个**虚拟用户**，任务侧的 purpose（绝不从资产字段派生 —— 循环性规则），引擎的**真实召回 +
R0 渲染**（每个用户一条 recommend 事件），以及 slate 上的效用模型 —— 其中 R0 看不见的分量
（描述的 bge-m3 余弦 + 每（用户, 资产）的隐变量）给 adapter 留出超过「模仿 R0」的头部空间。
批量接受（NegBin 均值 7.4、上限 24）、靠前字母的位置加成、none/skip 机制。Ground truth
（效用排序 + 接受批次）进 manifest，日志进 sim 库，标成 **synthetic session** —— 永不进真实
闸门、dev/holdout 或晋升计数。**Subject 级 holdout**（round-28 的修复）：十个 subject 里最后
两个是冻结的评估集 —— 2000 个 moment 里的 403 个，与训练集**零**共享 purpose。校准闸门：sim
的统计必须和真实对上 —— batched **@ full slate** 7.46 对真实 7.4（薄 slate 会截断批次 ——
min(want, n) —— 所以总体 6.5 是伪影）—— *对不上就先修模拟器，不要训练*。

```sh
# 准备：引擎库的一份副本（APFS clone 是瞬时的）
cp -c $(ENGINE)/data/assets.db /tmp/ae_sim3k/t.db

make sim  SIMDB=/tmp/ae_sim3k/t.db USERS=2000 HOLDOUT=2   # 虚拟用户（冻结 holdout）
make v1   SIMDB=/tmp/ae_sim3k/t.db N=200                  # export → 切分 → 训练
make curve SIMDB=/tmp/ae_sim3k/t.db NS=20,50,100,200      # n 扫描（冻结 holdout，配对 CI）
make recovery SOURCE=server SIMDB=/tmp/ae_sim3k/t.db      # 恢复/校准
```

流水线：`simulate_users.py` → `run_v1.py`（引擎自己的 export —— `--include-synthetic` +
**`--manifest`**，holdout moment 永不进 train/dev —— 然后内核的 `finetune_lora.py`，bench
副本 + MPS 设备行：与 server 服务时完全相同的内核渲染 + 字母 softmax 交叉熵）→
`eval_recovery.py`（恢复：top-1/NDCG@5/成对，对照已知 ground truth；校准：对软目标语义的
ECE/Brier；none/skip/abstain 三个 AUC；每个指标带 **moment 重采样 95% CI**；
`--eval-holdout`）→ `learning_curve.py`（每个点和 R0 臂共享**冻结 holdout** + 每点对 R0 的
**配对** bootstrap + `--accum`）。迁移测试 —— sim 训出的 adapter 在**真实** moment 上
`--paired` 回测 —— 无论结果如何只报不晋升（「在 sim 上更好」永远不写成「在真实上更好」）。
边界：sim moment 永不进 200 闸门、dev/holdout 或晋升；`--include-synthetic` 是 sim 读自己
日志的专用口子。

**Round-28 评审**（sim→LoRA 的 critical review；7.5/10 —— 工程 9.0 / 方法 6.5 / 结果可信度
6.0）用本轮自己的产物重算了全部声明，时间 holdout 的「NDCG +15% — cleared」没有存活：
100 个 holdout purpose 里 42 个与训练集逐字相同（100/100 subject、30/30 cell 都见过 ——
最近邻内插），**配对**的 LoRA−R0 NDCG@5 差 +0.041、CI [−0.011, +0.094]（P(diff>0) 0.37；
none-AUC [0.557, 0.821] 是唯一过 0.5 的信号；80% 功效需要 ~335 个 holdout moment），sim
SNR ≈0.21，desc_cos 在 **90% 的候选上是死的**（全局 top-300 对词法 slate —— 9.7% 非零），
n=20 在 reference 内核上只训了 **2 个 optimizer step**（~17 分钟/microbatch ——
flash-linear-attention 的 ops 要 import triton，而 triton **没有 macOS wheel**，包装器
默默回退）。三个结构性修复都落了地：subject holdout、desc_cos 对 served slate 算
（155/155 非零）、训练路径的旋钮（`--accum`、`--max-tokens 4096` —— 每 token 便宜 1.9×）。

**Round-27 各臂**（200-moment sim —— 被 round-28 评审取代，作为评审对象保留，
`results/l5/`）：

| 臂 | top-1 恢复 | NDCG@5 | 成对 | ECE | none-AUC |
|---|---:|---:|---:|---:|---:|
| R0（stored，对照臂） | 7.5% | 0.299 | 52.6% | — | — |
| v0 zero-shot（基座模型，MLX server） | 8.5% | 0.262 | 51.9% | 0.027 | 0.568 |
| v1 LoRA n=100（在 sim 上训练，2 epochs） | 10.5% | 0.333 | 53.7% | 0.006 | 0.593 |

Holdout 切片（moment ≥ 100）：R0 9.0/0.271/52.5；v0 8.0/0.274/53.2/0.027/0.515；LoRA 8.0/
0.312/52.9/0.007/0.694。评审的配对重算：NDCG@5 +0.041、CI [−0.011, +0.094] —— 「cleared」
只是个点估计。

**学习曲线，终版**（403 个冻结 holdout moment —— subject 8-9 从未训练；
`results/l5/eval_curve_3k.json`；每个 CI 都是 moment 重采样）：

| 臂 | top-1 恢复 | NDCG@5 | 成对 | ECE | none-AUC | skip-AUC |
|---|---:|---:|---:|---:|---:|---:|
| R0（stored 对照） | 15.9% [12.4, 19.4] | 0.417 [0.382, 0.452] | 54.3% [52.9, 56.0] | (0.119 rank-norm) | — | — |
| v0 zero-shot | 9.9% [7.2, 12.9] | 0.342 [0.314, 0.371] | 51.4% [49.9, 53.4] | 0.031 | 0.616 | 0.654 |
| v1 LoRA n=20 | 14.6% [11.2, 18.1] | 0.389 [0.355, 0.423] | 50.2% [48.4, 51.8] | 0.005 | 0.622 | 0.476 |
| v1 LoRA n=50 | 11.4% [8.4, 14.6] | 0.388 [0.354, 0.421] | 49.9% [47.5, 50.9] | 0.006 | 0.629 | 0.531 |
| v1 LoRA n=100 | 13.4% [10.2, 16.9] | 0.393 [0.360, 0.428] | 50.5% [48.7, 51.9] | 0.006 | 0.605 | 0.544 |
| v1 LoRA n=200 | 14.4% [10.9, 17.9] | **0.407** [0.374, 0.440] | 51.2% [49.2, 52.8] | 0.006 | **0.659** | 0.567 |

**配对（LoRA − R0）NDCG@5**（moment 配对 bootstrap）：n=20 [−0.051, −0.006] → n=50 [−0.053,
−0.006] → n=100 [−0.048, +0.001] → **n=200 [−0.032, +0.012]** —— 差距单调收窄，n=200 是第一个
CI 含零的点：crossover 就在 200 个 moment 出头，或者渐近线在 R0 之下。弃权闸门是最干净的
上升信号（skip-AUC 0.476 → 0.567，abstain 0.578 → 0.636 随 n；none 与 skip 分开报 —— 真实
日志没有任何弃权记录，none 率是设计值）。校准在 n=20 就学完了（ECE 0.031 → 0.005，6×），
之后持平。

**「SLM 到底有没有用」的诚实答案** —— 对 zero-shot readout：有用（NDCG +0.065、top-1
+4.5 pp、ECE 5×、弃权 AUC 全线上升）。对 R0 对照：**n=200 还没过** —— R0 的词法排序保住
了优势（slate 本来就是 R0 的候选，效用又是 R0 可见特征搭的），adapter 在朝它收敛但在测量
范围内没有穿过。crossover 就在曲线分辨率（SNR 0.2、403 moment）的稍远处 —— 后续是 triton
速度（更多 n）、v2 候选集或 SNR 调优，而不是「再多训一点」。

**迁移测试（P4，已跑）：** adapter 自己占一个端口，**真实** 14 个 moment 对着它 paired 回测 ——
**1W / 1L / 0T**（`results/recommend/transfer_v1_sim_n100.json`）。按设计只报不晋升，而且几乎
无信息量：14 个真实 moment 里有 13 个的 top-25 里根本没有被取资产（`slate_moments: 0` ——
覆盖率问题透过梯子显形），迁移库还是 round-27 之前拷的（`engine_rev: e0d59c1-dirty`）——
paired 检验是掷硬币，「没有灾难性的 sim→real 排序退化」是一种读法，不是结论。晋升要靠真实
日志自己的 paired A/B。

**复现迁移测试：**

```sh
cp -c $(ENGINE)/data/assets.db /tmp/ae_p4/t.db        # paired 会写 —— 用副本
<venv>/bin/python -m startlux_decision.server \
    --model <runs>/v1_n100/adapter/merged --port 8092
AE_REC_SERVER=http://localhost:8092 python tools/backtest_recommend.py \
    --db /tmp/ae_p4/t.db --paired --out results/recommend/transfer_v1_sim.json
```

---

> **CI**：`docs/github-actions-ci.yml` 是现成的 GitHub Actions 工作流（编译全部工具 + 离线 smoke 测试）。
> 它暂时放在 `.github/workflows/` 之外，因为创建本仓库的 token 没有 `workflow` scope；
> 把它移到 `.github/workflows/ci.yml`（或 `gh auth refresh -s workflow` 后重新加入）即可启用。

## 仓库结构

```
tools/                      构建 · 组装 · 评测 · 自检（保持扁平，脚本里的 ROOT 假设才成立）
  hf_mirror_fetch.py        HF 镜像下载（绕过代理 / LFS sha256 / 断点续传）
  parquet_to_tsv.py         parquet / BEIR qrels -> corpus/queries/qrels TSV
  build_miracl_mini.py      MIRACL mini 语料（判定 docs + 5 万随机干扰，固定 seed）
  miracl_mini_to_tsv.py     mini jsonl -> TSV
  l1_patch.py               query 变体、dev/holdout、expect_hit、expect_miss(+_nl)、docid_map、dataset.json
  make_l0.py                L0 合成夹具 + expectations.json
  make_l2.py                L2 query 表 / 分档延迟 bench
  l3_fetch.py               L3 抓取 + derive + assemble（met|cma|commons|openverse|coco|fsd50k|objaverse|fonts|synth_rights|derive|assemble）
  make_slots_l3.py          L3 slot 需求 + 自动 qrels
  materialize_docs.py       TSV -> 每篇一个 .md
  apply_l3.py               L3 -> asset-engine 库（scan + adopt-manifest + era/medium + works + relations）
  eval_retrieval.py         参照基线（SQLite FTS5 bigram BM25）+ nDCG/Recall/MRR
  eval_ae.py                L1 harness（+ 0 行指标、provenance、--search-arg）
  run_eval.py               L1 harness，进程内直跑 asset-engine（$AE_ENGINE > ../asset-engine）
  backtest_recommend.py     梯子日志指标：probe（只读）+ paired R0-vs-v0（$AE_ENGINE > ../asset-engine）
  gen_corpus.py             确定性合成语料（smoke/dev，固定 seed）
  eval_tasks.py             L3 任务/指标 harness（在本仓库运行时加 --l3-dir）
  make_manifest.py          manifest.json（每个文件的 sha256）
  verify.py                 自检（+ --repair 修搬运损伤）
bench/                      五模式 CJK 延迟基准 + 已提交的 6k 公开语料 + 20 个词
results/                    已记录指标（baseline / l1 / l2 / l3 / recommend）—— 不含语料数据
docs/                       语料 README、v2 设计草案、公开子集表（中文）
tests/                      离线 smoke 测试（不联网、不需要引擎 ——
                            两个碰引擎的模块在没有 checkout 时自动 skip）
```

---

## 更新语料（并保持成绩可比）

1. 重跑需要的抓取/派生阶段（`l3_fetch.py <stage>`、`hf_mirror_fetch.py`…）；
2. `python tools/l1_patch.py --datasets datasets`（只改负控用 `--only-expect-miss`）；
3. L3 元数据变了就 `python tools/make_slots_l3.py`；
4. `python tools/make_manifest.py --root . --out manifest.json` 然后 `python tools/verify.py`；
5. 重跑 harness —— 每个结果 JSON 都带 `inputs_sha256` / `corpus_rev`，成绩永远能归因到确切的语料状态。

---

## 已知限制

- **没有 AIC**（`api.artic.edu` 直连与代理均 TLS 失败，2026-12-28）→ L3 用 Met + CMA + Commons 补足。
- **音频/视频种类偏少**：30 个 FSD50K wav + 1 个 webm；Commons 的 ogg/flac/midi/mp4 因 `cirrussearch-too-busy-error` 抓不到。要测这些容器的 duration 需补采。
- **Commons 搜索间歇限流**；**HF 镜像连续请求会 429**（fetcher 已重试）。
- **COCO 图像未逐张核验许可**（Flickr CC-BY 混合）——按 attribution 类使用，再分发前请复核。
- **MIRACL mini 的干扰文档是随机抽样**，绝对分数偏高，只作相对对比。
- **C-MTEB 三个集在 HF 上无 license 标注** → 仅本地使用。
- **`expect_miss.tsv` 按构造与模型无关**（语料里不可能出现的文字/二元组）。`expect_miss_nl.tsv` 只对 AND/整词模型校准：
  在 CJK bigram-OR 模型下这些 query 会合法命中（v5 引擎实测 20/20）——那是**模型信号**，不是语料缺陷。
- **L3 的 `category` 词表是本库自己的**（`photos`/`audio`/`fonts`/`vector`/`animation`/`3d`/`video`），不是引擎原生的
  `svg`/`images`/`animations`/`videos`——`--category svg` 会直接报错。
- **L3 的 ref 用 sha256 或 path**，不是 metadata 里的 `asset` 名。
- **`.aeignore` 必须留在 `L3_media/`**，否则 metadata/annotations 会被当成资产扫进去。

## 许可

- **本仓库脚本**：由维护者决定（建议 MIT）——若存在 `LICENSE` 以其为准。
- **语料数据**：按来源，见 [`DATA_LICENSES.md`](DATA_LICENSES.md)。qrels / slots / tasks **仅用于评测**，不得用于训练；最终数字用 `holdout`。
