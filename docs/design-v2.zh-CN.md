---
title: "语料库 v2 设计草案：从文本基准到多模态素材基准"
status: 已实施 → 见 README.md（v2.0, 2026-12-28；本节为设计原案）
date: 2026-12-28
inputs:
  - ~/Downloads/round-22-external-review-assessment.md（对 11-asset-engine-评审与改进建议.md 的复核）
  - ~/Downloads/benchmark-corpus-assessment.md（对 v1 语料库的适用性评估）
---

# 语料库 v2 设计草案（多模态重建）

> 状态：**只是想法，还没开工**。v1 语料库（本文所在目录）未做任何改动。
> 本文写清四件事：① 反馈里对语料库的要求；② v1 缺什么；③ v2 怎么建（分层 / 来源 / 标注 / 指标）；④ 开工前需要你拍板的决策。

---

## 0. 一页摘要

**反馈给出的最重要一句**：v1 只覆盖了引擎的一半——它适合做「文本检索基准」（L1/L2 立刻可用，还当场暴露了 0 行误判、CJK 延迟、AND 语义三个引擎问题），但**素材/媒体面完全空白**：0 图 / 0 音频 / 0 视频 / 0 tag / 0 rights / 0 curated，于是 `--media` `--hero` `--curated` `--subject` `--publishable` `sheet` `preview` `--diverse` `dims/orient` `checkout --credits` `works` `session journal` 全部测不到——**而这些正是八轮一线反馈和两轮复审里真正出问题的地方**。另外几条实操缺陷：zh-mini 正文只有 6.7 M 字符（复现不了真实库 1.449 亿字符的延迟悬崖，延迟要用 T2Retrieval 118k 篇 / 1.036 亿字符）；预置 `assetroot/miracl-zh-mini` 只物化了 3,000 篇（不可用于复现 baseline）；COCO-CN 只有标注没有图像；docid 需 `unquote` 且要映射 **全部 locations**；BEIR 查询要拼 `title + " " + text`；C-MTEB 许可未标注不能进公开子集。

**v2 目标**：一个**五层 + 任务级**的多模态素材基准，公开可复现、许可分层、带任务标注：

| 层 | 内容 | 现状 | v2 动作 |
|---|---|---|---|
| **L0** 格式微夹具 | 引擎 `formats.py` 覆盖的每个 kind/subtype + 畸形/边角文件 | 无 | **新造**（合成，~10 MB，CI 直接跑） |
| **L1** 文本检索 | 7 个 TSV 数据集 + qrels + 参照基线 | v1 已有 | 修补：全量物化、BEIR/NL 两种 query、holdout、expect-hit/miss、docid 映射 |
| **L2** 规模/延迟 | T2Retrieval 118k / 1.036 亿字符 + 命中数阶梯 | 有数据无用法规格 | 加规模阶梯 + 两段式计时协议 + 高频词查询集 |
| **L3** 媒体资产 | 图片/矢量/动画/视频/音频/字体/3D + rights/tags/works/近重复 + slot 标注 | **完全没有** | **主工程**：~500–700 资产，公开 CC0/CC-BY + local-only rights 样本 |
| **L4** 契约/任务 | 不变量矩阵 + agent 任务表 + 验收断言 | 引擎自带测试 | 把语料侧任务脚本 `eval/run_tasks.py` 补上 |

**v2 的六条关键动作**：① L3 用博物馆/馆藏（Met、AIC、Cleveland、Smithsonian、Wikimedia Commons）+ HF 多模态（COCO 图+COCO-CN 中文标注、FSD50K、Objaverse、字体）搭公开语料；② 用**来源元数据自动生成 slot 标注**（entity/motif/style/era/medium）+ 小样本人工校；③ 近重复真值（同图变体 vs 同题异图）用受控派生构造；④ rights 样本要覆盖 CC0/CC-BY/CC-BY-SA/CC-BY-NC/In Copyright/unknown 六档，前四档 public、后两档 local-only；⑤ 任务表 15–20 条覆盖 slot 命中、sheet 转化、rights 完整率、0 行误判、diverse 折叠、credits、session、quarantine、works；⑥ 把评测 harness（`eval/run_ae.py`、`eval/run_tasks.py`）和语料一起冻版。

**体积**：L3 公开部分 ~ 0.4–0.8 GB，加上 local-only 与派生 ~ 1.0–1.5 GB；**总盘 ≤ 1.5 GB**（现在 v1 的 0.98 GB 保留）。

---

## 1. 反馈 → 语料库 v2 的需求对应

