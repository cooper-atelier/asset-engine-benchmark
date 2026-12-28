# L3_media 评测口径与「修复前」数字

本文件定义 L3（多模态素材层）的指标与测量方式，并记录 **2026-12-28 在 asset-engine `main @ b56ce7f`（R22）上跑出来的基线**（用 `tools/apply_l3.py` 建库、`tools/eval_tasks.py` 跑指标）。

库规模：**627 assets**（public 611 / local 16）· 源：Met 56、CMA 60、Commons 201、COCO 120、FSD50K 30、Objaverse 8、Google Fonts 20、Openverse 10、synthetic-rights 6、derived 116（96 近重复变体 + 20 hash 缓存）。`--kind` 覆盖 photo 537 / audio 30 / font 20 / vector 17 / animation 14 / 3d 8 / video 1。

## 1. 指标定义

| 指标 | 定义 | 数据来源 |
|---|---|---|
| **slot_hit@10** | 对每个 slot（需求表 `annotations/slots.jsonl`）：以 `need` 的字段值拼成查询词 + `--publishable`（+ `--kind`）调 `ae search --limit 10`，top-10 里出现 ≥1 个 `qrels==2` 的资产即命中。占比 = 命中 slot / 总 slot | `slots.jsonl` + `slots.qrels.tsv` |
| **slot_precision@10** | top-10 中 `qrels==2` 的比例（均值） | 同上 |
| **slot_zero_rows / slot_zero_rate** | 返回 0 行的 slot 数/占比（有正例却 0 行 = 误判风险） | 同上 |
| **missing_subject_zero_rows** | 真不存在的主题（`xylophonic quantum banana orchard`）是否稳定 0 行 | `eval_tasks.py` |
| **rights_coverage_pct** | `report rights` 的 coverage：有 rights 行的资产 / 全部资产 | `ae report rights` |
| **publishable_filter_violations** | `--publishable` 返回里 `publishable=false` 的行数（应为 0） | `eval_tasks.py` |
| **nc_excluded_by_publishable** | nc/incopyright/unknown 资产是否被 `--publishable` 排除（1=正确） | `eval_tasks.py` |
| **checkout_ok / checkout_credits_ok** | `checkout --credits` 成功数 / CREDITS 是否含 license+sha256 | `eval_tasks.py` |
| **sheet_ok / sheet_bytes** | `sheet --query 'stained glass' --kind photo --limit 9` 是否产出 >10KB 的 jpg | `eval_tasks.py` |
| **works_count / works_parts** | `works list` 的作品数与各部数 | `works.jsonl` → `apply_l3.py` |
| **kinds_present** | 7 个 kind（photo/audio/font/3d/vector/video/animation）是否都有资产 | `eval_tasks.py` |
| **facets_era_medium_license_ok** | `facets --field era/medium/license` 是否有非空值 | `eval_tasks.py` |
| **orient_portrait_ok** | `--orient portrait` 返回是否都 width<height | `eval_tasks.py` |
| **near-dup / diverse 真值** | `annotations/near_dup_groups.tsv`（同组应折）vs `hard_negatives.tsv`（同主题不同资产，不应折） | 派生 + 生成 |

## 2. 2026-12-28 基线（asset-engine R22，`/tmp/ae_l3.db`）

见 `eval_tasks.json` 全文，摘要：

| 指标 | 值 |
|---|---|
| slot 总数 | 115（含 6 个 kind slot、48 个多字段 slot；20 个 reviewed） |
| **slot_hit@10** | **0.9826** |
| **slot_precision@10** | **0.6487** |
| slot_zero_rows | 0（0.0%） |
| missing_subject_zero_rows | 1（正确 0 行） |
| rights_coverage_pct | 100.0（627/627） |
| publishable_filter_violations | 0（非可发布资产 16 个均被排除） |
| nc_excluded_by_publishable | 1 |
| checkout_ok / credits | 1 / 1（credits 7 行） |
| sheet_ok / bytes | 1 / 222,093 |
| works | 3 个，parts 8/8/8 |
| kinds | photo 537 · audio 30 · font 20 · vector 17 · animation 14 · 3d 8 · video 1 |
| facets | era 15 · medium 40 · license 22 · tag 40 |
| orient_portrait_ok | 1 |

> 读法：slot_hit 偏高是因为 slot 的 need 来自文件名/元数据同源字段（good recall 的乐观看）；**slot_precision 0.65** 才是更可用的区分。slot 的 query 是用 `need` 值的字面拼出来的，不含自然语言口语，所以这组基线只说明「元数据→检索」链路可通，不等于 "agent 自然语言" 的 slot 命中。

## 3. 已知/发现的问题（语料侧记录）

1. **`--kind <value>` 与 `category` 同名会撞车**：asset-engine 里 `--kind photo` 若库里存在 `category='photo'` 会被解释成 category 过滤（我们最初把所有 Commons 照片 category 写成 `photo`（单数），`--kind photo` 只返回 169 条而非 537）。修法：category 统一用 `photos`（已修）。—— 这条值得作为引擎行为记录：`--kind` 的 alias（R13-3）会吞掉同名 kind。
2. 5xx/限流：Met search 旧端点已退役（需 v1.1）；Commons `generator=search` 偶发 `cirrussearch-too-busy-error`（脚本重试）；HF mirror 也会 429（objaverse 需退避重试）。
3. AIC API 直连 SSL 失败（`api.artic.edu`）→ L3 里 **没有 AIC**；用 Met + CMA + Commons 补足。
4. Commons 的 audio/midi/pdf 用 search 抓不到（busy+filter），L3 的 audio 目前只有 FSD50K 的 30 个 wav；video 只有 1 个 webm。**这是 L3 的已知覆盖缺口**（不影响既有指标，但若要做 duration/ogg/flac 测试需补）。
5. COCO 图许可未逐张核验（标注 CC-BY 混合），按用户决定放入 public 子集，但 manifest 标 `license_class: attribution` 并写"未逐张核验"。
