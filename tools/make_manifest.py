#!/usr/bin/env python3
"""为整个语料库目录生成 manifest.json：数据集元数据 + 全量文件 sha256 清单。

用法：python3 tools/make_manifest.py [--root .] [--out manifest.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time

DATASETS = [
    {
        "key": "cmteb-t2retrieval",
        "source": ["C-MTEB/T2Retrieval", "C-MTEB/T2Retrieval-qrels"],
        "hf_mirror": "https://hf-mirror.com/datasets/C-MTEB/T2Retrieval",
        "license": "HF 未标注（C-MTEB 原仓无 license 字段）—— 再分发前请核对 T2Ranking 原论文/原站条款（T2Ranking 原始为 Apache-2.0）",
        "task": "中文段落检索（dev qrels；22,812 queries / 118,605 passages）",
        "files": ["corpus.tsv", "queries.tsv", "qrels.tsv", "corpus-*.parquet", "queries-*.parquet", "qrels/*.parquet"],
        "note": "原始 parquet 与转换后的 TSV 都在；qrels 为 0/1 相关性",
    },
    {
        "key": "cmteb-duretrieval",
        "source": ["C-MTEB/DuRetrieval", "C-MTEB/DuRetrieval-qrels"],
        "hf_mirror": "https://hf-mirror.com/datasets/C-MTEB/DuRetrieval",
        "license": "HF 未标注（来自 DuReader；再分发前核对原条款）",
        "task": "中文检索（DuReader；2,000 queries / 100,001 passages）",
        "files": ["corpus.tsv", "queries.tsv", "qrels.tsv"],
        "note": "qrels 为 0/1",
    },
    {
        "key": "cmteb-mmarco-retrieval",
        "source": ["C-MTEB/MMarcoRetrieval", "C-MTEB/MMarcoRetrieval-qrels"],
        "hf_mirror": "https://hf-mirror.com/datasets/C-MTEB/MMarcoRetrieval",
        "license": "HF 未标注（mMARCO 派生，上游 MS MARCO 术语 + 翻译许可需核对）",
        "task": "中文检索（mMARCO 机器翻译子集；6,980 queries / 106,813 passages）",
        "files": ["corpus.tsv", "queries.tsv", "qrels.tsv"],
        "note": "qrels 为 0/1",
    },
    {
        "key": "beir-nfcorpus",
        "source": ["BeIR/nfcorpus", "BeIR/nfcorpus-qrels"],
        "hf_mirror": "https://hf-mirror.com/datasets/BeIR/nfcorpus",
        "license": "CC-BY-SA-4.0",
        "task": "英文生物医学长文档检索（323 test queries / 3,633 docs；含 title+text）",
        "files": ["corpus.tsv", "queries.tsv", "qrels.tsv", "qrels/test.tsv", "qrels/dev.tsv"],
        "note": "qrels 含分级分数（0/1/2）",
    },
    {
        "key": "beir-scifact",
        "source": ["BeIR/scifact", "BeIR/scifact-qrels"],
        "hf_mirror": "https://hf-mirror.com/datasets/BeIR/scifact",
        "license": "CC-BY-SA-4.0",
        "task": "英文科学论断检索（300 test queries / 5,183 docs）",
        "files": ["corpus.tsv", "queries.tsv", "qrels.tsv", "qrels/test.tsv", "qrels/train.tsv"],
        "note": "qrels 分级 0/1/2",
    },
    {
        "key": "miracl-zh-mini",
        "source": ["miracl/miracl", "miracl/miracl-corpus"],
        "hf_mirror": "https://hf-mirror.com/datasets/miracl/miracl",
        "license": "Apache-2.0",
        "task": "中文检索小语料（MIRACL zh dev：393 queries / 53,786 docs）",
        "files": ["corpus.tsv", "queries.tsv", "qrels.tsv"],
        "note": "见 datasets/miracl/mini_stats.zh.json：全量 corpus 里 dev qrels 判定过的 3,786 篇全部收入 + 50,000 篇种子抽样干扰文档（seed=20261227）；覆盖率 100%",
    },
    {
        "key": "miracl-ja-mini",
        "source": ["miracl/miracl", "miracl/miracl-corpus"],
        "hf_mirror": "https://hf-mirror.com/datasets/miracl/miracl",
        "license": "Apache-2.0",
        "task": "日文检索小语料（MIRACL ja dev：860 queries / 58,066 docs）",
        "files": ["corpus.tsv", "queries.tsv", "qrels.tsv"],
        "note": "见 datasets/miracl/mini_stats.ja.json：dev qrels 判定过的 8,066 篇全部收入 + 50,000 篇抽样干扰（seed=20261227）；覆盖率 100%",
    },
    {
        "key": "miracl (topics/qrels only)",
        "source": ["miracl/miracl"],
        "hf_mirror": "https://hf-mirror.com/datasets/miracl/miracl",
        "license": "Apache-2.0",
        "task": "MIRACL zh/ja/en 的 dev+train topics 与 qrels（全量 corpus 未下载，见 README 可选下载命令）",
        "files": ["topics.miracl-v1.0-*.tsv", "qrels.miracl-v1.0-*.tsv", "mini_corpus.*.jsonl.gz", "mini_stats.*.json"],
        "note": "en corpus（~4.5 GB）未包含",
    },
    {
        "key": "coco-cn",
        "source": ["AIMClab-RUC/COCO-CN"],
        "hf_mirror": "https://hf-mirror.com/datasets/AIMClab-RUC/COCO-CN",
        "license": "标注 MIT；图像属 MS COCO（Flickr 原图条款，未包含）",
        "task": "中文图像描述与中文标签（20,341 图 / 22,218 条人工中文描述 / 71,089 个标签）",
        "files": ["coco-cn.jsonl", "coco-cn-version1805v1.1/", "coco-cn-version1805v1.1.tar.gz"],
        "note": "只有标注，没有图像；图像需按 COCO 条款自行下载",
    },
    {
        "key": "L0_formats",
        "source": ["synthetic (tools/make_l0.py)"],
        "license": "CC0 (synthetic)",
        "task": "全格式合成夹具：formats 注册表每个 kind/subtype + 畸形/边角输入（105 文件 1.5MB）",
        "files": ["files/**", "expectations.json", "README.md"],
        "note": "expectations.json 记录期望 kind/subtype/dims/duration/expect_error",
    },
    {
        "key": "L2_scale",
        "source": ["datasets/cmteb-t2retrieval (T2Retrieval corpus)"],
        "license": "同 cmteb-t2retrieval（HF 未标注 → local only）",
        "task": "规模/延迟基准：118,605 篇 / 1.038 亿字符；queries_hot.tsv（含命中真值）+ bench_118605.json（scan 90s、高频词 2–34s、中国超时）",
        "files": ["queries_hot.tsv", "bench_118605.json", "README.md"],
        "note": "物化由 tools/make_l2.py 现场生成（不落盘，省 265MB）",
    },
    {
        "key": "L3_media",
        "source": ["metmuseum.org CC0", "clevelandart.org CC0", "commons.wikimedia.org per-file",
                   "merve/coco (hf-mirror) + COCO-CN", "Fhrozen/FSD50k (hf-mirror)", "allenai/objaverse (hf-mirror)",
                   "google/fonts (github)", "openverse.org (NC, local-only)", "synthetic rights fixtures",
                   "derived (near-dup / cache / dups)"],
        "license": "mixed per asset: CC0 / Public domain / CC-BY* / CC-BY-SA* / OFL / ODC-By (public); NC / In Copyright / unknown (local-only)",
        "task": "多模态素材基准：627 assets（photo 537, audio 30, font 20, vector 17, animation 14, 3d 8, video 1）；metadata + slots(115) + near-dup GT + hard negatives + tasks(16)",
        "files": ["assets_public/**", "assets_localonly/**", "assets_derived/**", "metadata/**", "annotations/**", "eval/**", "_raw/**"],
        "note": "public 611 / local 16；右侧 license_class 见 metadata/assets.jsonl",
    },
    {
        "key": "L1_eval & eval harness",
        "source": ["tools/eval_ae.py", "tools/eval_tasks.py", "tools/apply_l3.py"],
        "license": "MIT (self)",
        "task": "评测 harness 与 2026-12-28 修复前基线（L1_eval/*.json、L3_media/eval/eval_tasks.json）",
        "files": ["L1_eval/**", "L3_media/eval/**"],
        "note": "资产引擎：asset-engine main @ b56ce7f (R22)",
    },
]


def sha256_file(fp: str) -> str:
    h = hashlib.sha256()
    with open(fp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--out", default="manifest.json")
    args = ap.parse_args()
    root = os.path.abspath(args.root)

    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__", ".ipynb_checkpoints"))
        for fn in sorted(filenames):
            if fn in (".DS_Store",) or fn.endswith(".part"):
                continue
            fp = os.path.join(dirpath, fn)
            rel = os.path.relpath(fp, root)
            if rel == args.out:
                continue
            files.append({"path": rel, "bytes": os.path.getsize(fp), "sha256": sha256_file(fp)})

    fetch_log = []
    fl = os.path.join(root, "datasets", "_fetch_log.jsonl")
    if os.path.exists(fl):
        with open(fl, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    fetch_log.append(json.loads(line))

    manifest = {
        "name": "语料库 (baseline corpora for retrieval / asset-engine evals)",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "download_endpoint": "https://hf-mirror.com (HF_ENDPOINT, proxy bypassed)",
        "datasets": DATASETS,
        "hf_fetch_log": fetch_log,
        "file_count": len(files),
        "total_bytes": sum(x["bytes"] for x in files),
        "files": files,
    }
    out = os.path.join(root, args.out)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(f"wrote {out}: {len(files)} files, {manifest['total_bytes']/1e6:.1f} MB")


if __name__ == "__main__":
    main()