| 反馈原话/要点 | 出处 | 对 v2 的要求 |
|---|---|---|
| 「全语料 0 张图 / 0 个音频视频，tags=0、rights=0、curated=0% → `--media/--hero/--curated/--subject/--publishable`、`sheet`/`preview`、`--diverse`、`--orient`/dims、`checkout --credits`、`works`、`session journal` 全部无法评测」 | 语料库评估 §0 / §4 | **必须新建 L3 媒体层**，且要覆盖每一个被点名的 surface（见 §7.1 矩阵） |
| 「素材层基准必须另建：从作者 `assets_lib` 抽 200–500 个 photo/plate/svg + 人工 slot 标注 + rights」 | 语料库评估 §0 | 两条腿：**公开替身**（博物馆/Commons，可复现）+ **本地抽样脚本** `tools/l3_from_local.py`（作者本机跑私有库） |
| 「zh-mini 正文 6.7 M 字符，复现不了 1.449 亿字符的延迟悬崖；延迟基准改用 T2Retrieval（118,605 篇 / 1.036 亿字符）」 | 语料库评估 §0 / §4-3 | L2 用 T2Retrieval 全量物化；zh/ja-mini 只做**命中数维度**；分两段计时（成员判定 vs 打分） |
| 「`assetroot/miracl-zh-mini` 只物化 3,000 篇 → 复现不了 baseline；必须全量物化（实测 4.9 s）」 | 语料库评估 §4-4 | **删掉半成品 assetroot**；给全量物化脚本 + 全量物化产物（或一键生成）；assetroot 由 harness 现算 |
| 「docid 需 `unquote(basename)`（`1182414%231.md` → `1182414#1`）；sha256 去重后 40 个 docid 只能通过非主 location 命中，harness 必须映射**全部 locations**」 | 语料库评估 §4-8 / §5-5 | 交付 `docid_map.tsv`（docid → filename → 全部 locations）；harness 按 asset_id 聚合全部 location |
| 「BEIR 官方做法 `title + " " + text`，本库 queries.tsv 只留 text」 | 语料库评估 §4-8 | 每个数据集给 `queries.tsv`（text）与 `queries_beir.tsv`（title+text）；再加 `queries_kw.tsv` / `queries_nl.tsv` 供 query 模型对比 |
| 「0 行误判：有正例却 0 行（nfcorpus 49.5% / zh-mini 100%）；0 行 hint 误报 'corpus lacks'」 | 语料库评估 §5-1、§5-2 | 每个数据集补 **`expect_hit.tsv` / `expect_miss.tsv`**（前者=有正例的 query，后者=**构造的确实不在库**的 query），并单列 **0 行误判率** 指标 |
| 「CJK 延迟悬崖主因是逐候选相关子查询 bm25，不是 LIKE 全扫；先修打分路径再上 bigram 索引」 | 语料库评估 §5-3 + 评审复核 §2 | L2 的测量协议要能分别报「成员判定」「排序」「总」三段耗时；并给**高频词阶梯**（命中 1 / 10 / 100 / 1000 / 10000 / 30k） |
| 「公开子集只放 `miracl-zh-mini`(Apache-2.0) + `beir-scifact`(CC-BY-SA)；C-MTEB 本地（HF 未标注许可）」 | 语料库评估 §4-6 | 每个数据集加 `dataset.json`：`license / redistributable / public_ok / source / note`，并生成 `PUBLIC_SUBSET.md` 清单 |
| 「qrels 只能用于评测，一半 query 留 holdout」 | 语料库评估 §4-7 | 统一 holdout 划分（按 qid 哈希，确定性）：`qrels_dev.tsv` / `qrels_holdout.tsv`，README 写明只用 dev 调参 |
| 「路径漂移：README 写 /Volumes/external-Gao/语料库，实际在 ~/Downloads」 | 语料库评估 §抬头 | 全文**只用相对路径** + `$CORPUS` 约定；manifest 不写绝对路径；`tools/verify.py` 自检 |
| 评审复核/外审的：**定位决策**（素材库 vs 全文引擎）、**任务级指标**（slot 命中率 / sheet 转化率 / 0 行误判率 / rights 完整率）、**慢查询护栏**、**score_parts** | 评审复核 §0/§4/§6 | L3 slot 标注 + 任务表 + 指标定义直接对齐这四项；每个指标在 §7.6 给出公式与目标值 |

---

## 2. v2 设计原则

1. **多模态优先**：每一层都要有非文本成分；L3 是主体，L1/L2 降为「检索 + 性能」两件工具。
2. **可复现、可校验**：`manifest.json`（全量 sha256）+ `_fetch_log.jsonl`（URL / sha256 / bytes / 时间）+ `tools/verify.py`；路径一律相对。
3. **许可分层**：每个资产打 `license_class`（`public` / `attribution` / `sharealike` / `nc` / `incopyright` / `unknown`）与 `redistributable`；**公开子集只能用 public/attribution/sharealike**，nc/incopyright/unknown 只进 local-only（并保留在一个独立目录，`.gitignore` 式隔离）。
4. **真值自动优先**：slot 的 qrels 从来源元数据（era/medium/culture/classification/depicts）自动派生；人工只抽检 20–30% 校验；实拍/人工标注与自动标注分文件（`*.auto.*` / `*.manual.*`）。
5. **冻结版本**：`v2.0` 一次冻版；文件只增不改；改就升 `v2.1` + `CHANGES.md`。
6. **评测与语料解耦**：harness 放 `tools/`，输出 TREC run + JSON，不问语料库要「答案」。
7. **小样本可 CI**：L0 合成夹具 ~10 MB、L3-mini（~60 资产）~30 MB，可在引擎 CI 里当 smoke；全量 1–1.5 GB。

---

## 3. v2 目录结构（提案）

