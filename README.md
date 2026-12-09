# Merlin Metrics Hub

Merlin Metrics Hub 是一个有状态、可配置的 Prometheus 指标接入层。它把 Webhook
推送、定时拉取和主动探测得到的 JSON 转换成 Prometheus 指标，并通过固定的
`/metrics` 出口提供只读查询。

> 仓库目录名为 `metrics-open-platform`，项目名称为 `merlin-metrics-hub`。

本文按实际落地顺序组织：

1. 修改 Helm Chart values 并部署；
2. 在 Prometheus 侧配置抓取；
3. 在平台创建 Receiver、指标和 Mapping；
4. 发送/拉取/探测数据；
5. 编写 PromQL 并验证。

更完整的架构和 API 说明见 [`docs/merlin-metrics-hub-CN.md`](docs/merlin-metrics-hub-CN.md)。

---

## 0. 拓扑与端口

单进程、单副本，三个监听端口：

| 端口 | 用途 | 是否对外 |
|---:|---|---|
| 8080 | WebUI + `/api/v1/*` 管理 API | 仅管理网/Ingress |
| 8081 | `POST /ingest/{slug}` 数据接收 | 仅数据来源（Gitea、Runner、脚本） |
| 9090 | `GET /metrics` Prometheus 出口 | 仅 Prometheus |

Helm 会创建两个 Service：

```text
<release>          8080 + 8081
<release>-metrics  9090
```

默认 `<release>` 为 `metrics-hub`，命名空间按实际安装位置替换。管理面默认不做
应用层登录，安全边界是 Kubernetes RBAC、NetworkPolicy 和端口拆分。

---

## 1. Helm Chart values 关键项与部署

### 1.1 必看 values

完整默认值见 [`deploy/helm/metrics-hub/values.yaml`](deploy/helm/metrics-hub/values.yaml)。

| 配置 | 说明 |
|---|---|
| `replicaCount` | 必须保持 `1`；SQLite + RWO 卷不支持多副本 |
| `image.repository` / `image.tag` | 改成实际镜像仓库和不可变 tag；不要用 `latest` |
| `imagePullSecrets` | 私有仓库的拉取凭据 |
| `persistence.size` / `storageClass` | SQLite 数据卷；备份也写在同一卷 |
| `resources` | 默认 requests 100m/256Mi，limits 1 CPU/1Gi |
| `hub.adminToken` | 可选的管理 API Bearer Token；见下方注意 |
| `hub.maxSeriesPerMetric` | 单指标系列上限，默认 5000 |
| `retention.*` | journal/observation/error 7 天，payload 24 小时，audit 180 天 |
| `backup.enabled` | 每日 `VACUUM INTO` 备份；默认关闭，需为备份预留卷空间 |
| `serviceMonitor.enabled` | 有 Prometheus Operator 时打开 |
| `networkPolicy.enabled` | 按来源限制 8080/8081/9090；默认关闭 |
| `ingress` | 只暴露 8080；不要把 8081/9090 暴露到公网 |

`hub.adminToken` 注意：WebUI 本身没有 Token 输入框。启用后，浏览器请求
`/api/v1/*` 会返回 401，除非在反向代理层注入 `Authorization`。如果管理面只在
受信网络内，建议留空，依赖 RBAC/NetworkPolicy。

### 1.2 一份可用的生产 values

`values-prod.yaml`：

```yaml
image:
  repository: registry.example.com/merlin/metrics-hub
  tag: "0.1.0"
  pullPolicy: IfNotPresent

persistence:
  size: 5Gi
  storageClass: longhorn

resources:
  requests:
    cpu: 100m
    memory: 256Mi
  limits:
    cpu: "1"
    memory: 1Gi

hub:
  adminToken: ""        # 受信管理网内留空；启用后需反向代理注入 Bearer
  maxSeriesPerMetric: 5000

retention:
  eventDays: 7
  payloadHours: 24
  observationDays: 7
  errorDays: 7
  auditDays: 180

backup:
  enabled: true
  hour: 3
  retention: 7

serviceMonitor:
  enabled: true
  interval: 30s
  scrapeTimeout: 10s
  labels:
    release: kube-prometheus-stack   # 必须匹配 Prometheus 的 serviceMonitorSelector
```

如果集群没有 Prometheus Operator/ServiceMonitor CRD，把
`serviceMonitor.enabled` 设为 `false`，按第 2 节的静态配置处理。

