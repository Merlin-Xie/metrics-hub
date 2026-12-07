# Merlin Metrics Hub
## 技术架构与系统设计文档

**项目定位：** Dynamic Prometheus Metrics Exporter  
**版本：** v0.1.0  
**部署环境：** Kubernetes / RKE2  
**核心技术：** Next.js、FastAPI、SQLite、Prometheus  
**设计原则：** Lightweight、Dynamic、Self-hosted、Prometheus Native

---

# 1. 项目概述

## 1.1 项目背景

在自托管基础设施和应用开发过程中，不同服务会产生大量具有监控价值的数据，例如：

- Gitea Actions 的 Workflow 和 Job 执行状态。
- Gitea Runner 的运行状态和任务数量。
- 应用部署成功率、部署耗时。
- 自动化脚本的执行次数和异常次数。
- 自研应用的业务统计数据。

这些数据通常通过 Webhook、HTTP API 或其他方式产生，但并不一定提供 Prometheus 原生 Metrics 接口。

传统解决方案需要针对每一种数据源开发独立 Exporter，增加开发和维护成本。

Merlin Metrics Hub 希望通过可视化配置解决这个问题。

## 1.2 项目目标

构建一个轻量级、可配置的动态 Prometheus Metrics Exporter。

用户通过 WebUI 创建数据接收器，定义 JSON 数据结构、字段映射、指标类型和统计规则。

平台自动完成：

1. 创建独立数据接收端点。
2. 接收并验证外部 JSON 数据。
3. 根据配置执行字段映射和数据转换。
4. 执行累计、状态更新和时间窗口聚合。
5. 将处理结果注册为 Prometheus Metrics。
6. 通过固定 `/metrics` 接口向 Prometheus 暴露指标。

新增数据源和指标时，不需要修改 Prometheus 配置，也不需要重启服务。

## 1.3 非目标

第一阶段不计划实现：

- 替代 Prometheus 的时序数据库。
- 替代 Grafana 的可视化能力。
- 通用日志存储和日志检索。
- 完整的 OpenTelemetry Collector 替代品。
- 分布式多实例指标同步。
- 复杂的数据流编排系统。

---

# 2. 总体架构

## 2.1 系统架构

```text
                Management Plane
        ┌────────────────────────────┐
        │          Next.js           │
        │          WebUI             │
        └─────────────┬──────────────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │        FastAPI API         │
        │                            │
        │  Receiver Management       │
        │  Metric Schema Management  │
        │  Mapping Configuration     │
        │  Token Management          │
        └─────────────┬──────────────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │          SQLite            │
        │                            │
        │  Configuration             │
        │  Receiver Definitions      │
        │  Metric Definitions        │
        │  Persistent Aggregates     │
        │  Event Journal             │
        └────────────────────────────┘

                  Data Plane

 Gitea ───────┐
 Runner ──────┤
 Applications ├── HTTP POST
 Scripts ─────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │      Metrics Receiver      │
        │                            │
        │ Authentication             │
        │ Validation                 │
        │ Deduplication              │
        └─────────────┬──────────────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │       Data Processor       │
        │                            │
        │ JSON Mapping               │
        │ Type Conversion            │
        │ Aggregation                │
        │ Window Calculation         │
        └─────────────┬──────────────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │       Metric Runtime       │
        │                            │
        │ Dynamic Registry           │
        │ In-memory Metric State     │
        │ State Recovery             │
        └─────────────┬──────────────┘
                      │
                      ▼
             GET /metrics
                      │
                      ▼
                 Prometheus
                      │
                      ▼
                   Grafana
```

## 2.2 核心设计原则

### 固定 Prometheus 抓取出口

所有动态创建的指标共用一个固定出口：

`http://metrics-hub.monitoring.svc.cluster.local:9090/metrics`

Prometheus 只需要配置一次 Scrape Job。

新增接收器、指标和 JSON 映射不影响 Prometheus 配置。

### 管理面与数据面分离

管理面负责创建和修改配置。

数据面负责接收数据、转换数据和输出指标。

管理面不需要对外开放，数据面通过 Kubernetes ClusterIP 提供内部访问。

---

# 3. Kubernetes 部署设计

## 3.1 网络架构

平台不创建 Ingress，不暴露 NodePort 和 LoadBalancer。