```
语料库/
├── README.md / CHANGES.md / LICENSES.md / PUBLIC_SUBSET.md
├── manifest.json                     # 全量 sha256 + 数据集元数据 + fetch log
├── tools/
│   ├── hf_mirror_fetch.py            # （保留）HF 镜像下载、绕过代理、LFS sha256 校验
│   ├── verify.py                     # （新）manifest 校验 + 目录不变量检查
│   ├── eval_retrieval.py             # （保留）参照基线 BM25
│   ├── eval_ae.py                    # （新）asset-engine 评测 harness（检索指标 + 0 行率 + 延迟）
│   ├── eval_tasks.py                 # （新）任务级验收（15–20 条任务）
│   ├── make_slot_qrels.py            # （新）从元数据自动生成 slot + qrels
│   ├── make_derivatives.py           # （新）近重复 / 硬负例 / hash 命名缓存 / 损坏文件的确定性生成
│   ├── make_l0.py                    # （新）L0 全格式合成夹具（+ 畸形输入）
│   ├── fetch_met.py / fetch_aic.py / fetch_cma.py / fetch_commons.py / fetch_smithsonian.py
│   ├── fetch_hf_media.py             # （新）COCO 图（merve/coco）、FSD50K、Objaverse、字体 等（走 mirror）
│   ├── materialize_docs.py           # （保留+修）全量物化、docid 映射
│   └── l3_from_local.py              # （新）作者私有 assets_lib 抽样脚本（本机跑）
├── datasets/                         # L1 文本检索（v1 原样，加 dataset.json / queries_beir / holdout）
├── L0_formats/                       # 合成夹具（小，进 CI）
├── L2_scale/                         # T2Retrieval 物化 + 规模阶梯 + 高频词查询集
├── L3_media/                         # 媒体资产（主工程）
│   ├── assets_public/                # 公开子集（CC0 / CC-BY / CC-BY-SA / PD）按 kind 分子目录
│   ├── assets_localonly/             # NC / In Copyright / unknown（不进公开包）
│   ├── assets_derived/               # 派生：near-dup 变体、hash 命名缓存、损坏/截断文件
│   ├── metadata/
│   │   ├── assets.jsonl              # 每个资产一行（§7.3 schema）
│   │   ├── tags.jsonl                # 命名空间标签 subject:/style:/era:/medium:/place:
│   │   ├── rights.jsonl              # license/SPDX/url/attribution/credit/publishable
│   │   ├── works.jsonl               # 作品 → 部件（多联画、画册图版、书章）
│   │   ├── relations.jsonl           # duplicate-of / derived-from / version-supersede
│   │   └── collections.jsonl         # 可选集合
│   ├── annotations/
│   │   ├── slots.jsonl               # 需求表（need + constraints）§7.4
│   │   ├── slots.qrels.tsv           # slot_id → asset → 0/1/2（自动派生 + 人工抽检）
│   │   ├── near_dup_groups.tsv       # 近重复真值（该折的）
│   │   ├── hard_negatives.tsv        # 不应折的（同题异图/同作品异页）
│   │   └── tasks.jsonl               # 任务级任务表 §7.5
│   └── eval/
│       ├── run_ae_l3.py              # 用 asset-engine 在 L3 上跑，产出全部指标
│       └── README.md                 # 指标公式 + 目标值 + “修复前数字”
├── baseline/                         # L1 参照基线（v1 已有）
└── tests/                            # 语料级自检（verify / doc links / schema）
```

---

## 4. L0：全格式 + 畸形输入微夹具（合成，~10 MB，CI 用）

目标：在不依赖版权素材的前提下，把 `formats.py` 注册表里的 **kind/subtype/ext** 全走一遍，并提前喂进畸形输入（评审复核 P1-4 要的 fuzz 网，语料侧提供输入样本）。

| 类别 | 合成样本（各 1–3 个） |
|---|---|
| raster | png（RGBA/灰度/调色板）、jpg（progressive、EXIF 旋转）、webp、tif（多页）、bmp、gif（静态 + 动图） |
| vector | svg（带 viewBox / 无 viewBox / 带 `<script>` / 损坏） |
| video | mp4（h264、带 moov / 截断 moov）、webm/ogv（如引擎注册） |
| audio | wav、flac、ogg、mp3（ID3v2 / 无 tag）、midi |
| font | ttf、otf、woff、woff2 |
| 3d | glb（最小有效 glb + 截断 glb） |
| code/doc/data | .py .md .ipynb .json .csv .txt .html（含 markup 标签）、.zip |
| 病理 | 0 字节文件、截断文件、扩展名与内容不符（PNG 内容存成 .jpg）、10 MB 随机字节、非法 UTF-8、无权限文件、超长文件名（255 字节）、CJK/空格/引号/emoji 文件名、深路径（>10 层）、硬链接重复、同内容异名、符号链接 |

每个样本带 `expectations.json`（期望 kind/category/subtype/mime/width/height/duration，或 `expect_error`）。  
验收：`ae scan` 不崩、不 OOM；`formats`/`extract` 的结果与 expectations 一致；损坏文件进 `status` 可解释路径。

---

## 5. L1：文本检索层（保留 + 六项修补）

**保留**：`datasets/*` 的 7 个 TSV 数据集 + `baseline/*`（TREC run + metrics）+ `tools/eval_retrieval.py`。

**修补清单**

1. **删掉半成品 assetroot**（`assetroot/miracl-zh-mini` 只有 3,000 篇），改为：
   - `eval_ae.py` 自己调用 `materialize_docs.py --full` 生成 / 或使用全新全量产物；
   - `assetroot/` 只保留**完整**的 `beir-nfcorpus`（3,633 篇）作示例，并在 README 注明「assetroot 只是示例，评测以 harness 现场物化为准」。
2. **query 变体**（每集 3 个文件）：
   - `queries.tsv`（原样，text）
   - `queries_beir.tsv`（`title + " " + text`，对齐 BEIR 官方）
   - `queries_nl.tsv`（中文自然语言问句，= topics 原文）与 `queries_kw.tsv`（关键词版，用 BM25 分词/停用词抽取 3–5 个关键词）—— 用来分别测「AND 语义打死自然问句」与「关键词查询」
3. **holdout**：按 `sha1(qid) mod 10 < 3 → dev`，其余 → `test`；`qrels_dev.tsv` / `qrels_holdout.tsv` 与 `qids_dev.tsv` / `qids_holdout.tsv`；README 写明**只用 dev 调参**。
4. **expect_hit / expect_miss**：
   - `expect_hit.tsv` = 每个数据集里「有正例」的 query（qrels 里 score>0 的 qid）。
   - `expect_miss.tsv` = **确定不在库**的 query：从 topics 里挑实词，替换为同域但库里不存在的实体（例如 MIRACL zh: `二战是什么时候开始的？` → `XX战争是什么时候开始的？` 这类人工造 20 条），并人工确认 corpus 里 0 命中（grep 全文）；每条带 `how_constructed` 说明。
   - 目的：把「有正例却 0 行」与「真没有却说 fetch」分开量化。
5. **docid 映射**：`docid_map.tsv`（`docid \t filename \t all_locations`），`filename` 用 `unquote` 后的文件名；`materialize_docs.py` 生成时同步输出；评测 harness 必须把同 sha256 的多个 location 归并到同一个 asset 的结果里（否则 recall 被系统性压低——nfcorpus 有 40 篇重复）。
6. **许可/元数据**：每个数据集目录加 `dataset.json`：