serviceMonitor的labels获取：

```
# 找到集群里的 Prometheus CR
kubectl get prometheus -A

# 看这个 Prometheus 实际生效的 selector
kubectl -n {namespace} get prometheus {prometheus-CR-name} -o jsonpath='{.spec.serviceMonitorSelector}{"\n"}{.spec.serviceMonitorNamespaceSelector}{"\n"}'

# 或者直接打开
kubectl -n {namespace} get prometheus {prometheus-CR-name} -o yaml

# 重点看
spec:
  serviceMonitorSelector:
    matchLabels:
      release: monitoring
  serviceMonitorNamespaceSelector: {}

```

### 1.3 构建并推送镜像

在仓库根目录：

```bash
docker build -t registry.example.com/merlin/metrics-hub:0.1.0 .
docker push registry.example.com/merlin/metrics-hub:0.1.0
```

镜像内已经包含前端静态文件和 Alembic 迁移，启动时自动执行迁移。

### 1.4 安装/升级

```bash
helm upgrade --install metrics-hub deploy/helm/metrics-hub \
  --namespace monitoring --create-namespace \
  -f values-prod.yaml
```

检查：

```bash
kubectl rollout status deploy/metrics-hub -n monitoring
kubectl get pod,svc,pvc -n monitoring -l app.kubernetes.io/name=metrics-hub
```

本地访问 UI 和指标出口：

```bash
kubectl port-forward -n monitoring svc/metrics-hub 8080:8080
kubectl port-forward -n monitoring svc/metrics-hub-metrics 9090:9090
```

```bash
curl -fsS http://127.0.0.1:8080/healthz
curl -fsS http://127.0.0.1:9090/metrics | grep metrics_hub
```

浏览器打开 `http://127.0.0.1:8080/`。首次启动数据库为空，Dashboard 只有自监控
指标，这是正常的。

### 1.5 NetworkPolicy 可选配置

默认 `networkPolicy.enabled=false`。启用时必须把管理、接入、抓取三个来源都写全，
否则会把自己的 UI 或 Prometheus 挡住：

```yaml
networkPolicy:
  enabled: true
  ingress:
    - from:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: ingress-nginx
      ports:
        - 8080
    - from:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: gitea
      ports:
        - 8081
  metrics:
    - from:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: monitoring
      port: 9090
```

pull/probe 是 Hub 主动出站，若同时限制 egress，要放行目标地址和 DNS。

---

## 2. Prometheus 侧配置：在哪里改、怎么写

抓取配置属于 **Prometheus**，不属于 Metrics Hub 的 Helm Chart，也不要用 init
container 去改 Prometheus 配置。Hub 只负责暴露：

```text
http://<release>-metrics.<namespace>.svc.cluster.local:9090/metrics
```

完整的手动修改、selector/namespace 排查和常见错误见
[`deploy/examples/prometheus-scrape.md`](deploy/examples/prometheus-scrape.md)。

### 2.1 有 Prometheus Operator：用 ServiceMonitor

在 Hub 的 values 中打开：

```yaml
serviceMonitor:
  enabled: true
  interval: 30s
  scrapeTimeout: 10s
  labels:
    release: kube-prometheus-stack
```

升级 Hub：

```bash
helm upgrade metrics-hub deploy/helm/metrics-hub -n monitoring -f values-prod.yaml
kubectl get servicemonitor -n monitoring metrics-hub -o yaml
```

然后确认 Prometheus 的 selector 能选中它：

```bash
kubectl get prometheus -n monitoring -o yaml | \
  grep -A6 -E 'serviceMonitorSelector|serviceMonitorNamespaceSelector'
```

`serviceMonitor.labels` 必须匹配 `serviceMonitorSelector`；Hub 所在命名空间必须被
`serviceMonitorNamespaceSelector` 允许。Operator 会自动 reload，不需要手改
`prometheus.yml`。

### 2.2 原生 Prometheus：改 `prometheus.yml`

在 Prometheus 的 `scrape_configs` 列表里追加（不要重复写顶层
`scrape_configs:`）：

```yaml
scrape_configs:
  - job_name: merlin-metrics-hub
    scrape_interval: 30s
    scrape_timeout: 10s
    metrics_path: /metrics
    scheme: http
    static_configs:
      - targets:
          - metrics-hub-metrics.monitoring.svc.cluster.local:9090
        labels:
          cluster: prod
          component: metrics-hub
```