采用两个 Kubernetes Service：

| Service | 端口 | 用途 | 访问范围 |
|---|---:|---|---|
| metrics-hub | 8080 | WebUI、管理 API、数据接收 | 集群内部 |
| metrics-hub-exporter | 9090 | Prometheus Metrics | 集群内部 |

WebUI 通过本地端口转发访问：

```bash
kubectl -n monitoring port-forward \
  svc/metrics-hub 8080:8080
```

浏览器访问：

```text
http://localhost:8080
```

数据接收地址：

```text
http://metrics-hub.monitoring.svc.cluster.local:8080/ingest/{receiver_id}
```

Prometheus 抓取地址：

```text
metrics-hub-exporter.monitoring.svc.cluster.local:9090
```

## 3.2 Gitea Webhook 配置

Gitea 可以直接访问 Kubernetes 内部 Service DNS。

例如：

```text
http://metrics-hub.monitoring.svc.cluster.local:8080/ingest/gitea-actions
```

不需要公网 DNS、Ingress 或公网 IP。

需要注意：

- Gitea 所在 Pod 必须能够访问目标 Service。
- NetworkPolicy 不能阻止访问。
- Gitea Webhook 的 SSRF 安全策略需要允许指定的内部接收地址。
- 接收端必须验证 API Token 或签名。
- 不建议关闭全部 SSRF 防护。

## 3.3 Prometheus 配置

只需要配置一次：

```yaml
scrape_configs:
  - job_name: metrics-hub
    scrape_interval: 15s
    static_configs:
      - targets:
          - metrics-hub-exporter.monitoring.svc.cluster.local:9090
```

建议直接通过现有 Prometheus Helm Chart 的 `additionalScrapeConfigs` 配置。

不需要为每个新指标创建新的 Prometheus 探针。

第一版不需要额外的 InitContainer。如果后续需要自动生成 Prometheus 抓取配置，再考虑引入初始化逻辑。

## 3.4 持久化

SQLite 数据库使用 Longhorn PVC。

建议初始配置：

| 项目 | 建议 |
|---|---|
| PVC | 1Gi |
| StorageClass | 现有 SSD StorageClass |
| Access Mode | ReadWriteOnce |
| SQLite Mode | WAL |
| Runtime | 单副本 |
| Backup | 定期 SQLite 在线备份 |

数据量较小时，1Gi 已经足够作为初始容量。

---

# 4. 技术选型

| 模块 | 技术 | 说明 |
|---|---|---|
| WebUI | Next.js | 管理界面 |
| Backend | FastAPI | 管理 API 和数据接收 |
| Database | SQLite | 配置及持久化状态 |
| ORM | SQLAlchemy | 数据模型 |
| Migration | Alembic | Schema 迁移 |
| Metrics | prometheus-client | Prometheus 指标注册和输出 |
| JSON Mapping | JSONPath | 字段映射 |
| Frontend UI | Tailwind CSS + shadcn/ui | 管理界面组件 |
| Deployment | Helm | Kubernetes 部署 |
| Monitoring | Prometheus | 指标抓取 |
| Visualization | Grafana | 数据可视化 |

## 4.1 SQLite 设计

使用 SQLite WAL 模式：

```sql
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
```

数据库连接建议：

- 使用单个逻辑写入队列。
- 写入操作采用事务。
- 对高频事件进行批量提交。
- 读取操作允许并发。
- 不在 Prometheus 抓取请求中执行复杂数据库查询。

SQLite 不需要 Redis 或 PostgreSQL 作为前置依赖。

## 4.2 运行模式

第一阶段采用单副本架构：

```yaml
replicaCount: 1
```

理由：

1. SQLite 不适合多个 Pod 共享并发写入。
2. 内存指标状态由单个 Runtime 管理。
3. 可以避免分布式指标同步。
4. 资源消耗更低。
5. 更容易保证事件顺序和去重一致性。

未来如果需要横向扩展，再考虑独立状态存储或分片架构。

---

# 5. 核心功能设计

## 5.1 Receiver 管理

每个 Receiver 是一个独立的数据接收器。

用户可以通过 WebUI 创建、修改、启用、禁用和删除 Receiver。

Receiver 基础属性：

