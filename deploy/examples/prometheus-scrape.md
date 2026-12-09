# Prometheus 抓取配置指南（手动修改）

本文面向已经部署 Metrics Hub、需要让现有 Prometheus 抓取 `/metrics` 的运维人员。
抓取配置必须写在 **Prometheus 一侧**；Metrics Hub 只负责暴露只读的 9090 端口，
不提供 Prometheus 配置接口。不要用 init container 改 Prometheus 配置：它只在
Pod 启动时执行一次，无法可靠地修改配置卷，也会被 Operator/ConfigMap 更新覆盖。

Metrics Hub 默认暴露：

```text
Service:  <release>-metrics
Namespace: <release 所在命名空间>
Port:     9090
Path:     /metrics
Auth:     无（只读）
```

例如 release 为 `metrics-hub`、命名空间为 `monitoring`：

```text
http://metrics-hub-metrics.monitoring.svc.cluster.local:9090/metrics
```

---

## 0. 先确认 Hub 的 Service

```bash
kubectl get svc -n <namespace> <release>-metrics
kubectl get endpoints -n <namespace> <release>-metrics
```

期望看到 `9090/TCP`，且 endpoints 至少有一个 Pod IP。若 endpoints 为空，先检查
Hub Pod 是否 Ready、Service selector 是否匹配：

```bash
kubectl get pods -n <namespace> -l app.kubernetes.io/name=metrics-hub
kubectl describe svc -n <namespace> <release>-metrics
```

从集群内临时 Pod 验证（把地址和命名空间替换成实际值）：

```bash
kubectl run curl --rm -it --restart=Never --image=curlimages/curl -- \
  curl -fsS http://metrics-hub-metrics.monitoring.svc.cluster.local:9090/metrics | head
```

看到 `metrics_hub_up 1` 说明网络和端口都正常。

---

## 1. 方案 A：Prometheus Operator（推荐）

适用于 kube-prometheus-stack、Prometheus Operator 或任何会监听 `ServiceMonitor`
的 Prometheus。Chart 已经包含 `ServiceMonitor` 模板，只需要打开并匹配 selector。

### 1.1 确认 CRD 存在

```bash
kubectl get crd servicemonitors.monitoring.coreos.com
```

如果没有这个 CRD，不要启用 `serviceMonitor.enabled`，否则 `helm install/upgrade`
会报 `no matches for kind "ServiceMonitor"`。改用方案 B 或 C。

### 1.2 配置 Hub Chart

在 Hub 的 values 中打开：

```yaml
serviceMonitor:
  enabled: true
  interval: 30s
  scrapeTimeout: 10s
  labels:
    release: kube-prometheus-stack
```

`labels` 必须匹配 Prometheus 的 `serviceMonitorSelector`。kube-prometheus-stack
常见的两种写法：

- 默认 `serviceMonitorSelectorNilUsesHelmValues: true`：selector 是
  `release: <prometheus-release>`，所以给 Hub 的 ServiceMonitor 加
  `release: <prometheus-release>`。
- 已经设置 `serviceMonitorSelectorNilUsesHelmValues: false` 且
  `serviceMonitorSelector: {}`：可以省略 `labels`。

升级：

```bash
helm upgrade --install metrics-hub deploy/helm/metrics-hub \
  --namespace monitoring --create-namespace \
  -f my-values.yaml
```

检查生成的 ServiceMonitor：

```bash
kubectl get servicemonitor -n monitoring metrics-hub -o yaml
```

### 1.3 检查 Prometheus 的 selector 和 namespace

Prometheus 只会在自己允许的命名空间中查找 ServiceMonitor。查看：

```bash
kubectl get prometheus -n monitoring -o yaml | \
  grep -A5 -E 'serviceMonitorSelector|serviceMonitorNamespaceSelector'
```

如果 Hub 不在 Prometheus 允许的命名空间里，二选一：

- 把 Hub 安装到 Prometheus 允许的命名空间；
- 或在 Prometheus 配置中放宽 `serviceMonitorNamespaceSelector`。

kube-prometheus-stack 的 values 示例（按需选择一种，不要同时放开所有权限）：

```yaml
prometheus:
  prometheusSpec:
    # 选择所有命名空间中的 ServiceMonitor；仅建议在受控集群使用
    serviceMonitorNamespaceSelector: {}
    # 或者只匹配 Hub 所在命名空间
    # serviceMonitorNamespaceSelector:
    #   matchLabels:
    #     kubernetes.io/metadata.name: ci
    serviceMonitorSelector:
      matchLabels:
        release: kube-prometheus-stack
```

改完后 Operator 会自动更新 Prometheus 配置，通常不需要重启 Prometheus。