校验并 reload：

```bash
promtool check config /etc/prometheus/prometheus.yml
sudo systemctl reload prometheus
# 或
curl -X POST http://127.0.0.1:9090/-/reload
```

如果是 kube-prometheus-stack 但不想建 ServiceMonitor，可以用
`additionalScrapeConfigs` Secret，具体步骤见上述 Prometheus 指南。

### 2.3 抓取验证

```promql
up{job=~".*metrics-hub.*"}
metrics_hub_up
metrics_hub_build_info
```

`up == 1` 只说明抓取成功；业务指标要在第 3 节创建，并在第 4 节发送数据后才会出现。

---

## 3. 在平台添加指标

平台的数据模型是：

```text
Receiver（数据来源）
  └── Metric Definition（指标名/类型/聚合 + Mapping）
```

一个 Receiver 可以挂多个指标；同一份事件会按该 Receiver 下所有启用指标分别映射。
下面以 Gitea `workflow_job` 事件、Job 时长直方图为例。

### 3.1 创建 Receiver

WebUI：**数据源 → 新建数据源**，选择 `Push`，slug 填 `gitea-jobs`。

创建成功后会显示一次性的 `mh_...` Token；平台只保存 SHA-256，关闭后无法再次查看，
只能轮换。之后在详情页可以复制接收地址：

```text
http://<metrics-hub>:8081/ingest/gitea-jobs
```

也可以用 API 创建：

```bash
curl -sS -X POST http://127.0.0.1:8080/api/v1/receivers \
  -H 'Content-Type: application/json' \
  -d '{"slug":"gitea-jobs","name":"Gitea Jobs","source_type":"push","auth_type":"bearer"}'
```

响应里的 `token` 只出现一次。Pull/Probe 类型不需要入站 Token，创建时
`auth_type` 设为 `none`。

### 3.2 创建指标与 Mapping

在 Receiver 详情页新建指标，或调用
`POST /api/v1/receivers/{receiver_id}/metrics`：

```json
{
  "name": "gitea_job_duration_seconds",
  "help": "Gitea workflow job duration",
  "type": "histogram",
  "aggregation": "cumulative",
  "buckets": [30, 60, 120, 300, 600, 1800],
  "mapping": {
    "event_id": {
      "path": "$.workflow_job.id",
      "prefix": "gitea-job-",
      "extra": ["$.action", "$.workflow_job.status"]
    },
    "timestamp": {"path": "$.workflow_job.completed_at", "format": "iso8601"},
    "labels": [
      {"name": "repository", "path": "$.repository.full_name", "max_length": 64},
      {"name": "workflow", "path": "$.workflow_job.name", "max_length": 64},
      {"name": "status", "path": "$.workflow_job.status", "max_length": 32}
    ],
    "value": {
      "path": "$.workflow_job.completed_at",
      "transform": {
        "kind": "timestamp_diff",
        "from": "$.workflow_job.started_at",
        "unit": "seconds"
      }
    }
  }
}
```

关键点：

- `event_id` 用于幂等，但必须区分状态变化：同一个 Job 会依次收到 `queued`、
  `waiting`、`in_progress`、`completed`，只用 `workflow_job.id` 会让后一次状态
  被当成“同键不同 payload”拒绝并返回 `409 idempotency_conflict`。用 `extra`
  追加 `action` 和 `status` 后，键类似
  `gitea-job-12345-in_progress-in_progress`：同一状态的重试仍然去重，不同状态
  正常接收；
- `timestamp_diff` 用完成时间减开始时间，单位秒；
- 指标类型/聚合/窗口创建后不可修改，需要新建指标；
- `counter` 名称必须以 `_total` 结尾；`histogram` 不能以
  `_bucket/_sum/_count/_created` 结尾；
- 标签最多 16 个，值最长 128，单指标系列上限默认 5000；
- 不要把 `runner_name`、`job_id`、commit SHA 等每次变化的值放进 label。需要 runner
  维度时用有界的 `runner_class`（如 `workflow_job.labels[0]`，默认 `unknown`）；
  每个新 label 组合都会新建 series，并丢掉一次 `increase()` 基线。

保存前用 **预览** 验证 Mapping。预览只执行映射，不写数据库；右侧会显示
`event_id`、观测值和 Prometheus 文本。示例 payload 可以先用：