```json
{"name":"miracl-zh-mini","source":["miracl/miracl","miracl/miracl-corpus"],
 "license":"Apache-2.0","license_class":"public","redistributable":true,
 "public_ok":true,"holdout_rule":"sha1(qid) mod 10 < 3 -> dev",
 "queries":{"plain":"queries.tsv","beir":null},
 "notes":"mini 语料为 3,786 判定文档 + 50,000 随机干扰（seed 20261227）"}
```

---

## 6. L2：规模与延迟层（用现有 T2Retrieval，只加规格）

**数据**：`datasets/cmteb-t2retrieval`（118,605 docs / 1.036 亿字符，平均 874 字符）。不需要新下载。

**新增**

1. **物化与规模阶梯**：`L2_scale/` 下按 `--limit` 生成 10k / 30k / 60k / 118k 四档文档树（说明：只取前 N 篇，qrels 同步过滤）；记每个阶梯的 `assets` / `locations` / `texts.body` 字符数 / `scan` 秒数 / DB 大小（把「语料规模」列成变量）。
2. **高频词查询集**：`L2_scale/queries_hot.tsv`，覆盖命中数阶梯（1 / 10 / 100 / 1k / 10k / 30k+），中文（数学、几何、椭圆、中国、日本、经济、玫瑰窗 …）+ 拉丁对照组（figure、the、theory …）。每条并记 `expected_hit_rows`（在完整 corpus 上 `SELECT count(*)` 的 LIKE 真值，由脚本算一次冻结）。
3. **计时协议**（对齐反馈 §4-5 的「两段计时」）：
   - `t_member`：成员判定（候选集大小、是否切到 LIKE）；
   - `t_rank`：打分/排序；
   - `t_total`；
   - 报 `--limit 3` 与 `--limit 200` 的耗时差（要求「与 limit 无关」这一 fact 被显式测出，而不是作为假设）；
   - 分别对 `--media`、`--kind doc`、无条件三种路径计时。
4. **慢查询护栏的测试用例**：给 `ae search` 的 `--max-ms` / slow hint 用：一条「应在 1 s 内出 hint」的查询 + 期望 hint 文本片段（`LIKE 全扫`、`body N 字符`）。
5. **修复前后的基线数字**：把反馈里的数字记录下来（`B0`）：真实库 数学 20.2s / 几何 14.4s / 椭圆 4.5s；zh-mini 中国 7.0s / 日本 1.9s；拉丁 0.1–0.2s。v2 的 `L2_scale/README.md` 作为**验收目标**：数学/几何/椭圆 → < 1 s（先修打分路径），再 < 0.5 s（body bigram 后）。

---

## 7. L3：媒体资产层（核心，全部新造）

### 7.1 需要覆盖的引擎 surface（设计矩阵）

| 引擎功能 | 需要的语料属性 | 谁提供（§7.2 来源） |
|---|---|---|
| `kind`/`category`/`subtype` 分类 | raster photo / plate(扫描图版) / svg / gif / video / audio / font / 3d / doc | Met、AIC、Commons、FSD50K、字体、Objaverse、L1 doc |
| `--media` / `--hero` / hero ×2 prior | 真照片 vs 书里的图版/线稿/扫描页；hash 命名缓存噪声 | Commons 照片、Met（物/馆藏照）、书页扫描（Commons 的 book page/plate）、合成的 hash 命名缓存 |
| `--curated` / `--subject` / 标签命名空间 | 一部分资产有 `subject:/style:/era:/medium:/place:` 标签、描述、评分；一部分全无 | 元数据自动生成 tags；空白对照组（hash-named caches, 无 tag 的 Commons 文件） |
| `--publishable` / rights / `report rights` / `checkout --require-rights` | 六档许可：CC0/PD、CC-BY、CC-BY-SA、CC-BY-NC、In Copyright、unknown(null) | Met/AIC/Cleveland/Commons（前 4 档）、Europeana/LoC/Commons 的 In Copyright、手工留 unknown |
| `--eras/--medium`（R21 新 facets） | era（date）、medium（technique/material）字段 | Met `objectDate`、AIC `date_display`、Cleveland `creation_date`、Commons `DateTimeOriginal` |
| `sheet` / `preview` / `checkout --credits` | 有 credit/artist/license；文件名/标题有 CJK | 全部；credits 用 `author` + `license` + `source_url` 生成 |
| `--diverse` / dHash / 近重复 | ground truth：真近重复组 vs 硬负例 | `make_derivatives.py`（同图 5 种变体）+ 同题异图/同作品异页（见 §7.4） |
| `--orient` / dims 过滤 | 竖/横/方、宽高阈值附近 | 图像尺寸各异（Met small 与 large 混用） |
| `works` / `work_parts` | 多联画、画册/系列、书+图版 | Commons 类别（如 stained glass 窗的多面板）、AIC 系列、Met portfolio |
| `relations`（duplicate-of / derived-from / version-supersede） | 同图多路径（硬链接、副本）、派生链、新旧版本 | `make_derivatives.py` 建 derived-from；同 sha256 副本 / 硬链接 / 改名 |
| `optimize` / quarantine / `lifecycle` | 批量导出/缓存样子的资产（hash 命名、`out/`、`partial_movie_files/`、`media/videos/`） | 合成缓存目录 + Commons 的 `File:` 批量下载命名 |
| `session` journal / `import` / `get` | 任务表（§7.5）驱动 | — |
| 去重 / `locations` | 40 个「同 sha256 不同路径」的副本 + 硬链接 + 改名 | `make_derivatives.py` |
| 时长/尺寸提取 | 音频/视频 1s–60s 混合；不同码率 | FSD50K、Commons OGG/WebM |
| 畸形/不可读 | 0 字节、截断图、损坏 mp4、错扩展名 | L0 复用 + L3 里放 2–3 个 |

