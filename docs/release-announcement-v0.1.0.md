# Merlin Metrics Hub v0.1.0 发布公告

**发布日期：2026-12-10**

我们正式发布 **Merlin Metrics Hub v0.1.0**。

这是一个有状态、可配置的 Prometheus 指标接入层：把 Gitea Webhook、定时拉取和主动探测产生的 JSON，转换成标准 Prometheus 指标，通过固定的 `/metrics` 出口提供只读查询。新增数据源或指标不需要修改 Prometheus 配置。

---

## 1. 这个版本解决了什么

过去接入一类新数据，通常要写一个 exporter、改一次 Prometheus 配置，再维护一套部署。Metrics Hub 把这段工作收敛成平台内的一次配置：

```text
Receiver（数据来源）
  └── Metric Definition（指标名/类型/聚合 + Mapping）
```

创建 Receiver、配置 Mapping、发送一条事件，指标就能出现在 `/metrics` 中。

---

## 2. 核心能力

- **三种数据来源**：Push Webhook、Pull 定时拉取、Probe HTTP 探测。
- **三种指标类型**：Gauge、Counter、Histogram，支持 Instant、Cumulative 和 1h / 24h / 7d 窗口。
- **可视化配置**：WebUI 管理 Receiver、指标、Mapping、序列和事件，不需要手写 exporter。
- **映射预览与重放**：保存前用示例 payload 预览标签、观测值和 Prometheus 输出；历史事件可在 payload 保留期内重放。
- **可靠性**：事件键幂等、冲突检测、乱序保护、SQLite WAL、启动时 Alembic 自动迁移。
- **运维能力**：保留期清理、在线备份、管理操作审计、基数限制。
- **部署资产**：多阶段 Dockerfile、Helm Chart、NetworkPolicy、ServiceMonitor、Grafana Dashboard 和完整接入文档。

---

## 3. 本版重点改进

### 3.1 Gitea Actions 多状态事件不再冲突

同一个 Job / Run 会依次发送 `queued`、`waiting`、`in_progress`、`completed`。v0.1.0 支持在 `event_id` 中追加状态字段：

```json
"event_id": {
  "path": "$.workflow_run.id",
  "prefix": "gitea-run-",
  "extra": ["$.action", "$.workflow_run.status"]
}
```

同一状态的重复投递仍然去重，不同状态正常接收，不再返回 `409 idempotency_conflict`。

### 3.2 Runner 标签按有界维度设计

Job 指标不再把 `runner_name` 放进 label。临时 runner 会为每个 Job 创建新 series，既快速消耗基数上限，也会让 `increase()` 反复丢失基线。推荐使用：

```text
repository / workflow / status / runner_class
```

`runner_class` 来自 `workflow_job.labels[0]`；具体的 runner 名保留在 Event Viewer 的原始 payload 中，需要 runner 维度时使用独立的低基数 gauge。

### 3.3 更完整的启动与升级路径

- 启动时执行 Alembic `upgrade head`；
- 旧版 `create_all` 建出的数据库会核对表结构后自动 stamp，不丢数据；
- Mapping 或 histogram 桶变更会清理旧序列与观测，避免新旧结构混用；
- 容器支持只读根文件系统，`/tmp` 使用 `emptyDir`。

---

## 4. 快速开始

```bash
helm upgrade --install metrics-hub deploy/helm/metrics-hub \
  --namespace monitoring --create-namespace \
  -f values-prod.yaml
```

```bash
kubectl port-forward -n monitoring svc/metrics-hub 8080:8080
kubectl port-forward -n monitoring svc/metrics-hub-metrics 9090:9090
```

打开 `http://127.0.0.1:8080/`，创建第一个 Receiver 和指标。完整步骤见 [README](../README.md)。

Prometheus 抓取、Gitea Webhook、Pull / Probe 与 Grafana 示例见：

- [Prometheus 抓取配置](../deploy/examples/prometheus-scrape.md)
- [接入示例](../deploy/examples/README.md)

---

## 5. 升级注意

1. 升级前先备份 SQLite 数据卷。
2. 已有指标如果修改 Mapping 或 histogram 桶，旧 series 和观测会被清空，`increase()` 会重新建立基线，建议低峰期操作。
3. 管理 API 默认无应用层登录；如启用 `MH_ADMIN_TOKEN`，浏览器请求需要反向代理注入 Bearer Token。
4. 当前为单副本架构，SQLite + RWO 卷不支持多副本热切换。

---

## 6. 已知边界

- 单集群、中小规模场景；多副本和分布式聚合不在 v0.1.0 范围。
- Pull / Probe 只访问集群内免鉴权 HTTP 端点。
- `/api/v1/errors`、`/api/v1/series` 和列表分页暂未开放。
- RKE2 生产部署前，建议在目标集群完成一次完整验收。

---

## 7. 下一步

v0.1.0 先把“接入、映射、存储、导出、运维”这条主链路跑通。后续会继续补充分页与查询接口、更多变换算子、自定义窗口，以及面向多集群的聚合层。

---

## 附：群聊简版

> Merlin Metrics Hub v0.1.0 已发布。它把 Gitea Webhook、Pull、Probe 的 JSON 直接映射成 Prometheus 指标，新增数据源不用再写 exporter 或改 Prometheus 配置。本版包含 WebUI、Alembic 自动迁移、备份/审计/事件重放、Helm Chart 和 Grafana Dashboard，并修复了 Gitea 同一 Job 多状态 Webhook 的幂等冲突。部署入口见 README。