```json
{
  "repository": {"full_name": "merlin/example"},
  "workflow_job": {
    "id": 1001,
    "name": "build",
    "status": "success",
    "started_at": "2026-12-08T06:13:37.000Z",
    "completed_at": "2026-12-08T06:14:01.000Z"
  }
}
```

### 3.3 Pull / Probe

创建 Pull Receiver 时，`source_config` 填：

```json
{
  "url": "http://my-service.apps.svc.cluster.local:8080/status",
  "method": "GET",
  "interval_seconds": 60,
  "timeout_seconds": 5,
  "max_response_bytes": 262144
}
```

响应必须是 JSON 对象/数组；拉取结果复用同一套 Mapping。Pull 不做事件去重，
每次拉取都会产生观测。

Probe 的 `source_config` 填 `url`、`interval_seconds`、`timeout_seconds`、
`expected_status`（HTTP 状态码数组，例如 `[200, 204]`），平台自动产出：

```text
probe_success{receiver,target}
probe_duration_seconds{receiver,target}
probe_status_code{receiver,target}
probe_last_check_timestamp_seconds{receiver,target}
```

Probe 不需要先建 Metric Definition。

### 3.4 发送第一条数据

模拟 Gitea 投递：

```bash
curl -i -X POST 'http://127.0.0.1:8081/ingest/gitea-jobs' \
  -H 'Authorization: Bearer mh_...' \
  -H 'Content-Type: application/json' \
  -d '{
    "repository": {"full_name": "merlin/example"},
    "workflow_job": {
      "id": 1001,
      "name": "build",
      "status": "success",
      "started_at": "2026-12-08T06:13:37.000Z",
      "completed_at": "2026-12-08T06:14:01.000Z"
    }
  }'
```

响应：

- `202 accepted`：新事件已接收；
- `200 duplicate`：同一事件键、相同 payload，已去重；
- `409 idempotency_conflict`：同一事件键、不同 payload；
- `422`：Mapping/字段/时间戳校验失败。

在 **事件** 页可以看到原始 payload、状态和观测数；在 **序列** 页可以查询当前
序列。`/metrics` 出口也可以直接确认：

```bash
curl -s http://127.0.0.1:9090/metrics | grep gitea_job_duration_seconds
```

---

## 4. 编写 PromQL

PromQL 的写法由指标类型决定，不要对所有指标都套 `rate()`。下面的
`service_up`、`builds_total`、`gitea_job_duration_seconds`、`deployments_last_7d`
都是示例名，实际查询时替换成你在平台创建的指标名。

### 4.1 Gauge + instant

假设创建的是 `gauge + instant`，例如 `service_up`：

```promql
service_up
max_over_time(service_up[1h])
```

Gauge 不适合 `rate()`；如果来源中断，旧值会保留，配合
`metrics_hub_last_event_timestamp_seconds` 判断新鲜度。

### 4.2 Counter + cumulative

Hub 维护累计值，Counter 名称以 `_total` 结尾：

```promql
sum(rate(builds_total[5m]))
sum by (repository) (increase(builds_total[1h]))
```

`rate()` 适合“每秒速率”，`increase()` 适合“窗口内增量”；至少需要两个样本。

### 4.3 Histogram + cumulative

Hub 输出 `_bucket`、`_sum`、`_count`（以及 `_created`）：

```promql
# P95 Job 时长（按 repository 分组）
histogram_quantile(
  0.95,
  sum by (le, repository) (rate(gitea_job_duration_seconds_bucket[5m]))
)

# 1 小时内完成的 Job 数
sum by (repository) (increase(gitea_job_duration_seconds_count[1h]))

# 平均耗时
sum(rate(gitea_job_duration_seconds_sum[5m]))
/
sum(rate(gitea_job_duration_seconds_count[5m]))
```

`le` 是 histogram 的桶边界标签，`sum by (le, ...)` 是 `histogram_quantile` 的
前提。

### 4.4 Windowed gauge

Windowed 指标在窗口内求和，适合“最近 1h/24h/7d 发生了多少次”：

```promql
deployments_last_7d
sum by (repository) (deployments_last_7d)
```

窗口在 Hub 内存中维护，启动时从观测记录重建；精度为 ±1 个桶宽。

### 4.5 自监控与新鲜度

```promql
up{job=~".*metrics-hub.*"}
metrics_hub_up
metrics_hub_series{metric="gitea_job_duration_seconds"}
time() - metrics_hub_last_event_timestamp_seconds{metric="gitea_job_duration_seconds"}
```