### 7.2 来源与配额（公开 + local-only）

> **总原则**：每个来源都是「元数据 → 自动 qrels」的一手来源。图片走小型号（Met `primaryImageSmall` ~ 50–150 KB；AIC `843,` IIIF ~ 50–150 KB；Cleveland 用 web 尺寸）；体积控制 ≤ 1.5 GB。
> 非 HF 源（博物馆 API / Commons）直连（关代理）；HF 上的（COCO 图、FSD50K、Objaverse）走 `hf-mirror.com` + 绕过代理，和 v1 同一套 `hf_mirror_fetch.py`。

| 来源 | 通路 | 许可 | 给什么 | 取样 | 估计大小 | 状态 |
|---|---|---|---|---|---|---|
| **The Met Open Access API**（`collectionapi.metmuseum.org`） | 直连 API | CC0（`isPublicDomain=true`） | `objectDate/medium/culture/classification/department/artistDisplayName/creditLine/primaryImageSmall` | 100–140 件（覆盖 12 个 department；epoch 从古到 19 世纪） | 15–25 MB | 需先连通性探测 |
| **Art Institute of Chicago API** | 直连 API | CC0（`is_public_domain`） | `date_display/place_of_origin/medium_display/classification_title/style_title/subject_titles?/artist_display` | 50–70 件 | 10–15 MB | 同上 |
| **Cleveland Museum of Art API** | 直连 API | CC0（`share_license_status`） | `creation_date/culture/technique/type/measurements` | 40–60 件 | 8–12 MB | 同上 |
| **Smithsonian Open Access API**（`api.si.edu`，需免费 key） | 直连 API | CC0 | 图片 + **少量 3D `.glb`** + `date/name/topic` | 20（含 6 个 3D） | 60–100 MB | 需 key，可选 |
| **Wikimedia Commons API** | 直连 API | **逐文件**（CC0/CC-BY/CC-BY-SA/PD/In Copyright/unknown） | `extmetadata`（LicenseShortName/Artist/Credit/UsageTerms）+ **SDC `depicts`** + 格式极杂 | 120–160：照片 70、SVG 20、GIF 8、音频 10（ogg/flac）、视频 4（webm/ogv）、MIDI 4、PDF 4 | 80–150 MB | 需按类目挑（Rose windows/Gothic architecture/Illuminated manuscripts/University/…，贴合作者主题） |
| **COCO 图**（`merve/coco`，走 mirror，可单张 resolve）+ **COCO-CN**（已有） | HF mirror | 图：Flickr 逐图 CC（多数 CC-BY）；标注：MIT | 中文描述 + 中文标签 + 真实照片（含重复/近似场景） | 120–150 张 | 10–20 MB | 图是 CC-BY 混合 → 进 public? 见 §12 决策 |
| **PD12M**（`Spawning/PD12M`，mirror） | HF mirror | **CDLA-Permissive-2.0**（公共领域图） | 12M 公共领域图 + 标题/描述/URL | 80–100 张（注意：图像在 11 GB 级 tar 里——可能只用其 metadata + 不取图，或用可单文件下载的镜像） | 0–20 MB | 重；列为可选 |
| **FSD50K**（`Fhrozen/FSD50k`，mirror，可单 wav 下载） | HF mirror | **CC-BY 4.0** | 音频 + 200 类标签 | 30–40 clips | 15–30 MB | ✓ |
| **Objaverse**（`allenai/objaverse`，mirror，可单 glb） | HF mirror | **ODC-By** | 3D .glb + 元数据 | 6–10 个 | 20–50 MB | ✓ |
| **Google Fonts**（GitHub `google/fonts`，非 HF） | 直连 | **OFL / Apache-2.0** | 字体家族 + license | 25–30 家族 | 5–10 MB | 可选（HF 无官方字体集） |
| **Europeana / Library of Congress / DPLA** | 直连 API（Europeana 需 key） | 标准化 rights 文本（含 **In Copyright / Orphan / Unknown**） | 缩略图 + rights 字段 | 20–30 条（放 local-only） | 5–10 MB | 可选，若有 key |
| **FMA**（`mdeff/fma`，GitHub） | 直连 | **逐曲 CC**（含 NC） | 音频 + 逐曲许可/时长/流派 | 10–15 首 | 30–60 MB | 可选 |
| **合成/派生** | `make_derivatives.py` | 自有 | 近重复变体、硬负例、hash 命名缓存、损坏文件、硬链接副本、改名副本 | 150–250 文件 | 30–60 MB | ✓ 必做 |

**配额小结（默认方案，不含可选）**：Met 120 + AIC 60 + CMA 50 + Commons 140 + COCO 130 + FSD50K 35 + Objaverse 8 + 字体 25 + 派生 200 ≈ **≈ 770 个资产 / 约 0.5–0.7 GB**；加可选在 1.0–1.3 GB。

### 7.3 元数据 schema（每文件 JSONL）

`assets.jsonl`（每个资产 1 行，一行 ≈ 20 字段）：

```json
{"asset":"met-436535","file":"assets_public/photo/met-436535.jpg","source":"met",
 "source_id":"436535","source_url":"https://www.metmuseum.org/art/collection/search/436535",
 "sha256":"…","bytes":123456,"kind":"photo","category":"photos","subtype":"raster",
 "width":1024,"height":768,"duration_ms":null,"title":"…","date_text":"ca. 1500",
 "era":"1500s","culture":"French","medium":"stained glass","classification":"Stained Glass",
 "creator":"…","license":"CC0","license_url":"https://creativecommons.org/publicdomain/zero/1.0/",
 "license_class":"public","attribution_required":false,"credit_line":"The Met …",
 "publishable":true,"redistributable":true,"split":"public",
 "tags":["subject:rose window","style:gothic","era:1500s","medium:stained glass","place:France"],
 "notes":"…"}
```