| 字段 | 说明 |
|---|---|
| id | 唯一标识 |
| name | 接收器名称 |
| description | 描述 |
| path | 接收路径 |
| auth_type | 认证类型 |
| token_hash | Token 哈希 |
| content_type | 数据格式 |
| enabled | 是否启用 |
| created_at | 创建时间 |
| updated_at | 更新时间 |

示例：

```text
Receiver: Gitea Actions
Endpoint: /ingest/gitea-actions
Method: POST
Content-Type: application/json
Authentication: Bearer Token
```

每个 Receiver 使用独立 Token。

## 5.2 JSON Mapping

这是平台最核心的功能。

用户可以将 JSON 字段映射到 Prometheus Metric。

示例输入：

```json
{
  "repository": "myproject",
  "workflow": "build",
  "branch": "main",
  "status": "success",
  "duration": 126.5
}
```

映射配置：

| JSON Path | 目标字段 | 类型 |
|---|---|---|
| $.repository | repository | Label |
| $.workflow | workflow | Label |
| $.branch | branch | Label |
| $.status | status | Enum |
| $.duration | duration_seconds | Value |

支持的字段类型：

- Value：数值指标。
- Label：Prometheus 标签。
- Enum：枚举状态。
- Timestamp：事件时间。
- Boolean：布尔值转换。

建议第一版只支持常见 JSONPath 语法，避免引入过于复杂的动态表达式引擎。

## 5.3 Metric Definition

每个 Metric 由以下配置组成：

| 字段 | 说明 |
|---|---|
| name | Prometheus 指标名称 |
| help | 指标描述 |
| type | Gauge / Counter / Histogram |
| unit | 单位 |
| value_mapping | 数值映射规则 |
| labels | 标签定义 |
| aggregation | 聚合规则 |
| enabled | 启用状态 |

支持三种核心指标：

### Gauge

表示当前状态，可以增加、减少或覆盖。

例如：

```prometheus
gitea_runner_busy{runner="runner-01"} 1
```

### Counter

表示单调递增的累计值。

例如：

```prometheus
gitea_jobs_total{status="success"} 128
```

### Histogram

用于记录数值分布。

例如：

```prometheus
gitea_job_duration_seconds_bucket{le="60"} 12
gitea_job_duration_seconds_bucket{le="120"} 28
gitea_job_duration_seconds_bucket{le="+Inf"} 35
```

Histogram 的 Bucket 可以由用户配置，也可以提供默认值。

第一版暂不开放 Summary，避免不必要的复杂度。

---

# 6. 数据统计模式

平台将统计模式分为三类。

## 6.1 Instant：瞬时状态

每次收到新数据后覆盖对应指标值。

适用场景：

- 当前 Runner 是否忙碌。
- 当前在线设备数量。
- 当前运行中的 Job 数量。
- 服务状态。

示例：

```json
{
  "runner": "runner-01",
  "busy": 1
}
```

输出：

```prometheus
gitea_runner_busy{runner="runner-01"} 1
```

相同 Label 组合下，后续数据更新旧值。

## 6.2 Cumulative：累计统计

每次接收到有效事件后，对指标进行累加或分布更新。

适用场景：

- Job 总执行次数。
- 成功和失败次数。
- 部署次数。
- 错误发生次数。
- Job 执行耗时分布。

示例：

```json
{
  "status": "success"
}
```

输出：

```prometheus
gitea_jobs_total{status="success"} 128
```

Counter 必须保证单调递增。

如果数据源会重复发送同一个事件，平台必须通过事件 ID 或幂等键避免重复累计。

## 6.3 Windowed：时间窗口统计

针对一定时间范围内的事件执行统计。

适用场景：

- 最近 24 小时的任务数量。
- 最近 7 天的部署次数。
- 最近 7 天的失败次数。
- 最近一小时的异常事件数量。

示例：

```prometheus
gitea_jobs_last_7d{status="success"} 82
```

与 Counter 不同，时间窗口统计可以增加或减少。

建议内部使用事件时间进行计算，而不是仅依赖接收时间。

第一版支持：

- 1 分钟
- 5 分钟
- 15 分钟
- 1 小时
- 24 小时
- 7 天
- 自定义窗口

时间窗口通过 SQLite 保存事件或时间桶聚合数据。

为了减少计算开销，采用时间桶预聚合，而不是每次查询都扫描全部历史事件。

---

# 7. 事件顺序与幂等性