### 1.4 验证

```bash
# ServiceMonitor 是否出现
kubectl get servicemonitor -n <namespace> <release>

# Prometheus 是否发现 target
kubectl port-forward -n monitoring svc/prometheus-operated 9090:9090
curl -s 'http://127.0.0.1:9090/api/v1/targets?state=active' | \
  grep -o 'merlin-metrics-hub' | head
```

在 Prometheus UI 的 **Status → Targets** 中应看到类似：

```text
job="metrics-hub-metrics"        # 实际值以 Targets 页面为准
endpoint="metrics"
namespace="monitoring"
service="metrics-hub-metrics"
```

不同 Operator 版本生成的 `job` 标签可能带命名空间/ServiceMonitor 前缀，不要照抄
本例的 `job` 值；先在 Targets 页面确认实际标签。查询：

```promql
up{job=~".*metrics-hub.*"}       # 或在 PromQL 中换成实际 job
metrics_hub_up
metrics_hub_build_info
```

---

## 2. 方案 B：原生 Prometheus 配置文件

适用于二进制、systemd、Docker 或自行管理的 Prometheus。直接编辑
`prometheus.yml`，把 job 加到 `scrape_configs` 下。

### 2.1 最小配置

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

说明：

- 这是要合并到已有 `scrape_configs` 列表中的片段；`prometheus.yml` 只能有一个顶层
  `scrape_configs:`，不要重复写。
- `targets` 必须是 Service 的 DNS 名和 **9090** 端口，不是 8080/8081。
- `metrics_path` 默认就是 `/metrics`，写上更直观。
- `labels` 是附加到该 target 的标签，不要覆盖 `job`/`instance`；Prometheus 会自动
  生成 `instance="<target>"`、`job="merlin-metrics-hub"`。
- 不要设置 `honor_labels: true`。Hub 自己管理指标标签；打开后可能与 Prometheus
  的 `job`/`instance` 冲突，造成序列合并异常。
- 如果 Prometheus 不在集群内，把 target 换成可路由的 Service/LoadBalancer
  地址；不要为了抓取把 9090 直接暴露到公网。

### 2.2 多个 Hub 实例

每个 release 的 Service 名不同，分别加 target 或拆成多个 job：

```yaml
scrape_configs:
  - job_name: merlin-metrics-hub
    scrape_interval: 30s
    static_configs:
      - targets:
          - metrics-hub-metrics.monitoring.svc.cluster.local:9090
        labels:
          cluster: prod
          hub: primary
      - targets:
          - metrics-hub-dr-metrics.monitoring.svc.cluster.local:9090
        labels:
          cluster: dr
          hub: secondary
```

不要用同一个 job 重复抓同一个 target，否则会出现重复样本。

### 2.3 校验并 reload

先用 `promtool` 校验，避免把 Prometheus 改挂：

```bash
promtool check config /etc/prometheus/prometheus.yml
```

按部署方式 reload：

```bash
# systemd（以实际 unit 名为准）
sudo systemctl reload prometheus

# 或发送 HUP
sudo kill -HUP "$(pidof prometheus)"

# Docker
docker kill --signal=HUP prometheus

# 启用了 --web.enable-lifecycle 时
curl -X POST http://127.0.0.1:9090/-/reload
```

如果 reload 没有生效，检查 Prometheus 启动参数、配置路径和进程日志。

### 2.4 Kubernetes 中的原生 Prometheus

如果 Prometheus 配置来自 ConfigMap：

```bash
kubectl get configmap -n monitoring <prometheus-config> -o yaml
```

修改 `prometheus.yml` 的 `scrape_configs` 后：

```bash
kubectl apply -f prometheus-configmap.yaml
```

普通 Prometheus 不会自动监听 ConfigMap 变化，需要：

- 重启 Prometheus Pod；或
- 使用 `configmap-reload` sidecar 触发 `/-/reload`。

只重启 Pod 不会重新读取已挂载的 ConfigMap 时，检查挂载方式（`subPath` 挂载不会
自动更新，通常需要重建 Pod）。

---

## 3. 方案 C：kube-prometheus-stack 的 additionalScrapeConfigs

如果不想创建 `ServiceMonitor`，但使用 kube-prometheus-stack，可以把静态 job 放进
额外的 Secret。Secret 的内容是 **scrape_configs 列表本身**，不要带
`scrape_configs:` 顶层键。

### 3.1 创建 Secret

`prometheus-additional.yaml`：

```yaml
- job_name: merlin-metrics-hub
  scrape_interval: 30s
  scrape_timeout: 10s
  metrics_path: /metrics
  static_configs:
    - targets:
        - metrics-hub-metrics.monitoring.svc.cluster.local:9090
      labels:
        cluster: prod
        component: metrics-hub
```

