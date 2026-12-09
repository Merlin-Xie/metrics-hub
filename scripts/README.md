# 脚本

## load_test.py

通过真实管理 API 创建 Receiver 与 metric definition，再向 ingest 端口推送事件，
最后测量查询与 `/metrics` 抓取延迟。脚本默认清理自己创建的 Receiver（`--keep`
保留），只应指向测试实例。

```bash
# 小规模冒烟
backend/.venv/Scripts/python.exe scripts/load_test.py --series 200

# 目标规模：2 个 metric，各 5000 系列；每个 metric 独立 Receiver
backend/.venv/Scripts/python.exe scripts/load_test.py \
  --hub http://127.0.0.1:8080 \
  --ingest http://127.0.0.1:8081 \
  --metrics http://127.0.0.1:9090 \
  --series 10000 --definitions 2 --concurrency 16
```

注意：

- 每个 metric 的系列数不能超过 `MH_MAX_SERIES_PER_METRIC`（默认 5000）；脚本按
  `definitions` 拆分 Receiver，10k 系列用 2 个 definition 即可。
- 事件时间戳使用当前毫秒，重复运行会生成新事件键；不会命中 7 天去重。
- 脚本用标准库 `urllib`，不需要前端或额外依赖，只要有 Python 3.11+。
- 结果包含 ingest 墙钟、吞吐、p50/p95/p99、错误数、`/api/v1/status` 的系列数、
  查询系列数和一次 `/metrics` 抓取的耗时/字节数。

2026-12-08 参考结果（Windows 开发机、单进程、并发 16、10k 系列）：
38.4 秒写入（约 260 events/s），p50/p95/p99 = 58/119/142 ms，`/metrics`
18 ms / 528 KB。