这是保证指标正确性的关键模块。

## 7.1 重复事件处理

不同 Webhook 可能因为网络问题被重复投递。

建议支持：

```json
{
  "event_id": "gitea-run-12345",
  "timestamp": 1796550000,
  "status": "completed"
}
```

平台通过以下字段识别重复事件：

- receiver_id
- event_id

同一 Receiver 内的 event_id 应当唯一。

数据库建立唯一约束。

重复事件不再重复更新 Counter 和 Windowed 统计。

## 7.2 事件乱序处理

例如 Runner 状态变化：

```text
10:00:00 busy = 1
10:00:05 busy = 0
10:00:03 busy = 1
```

第三条事件虽然最后到达，但时间上早于第二条。

不能直接覆盖最新状态。

建议每个状态型指标保存：

- 当前值。
- 最后事件时间。
- 最后事件版本或序列号。

更新时执行：

```text
if incoming_timestamp > current_timestamp:
    update_state()
else:
    ignore_stale_event()
```

如果数据源能够提供递增版本号，优先使用版本号。

对于没有可靠时间戳的来源，应该明确采用接收顺序，并允许配置来源级别的顺序策略。

## 7.3 数据源重试

建议 HTTP 接收接口提供：

- 2xx：成功接收并提交。
- 400：数据格式或 Schema 错误。
- 401：Token 错误。
- 404：Receiver 不存在。
- 409：幂等键冲突但内容不一致。
- 422：数据映射或验证失败。
- 429：请求频率超过限制。
- 500：内部错误。

对于已成功提交的重复事件，可以返回 200，并标记为重复接收。

---

# 8. SQLite 数据模型

第一版建议建立以下表。

## 8.1 receivers

保存接收器信息。

```text
receivers
├── id
├── name
├── description
├── path
├── auth_type
├── token_hash
├── content_type
├── enabled
├── created_at
└── updated_at
```

## 8.2 metric_definitions

保存指标定义。

```text
metric_definitions
├── id
├── receiver_id
├── name
├── help
├── type
├── unit
├── mapping_config
├── aggregation_config
├── enabled
├── version
├── created_at
└── updated_at
```

mapping_config 和 aggregation_config 使用 JSON 保存。

## 8.3 event_journal

保存需要恢复和统计的事件。

```text
event_journal
├── id
├── receiver_id
├── event_id
├── event_timestamp
├── received_at
├── payload
├── processed
└── created_at
```

建议建立：

```sql
CREATE UNIQUE INDEX idx_event_dedup
ON event_journal(receiver_id, event_id);
```

## 8.4 metric_state

保存可恢复的指标状态。

```text
metric_state
├── id
├── metric_id
├── label_hash
├── label_values
├── current_value
├── last_event_timestamp
├── updated_at
└── version
```

## 8.5 metric_windows

保存时间窗口统计数据。

```text
metric_windows
├── id
├── metric_id
├── label_hash
├── window_start
├── bucket_value
├── updated_at
└── version
```

通过时间桶聚合支持滑动窗口查询。

---

# 9. Runtime 设计

## 9.1 动态 Registry

平台需要实现一个由数据库配置驱动的 Metric Registry。

启动流程：

1. 加载所有启用的 Receiver。
2. 加载 Metric Definitions。
3. 初始化 Prometheus Collector。
4. 从 SQLite 恢复 Metric State。
5. 恢复时间窗口聚合状态。
6. 启动 HTTP 接收服务。
7. 启动 `/metrics` 出口。

指标配置发生变化时，Runtime 动态更新注册表。

不能依赖重新启动 Pod 才加载新增指标。

## 9.2 指标更新

数据处理流程：

```text
HTTP Request
     |
     v
Authentication
     |
     v
JSON Validation
     |
     v
Idempotency Check
     |
     v
JSON Mapping
     |
     v
Aggregation
     |
     v
SQLite Transaction
     |
     v
Update Runtime State
     |
     v
HTTP 200
```

建议先完成数据库事务，再更新内存指标状态，确保返回成功时数据已经可靠提交。

## 9.3 Prometheus 抓取

`/metrics` 只读取 Runtime 中的内存状态。

不在每次 Scrape 时执行复杂的 SQL 查询。

这样可以：