`time() - metrics_hub_last_event_timestamp_seconds` 可以判断某个指标多久没有新事件；
Gauge 场景尤其有用。

### 4.6 PromQL 常见坑

| 现象 | 原因 |
|---|---|
| `rate()` 没数据 | 指标是 gauge；改用 `max_over_time`/直接查询 |
| 查询为空 | 指标没收到事件、Receiver/指标被禁用，或 Prometheus 还没抓到 |
| 直方图分位数异常 | 忘了 `sum by (le)`，或桶边界不适合业务量级 |
| 标签维度太多 | `by` 里带了高基数标签；先聚合再筛选 |
| 重复样本 | 同一 target 被两个 job/ServiceMonitor 抓取 |

---

## 5. 验证与排障顺序

按这个顺序查，不要一上来改代码：

1. **Hub 进程**：`/healthz` 返回 `status: ok`；
2. **Hub 指标出口**：`curl :9090/metrics | grep metrics_hub_up`；
3. **Prometheus target**：Targets 页面 `up == 1`，看 `lastError`；
4. **指标是否存在**：Hub 的“指标”页和 `/api/v1/query?metric=...`；
5. **事件是否进来**：“事件”页看 accepted/duplicate/conflict；
6. **PromQL 是否正确**：先查裸指标，再加 `rate`/`histogram_quantile`。

常用 API：

```bash
curl -s http://127.0.0.1:8080/api/v1/status
curl -s 'http://127.0.0.1:8080/api/v1/query?metric=gitea_job_duration_seconds'
curl -s 'http://127.0.0.1:8080/api/v1/events?limit=20'
```

---

## 6. 运维与本地开发

### 6.1 备份与恢复

启用 `backup.enabled=true` 后，Hub 每天在 `backup.hour` 用 `VACUUM INTO` 写入
PVC 的 `backups/` 目录，保留 `backup.retention` 份；也可以从设置页或
`POST /api/v1/backup` 手动触发。备份与主库同卷，需预留 `retention + 1` 份空间。

恢复步骤见 [`deploy/README.md`](deploy/README.md) 的“备份与恢复”。

### 6.2 升级与迁移

启动时执行 Alembic `upgrade head`；旧版本 `create_all` 建出的库会核对表完整性后
自动 stamp，不会丢数据。跨 schema 回滚时用升级前备份恢复，不要直接把新库交给旧
镜像。升级前仍应先备份。

### 6.3 本地运行

```bash
cd backend
python -m venv .venv
.venv/bin/pip install -e ".[dev]"     # Windows: .venv\Scripts\pip install -e ".[dev]"
.venv/bin/python -m app.main           # Windows: .venv\Scripts\python -m app.main
```

默认数据目录 `backend/.data`，端口用 `MH_HUB_PORT`、`MH_INGEST_PORT`、
`MH_METRICS_PORT` 覆盖。

测试与前端构建：

```bash
cd backend && .venv/bin/python -m pytest -q
cd frontend && npm install && npm run build   # 产物在 frontend/out
```

### 6.4 文档索引

| 文档 | 内容 |
|---|---|
| [`docs/merlin-metrics-hub-CN.md`](docs/merlin-metrics-hub-CN.md) | 中文架构、数据模型、API、安全与路线图 |
| [`docs/merlin-metrics-hub-EN.md`](docs/merlin-metrics-hub-EN.md) | English architecture and design |
| [`docs/structure.md`](docs/structure.md) | 实际仓库结构、模块边界与测试布局 |
| [`deploy/README.md`](deploy/README.md) | 镜像、Helm、备份恢复、升级 |
| [`deploy/examples/prometheus-scrape.md`](deploy/examples/prometheus-scrape.md) | Prometheus 手动抓取详细指南 |
| [`deploy/examples/README.md`](deploy/examples/README.md) | Gitea、pull、probe、Grafana 示例 |

---

## 7. 已知边界

- 管理面默认无应用层登录；建议只在内网开放，并用 NetworkPolicy 限制来源。
- 单副本、`Recreate` + RWO 卷；不支持多副本热切换。
- pull/probe 只访问集群内免鉴权 HTTP 端点，受 SSRF 策略约束。
- RKE2 实机验收和真实 Gitea → 集群内 Hub 的端到端投递仍需在对应环境补做；本地 Docker 镜像与容器已实测。

## 许可证

[Apache-2.0](LICENSE)
