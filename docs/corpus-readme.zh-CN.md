# 语料库 v2：多模态素材基准（asset-engine 用）

位置：`/Volumes/external-Gao/语料库`（**一切路径用相对路径**；在别的机器上把本目录当 `$CORPUS`）
版本：**v2.0**（2026-12-28）· 体积上限 **≤ 2.0 GB**（当前 ~0.96 GB）· 许可证详见 §8
来源：Hugging Face 走 **hf-mirror.com**（进程内绕过系统代理，LFS sha256 校验）；非 HF 源（Met / CMA / Wikimedia Commons / Google Fonts 原始文件 / Openverse）用 **curl** 直连（被墙的 CDN：Met 图片、Wikimedia 上传、Openverse 走本机代理 `127.0.0.1:7890`）。

> v1 只覆盖「文本检索」；v2 增加 **L0 全格式夹具 / L2 规模延迟 / L3 多模态素材层（627 assets：图/矢量/动图/音频/字体/3D + rights + tags + works + near-dup + slots + tasks）**，并修补 L1（全量物化、query 变体、holdout、expect_hit/miss、docid 映射）。设计来源：`V2-设计草案.md` 与两份外审反馈。

---

## 1. 目录结构

```
语料库/
├── README.md / V2-设计草案.md / manifest.json        ← manifest = 全量 sha256 + fetch log
├── tools/
│   ├── hf_mirror_fetch.py      HF 镜像下载（绕过代理 / LFS sha 校验 / 断点续传）
│   ├── parquet_to_tsv.py       parquet→TSV
│   ├── build_miracl_mini.py    MIRACL 迷你语料（判定 docs + 50k 随机干扰）
│   ├── miracl_mini_to_tsv.py   mini→TSV
│   ├── materialize_docs.py     TSV→文档树（asset-engine 用）
│   ├── eval_retrieval.py       SQLite FTS5(bigram) 参照基线 + nDCG/Recall/MRR
│   ├── eval_ae.py              ★ asset-engine 评测 harness（L1：指标+0行率+延迟；修 pre-fix 基准）
│   ├── eval_tasks.py           ★ L3 指标（slot/rights/credits/sheet/works/facets/orient）
│   ├── l1_patch.py             L1 修补（queries_beir/kw/nl、holdout、expect_*、docid_map、dataset.json）
│   ├── make_l0.py              L0 合成夹具生成器（+ expect_error）
│   ├── make_l2.py              L2 规模阶梯物化 + 高频词计时（queries/bench）
│   ├── l3_fetch.py             L3 抓取（met|cma|commons|openverse|coco|fsd50k|objaverse|fonts|synth_rights|derive|assemble）
│   ├── apply_l3.py             L3 → asset-engine DB（scan + adopt-manifest + era/medium + works + relations）
│   ├── make_slots_l3.py        L3 slot 需求表 + 自动 qrels（115 slots / 1532 qrels rows）
│   ├── make_manifest.py / verify.py   manifest 生成 / 自检
├── datasets/                   L1 文本检索（7 个数据集，见 §3）
├── baseline/                   L1 参照基线（run.gz + metrics json，7 个）
├── L1_eval/                    ★ asset-engine 在 L1 上的「修复前」评测数字（§5）
├── L0_formats/                 L0：105 个合成文件（1.5 MB）+ expectations.json
├── L2_scale/                   L2：queries_hot.tsv + bench_118605.json + README（§4）
├── L3_media/                   ★ L3 多模态素材层（154 MB，见 §6）
│   ├── assets_public/          photo·vector·animation·audio·video·font·3d（495 assets）
│   ├── assets_localonly/       nc / incopyright / unknown 权利样本（16 assets）
│   ├── assets_derived/         近重复变体 96 + hash 命名缓存 20 + 副本/硬链接
│   ├── metadata/               assets.jsonl tags.jsonl rights.jsonl works.jsonl relations.jsonl manifest_for_ae.jsonl
│   ├── annotations/            slots.jsonl slots.qrels.tsv near_dup_groups.tsv hard_negatives.tsv tasks.jsonl
│   ├── eval/                   评测口径 + 2026-12-28 数字（eval_tasks.json）
│   └── _raw/                   各来源原始行（可重跑 assemble）
├── L1_eval/  L2_scale/         （见上）
```

---

## 2. 一页速览：各层内容