- `tags.jsonl`：`{"asset","name","namespace","source":"auto|manual"}` —— 供 `tag`/`--subject` 测试；
- `rights.jsonl`：`{"asset","license","license_class","attribution_required","credit_line","author","source_url"}`；
- `works.jsonl`：`{"work_id","title","kind","parts":[{"asset","role","position"}]}`（多联画/图版集/书章）；
- `relations.jsonl`：`{"src","dst","type","note"}`（`duplicate-of` / `derived-from` / `version-supersede`）；
- `collections.jsonl`：可选主题集合（如「Gothic」「University」「Manuscripts」）。
- **`split` 字段**：`public` / `local`（NC/In Copyright/unknown 用 `local`），harness 可按 `--split` 分别跑。

### 7.4 slot 标注（需求表）——自动 qrels 的做法

**slot 记录格式**（`annotations/slots.jsonl`）：

```json
{"slot_id":"s0042",
 "need":{"entity":"rose window","style":"gothic","medium":"stained glass","place":"France","era":"1200s"},
 "constraints":{"publishable":true,"min_width":600,"kind":"photo"},
 "qrels":{"met-437982":2,"commons-File:Rose_window_…jpg":1,"commons-File:…jpg":0},
 "source":"auto","reviewed":false}
```

**自动生成规则**（`make_slot_qrels.py`）：
1. 从 `assets.jsonl` 中挑 4–6 个字段组合（`entity/motif` 取 `classification` 或 `depicts`；`style` 取 AIC `style_title` / Met `period` / 自定映射；`era` 取 decade；`medium`、`place`、`kind`）；
2. **只保留在库中至少有 3 个候选的组合**（避免“0 行”恰好来自语料没有）；
3. 打分为 **2 分**（全部 `need` 字段精确匹配 + `constraints` 满足）/ **1 分**（主字段匹配、次级字段相近）/ **0 分**（只匹配 1 个字段或随机取负例，每 slot 取 3–8 个负例）；
4. **硬负例**：同 motif 不同 entity（如「rose window」vs「wheel window」）；同 entity 但 `publishable=false`（专门测 `--publishable` 的过滤对不对）；同 entity 不同 era/medium（测 `--era/--medium` 是否生效）；同图不同尺寸变体（测去重/`--diverse`）。
5. 生成 ~60–100 个 slot；**人工抽检 20 个**（把 `reviewed=true` 写回），并记录一致率。

**指标**（`annotations/` 与 `eval/` 的 README 定义）：

| 指标 | 公式（简述） | 目标 |
|---|---|---|
| **slot 命中率** | 对每个 slot：top-k（k=5/10）中 `qrels≥1` 且满足 `constraints` 的资产数 / k 或 /可用总数；报 mean ± 分位 | ≥ 0.6（v2 首测只报数字，不设死线） |
| **0 行误判率** | `expect_hit` 中返回 0 行的比例（L1） + `slots` 中返回 0 行的比例（L3） | < 5%（v1 是 49.5% / 100%） |
| **sheet 转化率** | 任务里给的 `sheet` 前 N（16）中有多少「可用」（`qrels≥1` 且 `publishable`）→ 进入后续 checkout 的比例 | 只报数值 |
| **rights 完整率** | checkout 出的资产里：`credits` 文件包含 license/attribution/source 的比例；公开子集应 100% | 公开子集 100% |
| **diverse 折叠正确率** | `near_dup_groups` 内的对 → 应折；`hard_negatives` → 不应折。precision / recall 各报 | 只是数字（反馈说 v1 默认 diverse 过度折叠） |
| **延迟** | L1/L2/L3 各自 p50/p95，L2 三段拆开 | 见 §6 |
| **works 命中** | 给定 work 标题，`ae works` 返回的 parts 数 = 真值 | 100% |

### 7.5 任务表（`annotations/tasks.jsonl`，15–20 条）

每条：`{task_id, prompt, kind, expect}`。`eval_tasks.py` 通过 CLI/MCP 执行并检查终止状态（文件、CREDITS、session、exit code），不是让 LLM 自由发挥。