```bash
kubectl create secret generic additional-scrape-configs \
  --from-file=prometheus-additional.yaml \
  -n monitoring
```

Secret 必须与 Prometheus 实例在同一个命名空间；`additionalScrapeConfigs` 只按
name/key 引用，不会跨命名空间查找。

### 3.2 让 Prometheus 引用 Secret

```yaml
prometheus:
  prometheusSpec:
    additionalScrapeConfigs:
      name: additional-scrape-configs
      key: prometheus-additional.yaml
```

升级 kube-prometheus-stack 后，Operator 会生成对应配置并 reload。Secret 更新后
通常也会被监听；如果没生效，检查 Operator 日志和 Prometheus 的
`additionalScrapeConfigs` 引用。

---

## 4. 抓取结果验证

无论用哪种方案，按顺序检查：

### 4.1 Prometheus target 状态

Prometheus UI → **Status → Targets**，或 API：

```bash
curl -s http://127.0.0.1:9090/api/v1/targets?state=active | jq \
  '.data.activeTargets[] | select(.labels.job|test("metrics-hub")) |
   {scrapeUrl, health, lastError}'
```

期望：

```json
{
  "scrapeUrl": "http://metrics-hub-metrics.monitoring.svc.cluster.local:9090/metrics",
  "health": "up",
  "lastError": ""
}
```

### 4.2 关键查询

```promql
up{job=~".*metrics-hub.*"}          # 原生 Prometheus 时通常是 job="merlin-metrics-hub"
scrape_duration_seconds{job=~".*metrics-hub.*"}
scrape_samples_scraped{job=~".*metrics-hub.*"}
metrics_hub_up
metrics_hub_build_info
metrics_hub_series
```

- `up == 1`：抓取成功。
- `metrics_hub_up 1`：Hub 进程存活。
- `metrics_hub_build_info`：确认版本和 revision。
- 业务指标需要先在 Hub 中创建 Receiver/Metric 并成功接入事件；空 Hub 只有自监控
  指标。

### 4.3 常见问题

| 现象 | 排查 |
|---|---|
| `up == 0`，`connection refused` | Service/端口错误，或 Hub Pod 未 Ready |
| `no such host` | 用了错误的 Service 名/命名空间；确认 `<release>-metrics` |
| `context deadline exceeded` | `scrape_timeout` 太小或网络策略丢包；先设 10s |
| Target 出现但无业务指标 | Hub 没有事件、指标被禁用，或 `/metrics` 里本来就没有 |
| ServiceMonitor 不生效 | `serviceMonitorSelector` 不匹配、命名空间不允许、CRD 未安装 |
| CRD 未安装导致 Helm 失败 | 关闭 `serviceMonitor.enabled`，改用方案 B/C |
| 重复序列 | 同一 target 被两个 job 或两个 ServiceMonitor 抓取 |
| 改了配置但 Prometheus 没变 | 没有 reload；ConfigMap `subPath` 不会热更新 |

### 4.4 NetworkPolicy

Hub Chart 的 `networkPolicy.metrics` 控制 9090 的入站来源。若启用了 NetworkPolicy，
需要允许 Prometheus 所在命名空间访问 Hub 的 9090，例如：

```yaml
networkPolicy:
  enabled: true
  metrics:
    - from:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: monitoring
      port: 9090
```

如果 Prometheus 与 Hub 不在同一集群，或使用外部抓取，改为具体 CIDR/命名空间，
不要直接放开 `0.0.0.0/0`。Hub 的 9090 只读但不鉴权。

---

## 5. 安全建议

- 只暴露 9090 给 Prometheus；不要暴露 8080（管理 API）和 8081（ingest）。
- 不要把 9090 配到公网 Ingress；需要远程抓取时用 VPN、NetworkPolicy 或
  `kubectl port-forward` 做临时排查。
- `/metrics` 不携带 Token，也不应通过抓取路径传递 Token。
- 抓取间隔建议 30s；Hub 的 `/metrics` 只读内存，正常抓取在毫秒级。
- 保留 `honor_labels: false`，避免 Hub 标签与 Prometheus 标签冲突。

---

## 6. 快速选择

| 环境 | 推荐方式 |
|---|---|
| kube-prometheus-stack / Prometheus Operator | 方案 A：`serviceMonitor.enabled=true` |
| 原生 Prometheus，能改 `prometheus.yml` | 方案 B：加 `scrape_configs` |
| kube-prometheus-stack，不想建 ServiceMonitor | 方案 C：`additionalScrapeConfigs` Secret |
| 本地临时验证 | `kubectl port-forward` + `curl`，不要改生产配置 |