| 层 | 是什么 | 规模 | 状态（2026-12-28 实测，asset-engine `main @ b56ce7f` R22 —— 引擎侧“修复前”基准；引擎已有 R23 body 索引未提交，复测后更新本表） |
|---|---|---|---|
| **L0** | `formats.py` 全 kind/subtype 合成夹具 + 畸形/边角 | 105 文件 / 1.5 MB | `expectations.json` 给出期望 kind/subtype/dims/duration/expect_error |
| **L1** | 文本检索 + qrels（中/日/英） | 7 数据集 / 419 MB | 见 §3；修 pre-fix 数字见 §5 |
| **L2** | T2Retrieval 118,605 篇 / 1.038 亿字符 | 脚本 + queries_hot.tsv + bench json | scan 90 s，DB 648 MB；高频词 2–34 s（见 §4） |
| **L3** | 多模态素材（图/矢量/动图/音频/字体/3D + rights） | **627 assets** / 154 MB | 115 slots、3 works、116 关系、near-dup GT；指标见 §7 |
| **L4** | 契约/invariants（复用引擎自带 tests + L0 fuzz 输入） | — | 语料侧提供输入 + `verify.py` |

---

## 3. L1：文本检索层（保留 + 修补）

| 数据集 | 来源（hf-mirror） | 许可（HF 卡） | docs / queries / qrels | public_ok |
|---|---|---|---:|---|
| `cmteb-t2retrieval` | `C-MTEB/T2Retrieval(-qrels)` | **未标注** ⚠ | 118,605 / 22,812 / 118,932 | ❌ local |
| `cmteb-duretrieval` | `C-MTEB/DuRetrieval(-qrels)` | 未标注 ⚠ | 100,001 / 2,000 / 9,839 | ❌ local |
| `cmteb-mmarco-retrieval` | `C-MTEB/MMarcoRetrieval(-qrels)` | 未标注 ⚠ | 106,813 / 6,980 / 7,437 | ❌ local |
| `beir-nfcorpus` | `BeIR/nfcorpus(-qrels)` | CC-BY-SA-4.0 | 3,633 / 3,237 / 12,334 | ✅（注 SA） |
| `beir-scifact` | `BeIR/scifact(-qrels)` | CC-BY-SA-4.0 | 5,183 / 1,109 / 339 | ✅（注 SA） |
| `miracl-zh-mini` | `miracl/miracl` + `miracl-corpus` | Apache-2.0 | 53,786 / 393 / 3,928 | ✅ |
| `miracl-ja-mini` | 同上 | Apache-2.0 | 58,066 / 860 / 8,354 | ✅ |

**每个数据集新增的文件**（来自 `tools/l1_patch.py`，`dataset.json` 记录机器可读版本）：

| 文件 | 含义 |
|---|---|
| `queries.tsv` | 原始 query（= `queries_nl.tsv`；判断问句型 query 用） |
| `queries_beir.tsv` | BEIR 官方口径 `title + " " + text`（无 title 的数据集同 queries.tsv） |
| `queries_kw.tsv` | 关键词版（CJK 2–4gram / latin 词，按正例命中度取前 3；启发式，作 query 模型对照） |
| `queries_nl.tsv` | = queries.tsv |
| `qrels_dev.tsv` · `qrels_holdout.tsv` · `qids_dev.txt` · `qids_holdout.txt` | 确定性划分：`sha1(qid)[:8] hex % 10 < 3 → dev`，其余 holdout。**只用 dev 调参** |
| `expect_hit.tsv` | 有正例的 qid 列表（0 行误判率的分子集合） |
| `expect_miss.tsv` | **严格负控**：20 条由“语料里不可能出现的文字/二元组”构成（Runic/Ogham/楔形/圣书体/Linear B/腓尼基… + 不可能的拉丁 bigram），**任何分词模型下都必须 0 行**（FTS 探针 / bigram MATCH / LIKE 全不命中）；`eval_ae.py --miss-file` 应指向它 |
| `expect_miss_nl.tsv` | **人类可读负控**：20 条荒诞 query，仅在 AND/整词模型下应为 0 行；CJK 走 bigram-OR 的引擎会命中常见 bigram（实测 v5 引擎 20/20 命中），其 0 行率是**模型信号**而非语料缺陷 |
| `docid_map.tsv` | `docid → filename（urllib.quote, +.md）→ quote(docid)`；**harness 必须 unquote basename 并把全部 locations 归并到同一 asset** |
| `dataset.json` | license / license_class / public_ok / redistributable / holdout_rule / counts / 文件清单 |

