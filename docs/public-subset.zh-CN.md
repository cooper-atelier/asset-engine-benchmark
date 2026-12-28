# PUBLIC_SUBSET / LOCAL-ONLY 划分（v2.0，自动生成）

由 `L3_media/metadata/assets.jsonl` 的 `split` 字段与 `datasets/*/dataset.json` 的 `public_ok` 决定。


## L1 文本数据集

| dataset | public_ok | license |
|---|---|---|
| cmteb-t2retrieval | ❌ local | UNSPECIFIED-on-HF (upstream T2Ranking: Apache-2.0) |
| cmteb-duretrieval | ❌ local | UNSPECIFIED-on-HF (DuReader upstream) |
| cmteb-mmarco-retrieval | ❌ local | UNSPECIFIED-on-HF (mMARCO→MS MARCO) |
| beir-nfcorpus | ✅ | CC-BY-SA-4.0 |
| beir-scifact | ✅ | CC-BY-SA-4.0 |
| miracl-zh-mini | ✅ | Apache-2.0 |
| miracl-ja-mini | ✅ | Apache-2.0 |

## L3 资产（按 split / license_class）

| split | license_class | n |
|---|---|---:|
| local | incopyright | 2 |
| local | nc | 12 |
| local | unknown | 2 |
| public | attribution | 194 |
| public | public | 262 |
| public | sharealike | 155 |

- public split = `L3_media/assets_public/`（**495** 个文件）+ `L3_media/assets_derived/`（**116**：96 近重复变体 + 20 hash 命名缓存）= 611
- `assets_derived/dups/` 里另有 10 个同 sha256 的副本（4 copy + 6 hardlink），它们是**同一 asset 的额外 location**，不计入 611
- local split = `L3_media/assets_localonly/`（16：NC 10 + 合成 rights 6）
- CC-BY 类需署名（`credit` 字段）；CC-BY-SA / OFL 需同协议；ODC-By 需署名。