| # | 任务（摘） | 测什么 | 验收 |
|---|---|---|---|
| T1 | 「找一张 CC0 的哥特式玫瑰窗照片，导出到 out/，写 CREDITS.md」 | slot 命中 + `--publishable`/`--license` + checkout credits | 导出文件存在、CREDITS 含 license/author/sha、无 NC |
| T2 | 「库里有 X 吗？有就给我 3 张，没有就说没有」 | **0 行误判**（expect_hit vs expect_miss 两组） | expect_hit 不许说没有；expect_miss 不许说没有 |
| T3 | 「把这个查询的结果做成联系表（sheet），我要 16 张」 | `sheet` + `--curated` + sheet 转化 | sheet 生成；前 16 有 ≥N 可用；不可用计分 |
| T4 | 「把 X 的相似图找出来，该合并的合并、相似但不同的别合并」 | `--diverse` / `near_dup_groups`/`hard_negatives` | 折叠判定与真值一致率 |
| T5 | 「导入 out/*.png（dry-run 先），放到 work/ 下，保留目录」 | `import --dry-run` / `--keep-tree` / 重复检测 | 报告行数/放置路径与 truth 同；重复资产不新增 |
| T6 | 「打开 session，记录 purpose='slot: rose window'，导入后关闭」 | session journal | `session gaps` 为空；事件有 purpose |
| T7 | 「清理批量缓存目录（quarantine，不要删除）」 | `optimize`/quarantine | 文件被移走未删除；`status`/`lifecycle` 正确 |
| T8 | 「把这本书的 12 张图版归到同一个 work」 | `works` / `work_parts` | parts 数=12；role 正确 |
| T9 | 「有哪些资产没法再分发？导出清单」 | rights / `report rights` / `publishable` | 清单 = truth（按 license_class） |
| T10 | 「给出所有横构图、宽≥1200 的 CC-BY 图」 | `--orient`/min_width/`--license` | 与 truth set 一致 |
| T11 | 「视频/音频/字体/3D 各挑一个，报时长/尺寸/文件名」 | `duration_ms`, `font`, `3d` kind | 元数据与 truth 同 |
| T12 | 「在 body 文档上搜一个中文高频词，限 3 条」 | L2 延迟 + slow hint | 有 hint 且返回正确 |
| T13 | 「同一条查询分别用 keywords 与问句跑，比较结果」 | `queries_kw` / `queries_nl` | 两者都非 0 行（修「AND 语义」后） |
| T14 | 「检查 DB 的 FTS 一致性」 | `db check-fts`（含 desc/body） | 0 漂移 |
| T15 | 「把某 work 设为 duplicate-of 另一张，并 version-supersede」 | `relate` / relations / `lifecycle` | 关系与转态正确；`gc` 不改错东西 |
| T16 | 「扫描两遍，报告 missing / updated / superseded」 | 增量扫描 | 数字 = truth |

`tasks.jsonl` 每条的 `expect` 是**声明式**的（要检查的路径集合/计数/文本片段），不是「让模型判断」。

### 7.6 与作者私有 `assets_lib` 的对接（可选）

- `tools/l3_from_local.py --lib <路径> --n 300 --out L3_local/`：按 kind 分层抽样（photo/plate/svg/…），读 `data/assets.db`（若同机）导出 tags/rating/rights 作 `<assets>.jsonl`，拷文件；输出格式与 §7.3 一致（`source:"local"`，`split:"local"`）。
- 用途：把 8 轮一线反馈里真实碰到的素材（书里的 figure、manim 缓存、hash 命名、同作品多裁切）做成**本地基准**，与公开 L3 合计。
- 这一步只能在你的机器上跑（本机读不到那个库）；v2 只提供脚本与 schema。

---

## 8. L4：契约 / 不变量 / fuzz（复用 + 补语料侧）

- **不变量清单**（语料侧能测的）：sha256 唯一 → locations N、硬链接合并；`scan` 只读；`quarantine` 不删；`checkout` 必写 CREDITS；`import` 幂等/去重；`works` 归属；`relations` 方向；`status`/`lifecycle` 转换；`gc` 不收集 live。
- **fuzz 输入**：来自 §4 L0 的畸形样本（6 类容器 × 5 类畸形），每类变成一条测试输入；语料侧提供 `L0_formats/expected_fuzz.json`（每个畸形文件的期望结果：`meta=None + reasons` / 恢复值 / 特定错误码）。
- **文档自检**：`tests/test_corpus_links.py`（markdown 链接、`docs/` 引用、`dataset.json` 字段完整）。

---

## 9. 评测 harness 规格（先定口径，再写码）

`tools/eval_ae.py`（对齐反馈 §7 的 `eval_ae.py` 思路，作为**唯一口径**）：

```
python3 tools/eval_ae.py --dataset miracl-zh-mini --split test \
  --db /tmp/ae_eval.db --out /tmp/eval_miracl-zh.json --run /tmp/eval_miracl-zh.run
```

- 步骤：`ae init --db` → `ae root add`（物化后 `docs/`）→ `ae scan --all` → 逐 qid `ae search --query … --limit 100 --json` → 汇总；
- **必须**：`unquote` docid；把同一 asset 的**全部 locations** 纳入结果映射（否则 recall 被压）；`queries_beir` / `queries_nl` / `queries_kw` 可选；
- 输出：`{nDCG@10, Recall@10, Recall@100, MRR@10, zero_row_rate(expect_hit), zero_row_wrong_corpus_claim, latency:{p50,p95,max}, queries_evaluated}` + TREC run 文件；
- L3 版 `eval_ae_l3.py` 另算：slot 命中率、rights 完整率、diverse 正确率、sheet 转化率（任务里）；
- **基线档案**：把反馈里的「修复前」数字写进 `L3_media/eval/README.md`（nfcorpus nDCG@10 0.1925 / zh-mini 0.0 vs FTS5-baseline 0.3091 / 0.4239；zh-mini 0 行率 100%），新数字与之对比。

---

## 10. 许可 / 公开子集 / 分发

- `PUBLIC_SUBSET.md`：列出可公开再分发的部分：
  - L1：`miracl-zh-mini`（Apache-2.0）+ `beir-scifact`（CC-BY-SA，注明 SA + 引用）；`beir-nfcorpus` 同 SA 可选；`cmteb-*` **不进公开子集**（HF 未标注许可）。
  - L0：自有合成，CC0。
  - L3：各来源按其许可（Met/AIC/Cleveland/Smithsonian CC0；Commons 逐文件：PD/CC0/CC-BY/CC-BY-SA 可，In Copyright/unknown 走 local-only；FSD50K CC-BY；Objaverse ODC-By；字体 OFL/Apache；COCO 图 CC-BY 混合 → 标 local-only 或逐张核对）。
- `LICENSES.md`：每个来源一行（许可 + 链接 + 署名要求 + 是否需 SA）。
- 明确 **qrels/slot 标注不得用于训练**（评测集）——写进 README。
- `manifest.json` 增加 `license_class` 与 `public` 布尔字段，`--public-only` 校验脚本。

---

## 11. 实施顺序（提案，尚未开工）+ 风险

| 步骤 | 内容 | 产出 | 估计 |
|---|---|---|---|
| P0 | 决策确认（§12）+ 连通性探测（Met/AIC/CMA/Commons/SI；关代理直连；失败则切 fallback） | 探测记录 | 0.5 h |
| P1 | L0 合成夹具 + `expected` | `L0_formats/` | 0.5 天 |
| P2 | L1 修补（queries 变体 / holdout / expect_hit|miss / docid_map / dataset.json；删半成品 assetroot） | `datasets/*` 更新 | 0.5 天 |
| P3 | L2 阶梯 + 高频词查询集 + 计时协议 + 基线档案 | `L2_scale/` | 0.5 天 |
| P4 | L3 抓取（Met/AIC/CMA → Commons → HF: COCO/FSD50K/Objaverse） | `L3_media/assets_*` | 1–1.5 天 |
| P5 | L3 元数据与 tags/rights/works/relations；派生集（near-dup/硬负/hash 缓存/损坏） | `L3_media/metadata/*` `assets_derived/*` | 0.5 天 |
| P6 | slot 自动生成 + 人工抽检 20 条 + `slots.qrels.tsv` | `annotations/slots.*` | 1 天（含复核） |
| P7 | 任务表 16 条 + `eval_ae.py`/`eval_ae_l3.py`/`eval_tasks.py` | `eval/*` | 0.5–1 天 |
| P8 | 跑一遍当前引擎，写「修复前」数字；manifest / verify / README / LICENSES / PUBLIC_SUBSET | 文档 + 数字 | 0.5 天 |
| **合计** | | | **4–5 天（agent）· ~0.4–0.8 GB 下载 · 盘占用 ≤ 1.5 GB** |

**风险**
1. 博物馆 API 直连可能慢/限流/需 key（Met/AIC/CMA 不需要 key，Smithsonian/Europeana 需要；Commons 不需）→ 探测后回退：只用 Commons + HF 多模态（COCO/FSD50K/Objaverse/PD12M 若可单文件）。
2. COCO/Flickr 图像许可逐图（大多数 CC-BY，少数 NC/无标注）→ 只取有 CC-BY 的；无法即时核对的进 local-only。
3. PD12M 图存 11 GB tar → 不用图，只用 metadata（或找可单文件访问的镜像）。
4. 下载耗时与代理：非 HF 源需确认是否允许直连；HF 源继续 `hf_mirror_fetch.py`（绕过代理）。
5. 标注质量：slot 的自动 qrels 依赖于来源元数据是否可靠（Met/AIC 的 era/medium 有噪音）→ 只生成「同字段 3+ 候选」的 slot，并人工抽检 20%。

---

## 12. 开工前需要你拍板的 6 件事

1. **非 HF 源能不能直连？**（Met / AIC / Cleveland / Commons 的 API 不走 mirror，需要关代理直连）——若不能，L3 只能做 HF 多模态（COCO/FSD50K/Objaverse/字体），「博物馆级 metadata/rights 多样性」就要打折。
2. **COCO/Flickr 图像（CC-BY 系混合）**：进**公开子集**，还是只入 **local-only**？（我建议 local-only 优先，或只取逐图核过许可的）
3. **要不要做 NC / In Copyright / unknown 的 rights 样本？**（我建议要，标注 `split: local`，否则 `--publishable` / `checkout --require-rights` 的失败路径测不到）
4. **私有 `assets_lib` 抽样**：要不要我做 `tools/l3_from_local.py`（你本机跑、300 张左右、§7.3 schema）？这本机访问不到你的库。
5. **体积与清理**：v1 现在 0.98 GB；L3 加 ~0.5–0.7 GB（public）+ 可选 ~0.3 GB（local/派生）→ 总 ~1.5 GB，是否 OK？要不要把 v1 的 `coco-cn-version1805v1.1.tar.gz`（15 MB）、原始 `*.parquet`（165 MB）之类冗余清掉？（我不建议清 parquet，它是上游原始证据）
6. **评测口径**：harness 以反馈里 `/tmp/ae_bench/eval_ae.py` 的输出字段为准、还是以 v1 的 `tools/eval_retrieval.py` 扩展？（两份可以合成一份：同一份 metrics JSON，只增字段不删）

---

## 13. v2.0 验收清单（完成时逐条打勾）

- [ ] `python3 tools/verify.py` → 0 个 sha256 mismatch、0 个 schema 缺失字段、0 个 doc link 悬空
- [ ] 每个数据集有 `dataset.json`（license / redistributable / public_ok / holdout_rule）
- [ ] L1：`queries.tsv` + `queries_beir.tsv` + `queries_kw.tsv` + `queries_nl.tsv` + `expect_hit.tsv` + `expect_miss.tsv` + `docid_map.tsv` + `qrels_dev/holdout.tsv`
- [ ] L2：4 档规模阶梯 + 高频词查询集 + 两段计时输出 + 「修复前」数字档案
- [ ] L3：≥ 500 个资产，覆盖 §7.1 矩阵每一行（给出「哪行 → 哪些资产」对照表）
- [ ] L3：六档许可都在；`split=public` 的资产 `license_class ∈ {public, attribution, sharealike}`
- [ ] L3：60+ slots（reviewed≥20）；`slots.qrels.tsv`；`near_dup_groups.tsv`/`hard_negatives.tsv`；16 条 tasks
- [ ] 用当前 engine 跑一遍 `eval_ae.py` / `eval_ae_l3.py` / `eval_tasks.py`，所有指标写入 README（含「修复前」对照）
- [ ] `LICENSES.md` / `PUBLIC_SUBSET.md` / 更新 `README.md`（明写「qrels 只评测」「holdout 只用 dev」「不写绝对路径」）
- [ ] 盘占用 ≤ 1.5 GB

---

## 14. 一句话

**v1 是「文本检索基准」，v2 要把它扩成「多模态素材基准」：用博物馆/Commons 的 CC0+逐文件许可元数据做 rights 与 era/medium 的骨架，用 COCO-CN/FSD50K/Objaverse/字体补多语言与多模态，用受控派生做近重复真值，用自动 slot + 16 条任务做任务级指标；L1/L2 保留并修补（全量物化、holdout、expect-hit/miss、T2Retrieval 延迟）。**