**已删**：v1 那个只物化 3,000 篇的 `assetroot/`（不可用于评测）。物化由 `eval_ae.py` 现场全量做（53,786 篇实测 4.9 s）。
**残留提醒**：`materialize_docs.py` 仍可单独用，但评测请用 `eval_ae.py`。

---

## 4. L2：规模与延迟层（T2Retrieval：118,605 篇 / 1.038 亿字符）

- `L2_scale/queries_hot.tsv`：18 条查询及**全语料命中数真值**（数学 1,465 · 几何 490 · 椭圆 488 · 中国 14,493 · 日本 2,351 · 经济 7,483 · 大学 6,045 · 历史 6,282 · 物理 1,825 · 算法 509 · figure 32 · theory 50 · time 546 · water 110 · rare-xyzzy-nohit 0 …）
- `tools/make_l2.py`：`queries` 生成表；`bench --tier N` 物化前 N 篇 → `ae init/root/scan` → 逐词计时（--limit 3）。
- **2026-12-28 实测（`L2_scale/bench_118605.json`，全量 118,605 篇）**：
  - 物化 13.2 s · `scan --all` **90.1 s** · DB **648 MB**
  - 搜索（`--limit 3`，未改引擎）：数学 **4.2 s** · 几何 2.2 s · 椭圆 2.3 s · 日本 12.1 s · 经济 **33.9 s** · 中国 **>300 s 超时**
  - → 复现了外审/复核的 CJK 悬崖；并且澄清了成因（以最终引擎改动为准：见复核报告 §2）。

---

## 5. L1 的「修复前」数字（`L1_eval/*.json`，dev 子集，asset-engine R22）

命令：`python3 tools/eval_ae.py --dataset datasets/<ds> --queries datasets/<ds>/<q>.tsv --qrels datasets/<ds>/qrels_dev.tsv --split dev --limit-queries N --miss-file datasets/<ds>/expect_miss.tsv`

| 数据集 / query 文件 | q | nDCG@10 | Recall@10 | MRR@10 | zero_row_rate | 0 行错说 "corpus lacks" | p95 延迟 | expect_miss 0 行率 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| beir-scifact / `queries_kw` | 40 | 0.6988 | 0.7958 | 0.6824 | 7.5% | 7.5% | 0.085 s | 100% |
| miracl-zh-mini / `queries_kw` | 30 | 0.2752 | 0.4861 | 0.2403 | 10.0% | 10.0% | 0.521 s | 100% |
| beir-nfcorpus / `queries_beir`（长问句） | 40 | 0.211 | 0.1101 | 0.3542 | **45.0%** | 45.0% | 0.077 s | 100% |

> nfcorpus 的长问句 45% 0 行 = AND 语义打死自然语言查询（对照：外部复核在 323 条全量上是 49.5%）。  
> 修复后验收：`zero_row_rate < 5%`、0 行 hint 不再误报 corpus lacks、CJK 命中延迟按 L2 表下降。

---

## 6. L3：多模态素材层（627 assets / 154 MB）

### 6.1 组成

| 来源 | 数量 | 许可 | 提供什么 | 备注 |
|---|---:|---|---|---|
| **Met Open Access** (`met-*`) | 56 | CC0 | 30 主题 × ≤2 件；era/medium/place/style/classification 全 | v1.1 search API；图片走代理 CDN |
| **Cleveland Museum of Art** (`cma-*`) | 60 | CC0 | 20 主题 × 3 件；culture/technique/type/date | 直连可用，快 |
| **Wikimedia Commons** (`commons-*`) | 201 | 逐文件 CC0/PD/CC-BY/CC-BY-SA | 169 照片 + 17 SVG + 14 GIF + 1 webm（另有 Category 抓的 8 个类目） | `extmetadata` 取 LicenseShortName/Artist/Credit；上传服务器走代理 |
| **COCO val2017 图** (`coco-*`) | 120 | Flickr 逐图（多数 CC-BY，未核） | 图 + **中文描述 + 中文标签**（来自 v1 的 COCO-CN） | 图经 hf-mirror `merve/coco`，标签 `subject:<中文>` |
| **FSD50K** (`fsd50k-*`) | 30 | CC-BY-4.0 | 音频 wav + 类目标签 | hf-mirror 单片下载 |
| **Objaverse** (`obj-*`) | 8 | ODC-By-1.0 | 3D `.glb` | hf-mirror |
| **Google Fonts** (`font-*`) | 20 | OFL / Apache | ttf + 许可 | raw.githubusercontent 直连（api.github 列表） |
| **Openverse** (`ov-*`) | 10 | **CC BY-NC / BY-NC-SA** | 图片 | **local-only**（NC） |
| **synthetic rights** | 6 | 标注为 nc/incopyright/unknown | 合成小图 | **local-only**，只为 rights 逻辑测试（非真实权利主张） |
| **derived** | 96 + 20 = 116 | 同原资产 | 24 张底图 ×4 变体（small/q60/crop5/gray）+ 20 个 hash 命名缓存 | 近重复 GT / hero-curated 噪声 |
| duplicates | 4 copy + 6 hardlink | — | 同 sha256 多 location / 硬链接合并（**硬链接在语料被拷贝后会退化为独立副本**，跑 `python3 tools/verify.py --repair` 重建） | 存在 `_raw/_derive_extra.json` |

