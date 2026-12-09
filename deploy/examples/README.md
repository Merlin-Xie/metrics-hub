# 接入示例

这些示例都在管理界面“新建 Receiver → 新建指标”中对应同样的字段；也可以直接用
`curl` 调用管理 API。把示例中的地址、Token、命名空间替换成你的环境。

## 1. Gitea Webhook（push）

1. 在 **Receivers → New receiver** 选择 `Push`，slug 例如 `gitea-jobs`。
   创建后会显示一次性的 `mh_...` Token，只展示这一次。
2. 在 Gitea 仓库或组织设置中新建 Webhook：
   - URL：`http://metrics-hub.monitoring.svc.cluster.local:8081/ingest/gitea-jobs`
   - HTTP Method：`POST`
   - Content Type：`application/json`
   - Authorization Header：`Bearer mh_...`
   - 事件：Workflow Job（或按需选择）
3. 新建指标 `gitea_job_duration_seconds`：
   - type `histogram`
   - buckets `[30, 60, 120, 300, 600, 1800]`
   - mapping：

```json
{
  "event_id": {
    "path": "$.workflow_job.id",
    "prefix": "gitea-job-",
    "extra": ["$.action", "$.workflow_job.status"]
  },
  "timestamp": {"path": "$.workflow_job.completed_at", "format": "iso8601"},
  "labels": [
    {"name": "repository", "path": "$.repository.full_name", "max_length": 64},
    {"name": "workflow", "path": "$.workflow_job.name", "max_length": 64},
    {"name": "runner_class", "path": "$.workflow_job.labels[0]", "default": "unknown", "max_length": 32},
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
```

4. 用“发送测试事件”或 Gitea 的 Redeliver 触发一次；在 Event Viewer 确认
   `accepted`，在 Series Explorer 查看 `gitea_job_duration_seconds`。

不要使用 `runner_name` 作为 label：Gitea 可能为每个 Job 临时创建 runner，每次运行
都会生成新 series，触发基数上限，并让 `increase()` 丢掉一次基线。`runner_class`
取自 `workflow_job.labels[0]`，是有限集合（如 `ubuntu-latest`、`ephemeral`）；
runner 名仍保留在 Event Viewer 的原始 payload 中。

`event_id.extra` 里的 `action`/`status` 是必须的：同一个 Job 会先发 `queued`、
再发 `waiting`/`in_progress`、最后发 `completed`；如果只使用
`workflow_job.id`，第二次状态会因为“同键不同 payload”收到
`409 idempotency_conflict`。现在每个状态有独立事件键，同一状态的重试仍会去重。

NetworkPolicy 只需要放行 Gitea 命名空间到 ingest 端口 8081；不要把它暴露到
公网。若 Gitea 无法访问集群 DNS，改用可路由的 Service/LoadBalancer 地址。

## 2. Pull（集群内快照）

目标必须是集群内可访问的免鉴权 JSON 端点（不支持自定义 Header、Basic/Bearer）。
适合把已有服务的 `/status` 转成 `instant` 指标。

Receiver `source_config`：

```json
{
  "url": "http://my-service.apps.svc.cluster.local:8080/status",
  "method": "GET",
  "interval_seconds": 60,
  "timeout_seconds": 5,
  "max_response_bytes": 262144
}
```

指标 `my_service_queue_depth`（instant gauge）：

```json
{
  "event_id": {"path": "$.queue.id", "prefix": "pull-"},
  "labels": [
    {"name": "queue", "path": "$.queue.name", "max_length": 64}
  ],
  "value": {"path": "$.queue.depth"}
}
```

Pull 每次成功都会累加 counter；如果目标返回的是快照，使用 `instant`，不要映射成
`counter`。

## 3. Probe（HTTP 可达性）

Receiver `source_config`：

```json
{
  "url": "http://my-service.apps.svc.cluster.local:8080/healthz",
  "method": "GET",
  "interval_seconds": 30,
  "timeout_seconds": 3,
  "expected_status": [200, 204]
}
```

不需要建指标；平台直接输出：

```prometheus
probe_success{receiver="my-service",target="http://..."} 1
probe_duration_seconds{receiver="my-service",target="http://..."} 0.012
probe_status_code{receiver="my-service",target="http://..."} 200
probe_last_check_timestamp_seconds{receiver="my-service",target="http://..."} 1796550000
```

保存时平台会校验目标地址：拒绝 loopback、链路本地/云元数据、组播与带 userinfo 的
URL；允许 RFC1918 与 ClusterIP。禁止重定向。

## 4. Grafana Dashboard

1. 让 Prometheus 抓取 `metrics-hub` Service 的 9090 端口。
2. Grafana → Dashboards → Import → 上传
   [`grafana-dashboard.json`](./grafana-dashboard.json)。
3. 选择 Prometheus 数据源；面板包含 Hub 存活、ingest 速率、probe 成功率、
   最后事件距今时间、每个指标序列数、最近备份时间。

## 5. Prometheus 抓取配置

完整的手动修改步骤、selector/namespace 排查和常见错误见
[prometheus-scrape.md](./prometheus-scrape.md)。

抓取配置属于 Prometheus，不属于 Metrics Hub 的 Pod。**不要用 init container
去改 Prometheus 配置**：init container 只在 Pod 启动时跑一次，拿不到 Prometheus
的配置卷，也会被 Operator/ConfigMap 重载覆盖。按环境选下面一种。

### 5.1 Prometheus Operator（推荐）

Chart 已内置 `ServiceMonitor`，打开即可：

```yaml
# metrics-hub values.yaml
serviceMonitor:
  enabled: true
  interval: 30s
  scrapeTimeout: 10s
  labels:
    release: kube-prometheus-stack   # 与 Prometheus 的 serviceMonitorSelector 匹配
```

如果 Prometheus 的 `serviceMonitorSelectorNilUsesHelmValues=false` 且 selector
为空，可以省略 `labels`。安装后确认 ServiceMonitor 已被选中：

```bash
kubectl get servicemonitor -n monitoring metrics-hub
kubectl get prometheus -n monitoring -o jsonpath='{.items[0].spec.serviceMonitorSelector}'
```

### 5.2 原生 Prometheus（无 Operator）

把下面的 job 合并到 Prometheus 自己的 `prometheus.yml`，然后 reload：

```yaml
scrape_configs:
  - job_name: merlin-metrics-hub
    scrape_interval: 30s
    scrape_timeout: 10s
    metrics_path: /metrics
    static_configs:
      - targets:
          - metrics-hub-metrics.monitoring.svc.cluster.local:9090
```

目标 Service 名为 `<release>-metrics`，端口 `9090`；默认 release 是
`metrics-hub`，命名空间按实际部署替换。Hub 的 `/metrics` 不鉴权、只读，
Prometheus 不需要携带 Token。

使用 kube-prometheus-stack 时，也可以把这段放进 `additionalScrapeConfigs`
对应的 Secret，而不是直接改主配置。