- 降低 SQLite 读取压力。
- 减少抓取延迟。
- 保证指标输出稳定。
- 避免 Prometheus 抓取影响接收性能。

---

# 10. 管理 WebUI 设计

## 10.1 Dashboard

显示：

- Receiver 总数。
- 活跃 Receiver 数。
- 已注册 Metric 数。
- 今日接收事件数量。
- 最近接收错误数量。
- 最近数据接收时间。
- Runtime 状态。
- SQLite 数据库状态。

## 10.2 Receiver Management

支持：

- 创建 Receiver。
- 编辑 Receiver。
- 删除 Receiver。
- 启用和禁用。
- Token 生成和轮换。
- 查看接收地址。
- 查看接收记录。
- 测试数据发送。

## 10.3 Metric Builder

提供可视化指标配置：

- Metric Name。
- Help。
- Metric Type。
- JSON Path。
- Label Mapping。
- Unit。
- Aggregation Mode。
- Window Duration。
- Histogram Buckets。

建议使用表单和 JSON 配置双模式。

初级用户通过表单配置，高级用户可以直接编辑 JSON Schema。

## 10.4 Data Preview

在保存配置之前，用户可以提交测试 JSON。

平台实时显示：

1. JSON 解析结果。
2. 字段映射结果。
3. 指标名称。
4. 标签组合。
5. 预计输出的 Prometheus 格式。

这样可以显著降低配置错误率。

---

# 11. API 设计

## 11.1 管理 API

```text
GET    /api/v1/receivers
POST   /api/v1/receivers
GET    /api/v1/receivers/{id}
PUT    /api/v1/receivers/{id}
DELETE /api/v1/receivers/{id}

POST   /api/v1/receivers/{id}/rotate-token
POST   /api/v1/receivers/{id}/test

GET    /api/v1/metrics
POST   /api/v1/metrics
PUT    /api/v1/metrics/{id}
DELETE /api/v1/metrics/{id}

GET    /api/v1/events
GET    /api/v1/runtime/status
GET    /api/v1/health
```

## 11.2 数据接收 API

```text
POST /ingest/{receiver_id}
```

认证：

```http
Authorization: Bearer <TOKEN>
Content-Type: application/json
```

## 11.3 Prometheus API

```text
GET /metrics
```

使用 Prometheus 标准文本格式。

第一版不需要自定义 PromQL API。

---

# 12. 安全设计

虽然平台不对公网开放，但仍然需要基本安全保护。

1. 每个 Receiver 使用独立 Token。
2. SQLite 只保存 Token 哈希。
3. WebUI 通过 Port-forward 访问。
4. 管理 API 仅允许管理访问。
5. 数据接收 API 仅允许指定的集群内工作负载访问。
6. 使用 Kubernetes NetworkPolicy 限制访问来源。
7. 限制请求体大小。
8. 限制单个 Receiver 的请求频率。
9. 限制 Label 数量和 Label Value 长度。
10. 禁止任意用户输入直接成为 Metric Name。
11. 禁止高基数标签。
12. 不记录敏感 Token 和完整认证请求头。

Port-forward 是管理访问方式，不应当被视为完整的身份认证机制。

---

# 13. 资源与性能设计

第一阶段目标是极致轻量。

建议初始资源限制：

| 资源 | Request | Limit |
|---|---:|---:|
| CPU | 50m | 500m |
| Memory | 64Mi | 256Mi |
| Storage | 1Gi PVC | — |

以上是初始资源预算，不是实测性能承诺。

优化方向：

- 单进程 Runtime。
- SQLite WAL。
- 内存 Metric State。
- 批量事件写入。
- 时间桶聚合。
- 定期清理过期事件。
- 避免每次 Scrape 访问数据库。
- 限制指标和标签基数。

建议先使用单进程 FastAPI + Uvicorn，不要在第一阶段引入 Celery、RabbitMQ、Redis 等额外组件。

---

# 14. 部署与恢复

## 14.1 Helm 部署

建议 Chart 结构：

```text
charts/metrics-hub/
├── Chart.yaml
├── values.yaml
└── templates/
    ├── deployment.yaml
    ├── service.yaml
    ├── pvc.yaml
    ├── configmap.yaml
    ├── secret.yaml
    ├── serviceaccount.yaml
    └── networkpolicy.yaml
```

第一版不需要额外的 Kubernetes Operator。