**kind 分布**：photo 537 · audio 30 · font 20 · vector 17 · animation 14 · 3d 8 · video 1  
**license_class**：public 262 · attribution 194 · sharealike 155 · nc 12 · incopyright 2 · unknown 2  
**split**：public 611（CC0/CC-BY/CC-BY-SA/PD/OFL/ODC-By）· local 16（NC/In Copyright/unknown）

### 6.2 元数据（`L3_media/metadata/`）

- `assets.jsonl`：每资产一行（asset / file / source / source_id / source_url / sha256 / bytes / kind / category / subtype / width / height / title / creator / date_text / era / medium / classification / place / license / license_url / license_class / attribution_required / credit / publishable / redistributable / split / tags / styles / notes）
- `tags.jsonl`（命名空间：`subject:` `era:` `medium:` `place:` `style:` `tag:` `license_class:`）、`rights.jsonl`、`works.jsonl`（3 组 series：Stained glass & rose windows / Commons vector&photo / COCO-CN set，各 8 parts）、`relations.jsonl`（116 条 `variant-of`）
- `manifest_for_ae.jsonl`：可直接 `ae adopt-manifest`（sha256 → kind/category/rights/tags/title+description）
- `l3_stats.json`

### 6.3 怎么用（一键建库）

```sh
export AE_BIN=/path/to/asset-engine/.venv/bin/ae
python3 tools/apply_l3.py --db /tmp/ae_l3.db --ae $AE_BIN   # scan + adopt-manifest + era/medium + works + relations
# 然后（示例）：
$AE_BIN --db /tmp/ae_l3.db search --query "rose window" --publishable --limit 5
$AE_BIN --db /tmp/ae_l3.db search --kind audio --limit 3
$AE_BIN --db /tmp/ae_l3.db search --era "19th century" --limit 3
$AE_BIN --db /tmp/ae_l3.db facets --field license --json
$AE_BIN --db /tmp/ae_l3.db sheet --query "stained glass" --kind photo --limit 9 --out /tmp/sheet.jpg
$AE_BIN --db /tmp/ae_l3.db checkout <sha256 ...> --to /tmp/out --credits /tmp/CREDITS.md
python3 tools/eval_tasks.py --db /tmp/ae_l3.db --ae $AE_BIN   # L3 指标 → L3_media/eval/eval_tasks.json
```

> **ref 规则**：`ae` 的 ref 是 `asset_id | sha256 | path`，**不是**我们在 metadata 里的 `asset` 名（如 `met-436535`）；要用 sha256 或路径。
> `.aeignore` 已在 `L3_media/` 里排除 `metadata/ annotations/ _raw/ README.md *.jsonl *.json *.tsv`，否则这些元数据会被当成资产扫进库。

### 6.4 annotations

