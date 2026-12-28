# L2_scale — 规模 / 延迟基准（T2Retrieval）

- `queries_hot.tsv`：18 条查询 + 全语料命中篇数真值（语料 118,605 篇 / 103,793,420 字符）
- `bench_118605.json`：`tools/make_l2.py bench --tier 118605 --queries-limit 6` 的实测
  - 物化 13.2 s · `ae scan --all` 90.1 s · DB 648 MB
  - 搜索（`--limit 3`）：数学 4.24 s · 几何 2.23 s · 椭圆 2.30 s · 日本 12.08 s · 经济 33.87 s · 中国 **>300 s 超时**
- 用法：`python3 tools/make_l2.py bench --tier 118605 --ae <ae>`；阶梯 10k/30k/60k/118k 用 `--tier` 改（`--queries-limit` 控查询数）
- 说明：物化树不落盘（放 /tmp，跑完删），只留查询表与结果 JSON。