## 14.2 SQLite 备份

建议使用 SQLite Online Backup API 或 `VACUUM INTO` 创建一致性备份。

不要直接在 WAL 模式下只复制主数据库文件而忽略 WAL 文件。

建议：

- 每日备份。
- 保留最近 7～14 份。
- 支持手动备份。
- 支持手动恢复。
- 备份时记录数据库版本。

## 14.3 重启恢复

Pod 启动后：

1. 检查数据库完整性。
2. 读取配置。
3. 加载事件去重记录。
4. 恢复 Counter。
5. 恢复 Gauge。
6. 恢复 Histogram 状态。
7. 恢复时间窗口统计。
8. 启动 Prometheus Exporter。

注意：Gauge 的状态恢复必须保留最后事件时间，避免旧事件覆盖新状态。

---

# 15. 开发路线

## Phase 1：核心引擎

目标：完成最小可用 Metrics Hub。

- [ ] FastAPI 项目初始化。
- [ ] SQLite 数据库。
- [ ] Receiver CRUD。
- [ ] Metric Definition CRUD。
- [ ] JSON Path 映射。
- [ ] Gauge。
- [ ] Counter。
- [ ] Histogram。
- [ ] 固定 `/metrics`。
- [ ] 基础 Token 认证。

验收标准：

能够创建一个 Receiver，发送 JSON，Prometheus 能够抓取转换后的指标。

## Phase 2：动态管理 WebUI

- [ ] Next.js 项目初始化。
- [ ] Dashboard。
- [ ] Receiver 管理。
- [ ] Metric Builder。
- [ ] JSON Mapping Editor。
- [ ] Token 管理。
- [ ] 测试数据发送。
- [ ] Prometheus 输出预览。

验收标准：

无需修改代码，即可通过 WebUI 新建和管理指标。

## Phase 3：可靠性

- [ ] SQLite WAL。
- [ ] Event Journal。
- [ ] 幂等性处理。
- [ ] 事件乱序处理。
- [ ] 状态持久化。
- [ ] Pod 重启恢复。
- [ ] 时间窗口统计。
- [ ] 数据保留策略。
- [ ] 数据库备份。

验收标准：

Pod 重启后，累计统计和最近时间窗口数据能够正确恢复。

## Phase 4：集成与部署

- [ ] Helm Chart。
- [ ] Prometheus Scrape 配置。
- [ ] Gitea Webhook 模板。
- [ ] Runner 状态接入模板。
- [ ] Grafana Dashboard 示例。
- [ ] Kubernetes NetworkPolicy。
- [ ] 部署文档。

验收标准：

能够在 RKE2 中部署，并通过 Gitea Webhook 实际监控 Actions。

## Phase 5：扩展能力

- [ ] Batch Push。
- [ ] 更多 JSON 转换规则。
- [ ] OpenTelemetry Metrics 接入。
- [ ] 接收器模板市场。
- [ ] 多种数据源适配器。
- [ ] 更完善的时间窗口聚合。

---

# 16. 最终设计决策

| 项目 | 最终方案 |
|---|---|
| 产品定位 | 动态 Prometheus Metrics Exporter |
| WebUI | Next.js |
| Backend | FastAPI |
| 数据库 | SQLite |
| SQLite 模式 | WAL |
| 部署方式 | Kubernetes / Helm |
| 副本数量 | 单副本 |
| 管理入口 | kubectl port-forward |
| 数据接入 | HTTP POST / JSON |
| 数据存储 | SQLite + Runtime Memory |
| 数据处理 | 动态 JSON Mapping |
| 指标类型 | Gauge / Counter / Histogram |
| 统计模式 | Instant / Cumulative / Windowed |
| 指标出口 | 固定 `/metrics` |
| Prometheus | 固定 Scrape Job |
| Grafana | PromQL 查询 |
| 网络入口 | ClusterIP |
| Ingress | 不需要 |
| 外部依赖 | 不需要 PostgreSQL、Redis、消息队列 |

## 项目核心理念

**Configure once, ingest anywhere, expose to Prometheus.**

通过可视化配置，让任何能够发送 HTTP JSON 数据的应用，都可以快速接入 Prometheus 监控体系。

Merlin Metrics Hub 不试图取代现有监控生态，而是填补不同应用数据与 Prometheus 之间的转换和接入空白。