- **slots**（`slots.jsonl` 115 条，`slots.qrels.tsv` 1,532 行，`slots_summary.json`）：从 tags 自动生成 need（subject-only / subject+era / subject+medium / subject+place / subject+style / kind）；qrels：2=全匹配且 `publishable&split=public`，1=部分匹配，0=负例或匹配但违反 constraints（2 个 slot 带这类 constraint_violation，专测 `--publishable`）。20 条标注 reviewed。
- **near_dup_groups.tsv**：24 组（每组 1 原图 + 4 变体：small/q60/crop5/gray）→ 应折；**hard_negatives.tsv** 162 对（同 subject 不同资产）→ 不应折。
- **tasks.jsonl**：16 条任务（T01–T16），含期望断言与 measured_by 字段（slot 检索+版权、0 行误判正/负、sheet、diverse、checkout+credits、rights 清单、works、facets、orient、多模态 kind、CJK 长查询、L2 慢查询、增量扫描+重复、import dry-run、session journal）。
- **eval/**：口径与「2026-12-28 数字」（见 §7）。

---

## 7. L3 指标（asset-engine R22，`/tmp/ae_l3.db`；`L3_media/eval/eval_tasks.json`）

| 指标 | 值 |
|---|---:|
| 资产 / rights coverage | 627 / **100.0%** |
| slot 总数（含 reviewed） | 115（20 reviewed） |
| **slot_hit@10** | **0.9826** |
| **slot_precision@10** | **0.6487** |
| slot 0 行率 | 0.0% |
| 真缺主题（missing subject）0 行 | ✅ 1（0 行） |
| `--publishable` 违规行 | 0（16 个非可发布资产被排除） |
| checkout + CREDITS | ✅（3 件，7 行 credits 含 license/sha256） |
| sheet | ✅ 222 KB |
| works | 3 组（8/8/8 parts） |
| facets | era 15 · medium 40 · license 22 · tag 40 |
| orient portrait | ✅ 20/20 |
| kinds 覆盖 | photo 537 / audio 30 / font 20 / vector 17 / animation 14 / 3d 8 / video 1 |

> 读法：slot_hit 高是因为 need 来自元数据同源字段（对“元数据→检索”链路是上界）；**slot_precision 0.65** 更接近可用信号；CJK 自然语言查询的弱点是 L1 的 0 行/corpus-lacks 误报，不在 L3。

**一个语料侧发现**（顺手暴露出引擎行为）：`--kind photo` 在库里存在 `category='photo'` 时会被解析为 category 过滤（R13-3 的 kind→category alias）。我们把 category 写成复数 `photos` 后 `--kind photo` 才返回 537。→ 建议引擎侧：alias 只在 kind 无同名值时生效（或报 hint）。
**category 词表提醒**（本库实际取值）：`photos`(537) · `audio`(30) · `fonts`(20) · `vector`(17) · `animation`(14) · `3d`(8) · `video`(1)。注意这**不是**引擎原生的 `svg`/`images`/`animations`/`videos`——`ae --db … --category svg` 会直接报 `unknown category`（引擎会校验枚举）。评测脚本请用本库的词表，或在 harness 里做一次映射。

---

## 8. 许可 / 公开子集 / 再分发

| 来源 | 许可 | 可公开再分发 |
|---|---|---|
| L1: `miracl-zh-mini`, `miracl-ja-mini` | Apache-2.0 | ✅ |
| L1: `beir-nfcorpus`, `beir-scifact` | CC-BY-SA-4.0（SA：衍生同协议 + 引用） | ✅（注明 SA） |
| L1: `cmteb-*`（3 个） | HF 未标注（上游 T2Ranking Apache-2.0 / DuReader / mMARCO→MS MARCO） | ❌ **local only**（用前逐条核对） |
| L3: Met / CMA | CC0 | ✅ |
| L3: Commons | 逐文件（CC0/PD/CC-BY/CC-BY-SA；本库采集到的最小限制为 CC BY-SA） | ✅ 逐文件遵守（署名/SA） |
| L3: COCO-CN 标注 | MIT | ✅ |
| L3: COCO 图像（`coco-*`） | Flickr 逐图 CC-BY 系（**未逐张核验**） | ⚠ public（用户决定），标 `license_class=attribution`，按 CC-BY 使用/署名；正式再分发前请逐图核对 |
| L3: FSD50K | CC-BY-4.0 | ✅（署名 + 引用） |
| L3: Objaverse | ODC-By-1.0 | ✅（署名） |
| L3: Google Fonts | OFL-1.1 / Apache-2.0 | ✅（字体许可随附） |
| L3: Openverse (`ov-*`) | CC BY-NC / BY-NC-SA | ❌ **local only** |
| L3: synthetic rights | 自造（标 nc/incopyright/unknown） | ❌ local（仅 rights 测试） |
| L0 | 合成 | ✅ |
| L2 | 与 T2Retrieval 同（未标注） | ❌ local only |

- **qrels / slots / tasks 只作评测，勿训练**；holdout 只用 `qrels_holdout` 做最终报告。
- `PUBLIC_SUBSET.md` 由 `dataset.json` 与 `L3_media/metadata/assets.jsonl` 的 `split` 字段给出：公开 = `split=='public'`；local = `assets_localonly/`。

---

## 9. 操作命令（复现 / 扩展）

```sh
# L0
python3 tools/make_l0.py --out L0_formats          # 105 files + expectations.json
# L1（补丁 + 评测）
python3 tools/l1_patch.py --datasets datasets
AE_BIN=/path/to/asset-engine/.venv/bin/ae python3 tools/eval_ae.py \
  --dataset datasets/beir-scifact --queries datasets/beir-scifact/queries_kw.tsv \
  --qrels datasets/beir-scifact/qrels_dev.tsv --split dev --limit-queries 40
# L2（queries / bench）
python3 tools/make_l2.py queries
python3 tools/make_l2.py bench --tier 118605 --queries-limit 6 --ae $AE_BIN
# L3（抓取 → 汇总 → slots → 建库 → 指标）
python3 tools/l3_fetch.py met cma commons openverse coco fsd50k objaverse fonts synth_rights derive assemble
python3 tools/make_slots_l3.py
python3 tools/apply_l3.py --db /tmp/ae_l3.db --ae $AE_BIN
python3 tools/eval_tasks.py --db /tmp/ae_l3.db --ae $AE_BIN
# 自检 & manifest
python3 tools/verify.py
python3 tools/make_manifest.py --root . --out manifest.json
```

（`l3_fetch` 各阶段可单独跑；`_raw/*.jsonl` 保留原始行，重跑 `assemble` 只重建 metadata，不重下文件。）

---

## 10. 已知限制 / 坑

- **没有 AIC**：`api.artic.edu` 直连 SSL 失败（有/无代理均失败，2026-12-28）→ L3 用 Met+CMA+Commons 补足；可在其他网络环境补跑 `l3_fetch` 的 AIC 段。
- **audio / video variety 缺口**：Commons 的 ogg/flac/midi/pdf/video 因 `cirrussearch-too-busy-error` + 过滤，L3 只有 FSD50K 的 30 个 wav 和 1 个 webm。需要 ogg/flac/webm/mp4 的 duration 测试需补采（`commons_extra` 阶段的搜索可用时再跑）。
- **Commons 搜索限流**：`cirrussearch-too-busy-error` 间歇出现（脚本重试 5 次）；`commons_extra` 0 行即此因。
- **HF mirror 429**：连续大量请求会被限流（objaverse 首次 429，退避 20–30 s 后成功）；`hf_mirror_fetch.py` 已有重试。
- **COCO 图像许可**未逐张核验（Flickr CC-BY 混合）；**MIRACL mini 干扰文档随机抽样**（绝对值偏高，只作相对对比）；`cmteb-*` 许可未标注 → local only。
- **`.aeignore` 必须保留在 `L3_media/`**；否则 metadata/annotations 会被当资产扫入（破坏 kind/license 统计）。
- **ref 用 sha256 / path**（不是 metadata 的 asset 名）。
- **path drift**：本 README/manifest 全部相对路径，别把 `/Volumes/external-Gao/语料库` 写死；评测与脚本均以 `$CORPUS`/相对路径为准。
- **搬运损伤（v2 实测）**：语料被拷贝到新位置时会坏两样东西——① `L0_formats/files/patho/dups/base_symlink.md` 若是绝对符号链接会直接断；② L3 的 6 个硬链接会退化成同 sha256 的独立副本（硬链接夹具失效）。两者都可一键修：`python3 tools/verify.py --repair`（并已把 `make_l0.py` 改成生成相对符号链接、README 写到 `files/` 之外）。`verify.py` 现在会检查 L0 文件↔expectations 对齐、符号链接相对且可解析、dup 的 sha256 与硬链接 inode。
- 盘占用：当前 ~0.96 GB（上限 2.0 GB）；`_raw/` + `metadata/` 约 2 MB，别删（可重跑但费时间）。

---

## 11. 引用 / 致谢

Met Open Access (CC0) · Cleveland Museum of Art Open Access (CC0) · Wikimedia Commons (per-file) · COCO / COCO-CN (Lin et al. 2014; Li et al. 2019) · FSD50K (Fonseca et al. 2021) · Objaverse (Deitke et al. 2023, ODC-By) · Google Fonts (OFL/Apache) · Openverse (WordPress) · MIRACL (Zhang et al. 2023, Apache-2.0) · BEIR (Thakur et al. 2021, CC-BY-SA) · T2Ranking / C-MTEB (Xie et al. 2023) · MS MARCO / mMARCO。

v1（文本）+ v2（多模态）均：2026-12-27/28 构建；v2 按 `round-22-external-review-assessment.md` 与 `benchmark-corpus-assessment.md` 两份反馈重构。
