# Merlin Metrics Hub
## 技术架构与系统设计文档

**项目定位：** Stateful, Dynamic Prometheus Metrics Hub  
**版本：** v0.2.0  
**日期：** 2026-12-08  
**部署环境：** Kubernetes / RKE2  
**核心技术：** Next.js（静态导出）、FastAPI、SQLite、Prometheus  
**许可证：** Apache-2.0  
**设计原则：** Lightweight · Stateful · Self-hosted · Prometheus Native

> **v0.2.0 修订摘要**
>
> 1. 前端改为静态导出，由 FastAPI 托管；进程模型确定为单进程、三监听：8080（UI + 管理 API）、8081（数据接收）、9090（指标出口）。
> 2. 数据源扩展为 `push` / `pull` / `probe` 三类，`pull` 与 `probe` 进入 v1，仅支持集群内免鉴权端点。
> 3. 明确“中间件持有权威状态”：新增 `event_observations` 表，窗口由观测记录重建，取消 `metric_windows` 表。
> 4. 时间窗口收敛为 1h / 24h / 7d 三档，统一事件时间语义，桶宽随窗口变化。
> 5. ingest 对外标识统一为 `slug`；修正抓取地址；补全幂等键、保留期、错误表、审计表与自身指标。
> 6. 安全边界明确为 Kubernetes RBAC + NetworkPolicy，管理面不做登录；`pull` / `probe` 增加出站 SSRF 防护。
> 7. 部署补充 `Recreate` 策略与进程内备份，避免 RWO 卷被 CronJob 抢占。

---

# 1. 项目概述

## 1.1 项目背景

在自托管基础设施和应用开发过程中，不同服务会产生大量具有监控价值的数据，例如：

- Gitea Actions 的 Workflow 和 Job 执行状态。
- Gitea Runner 的运行状态和任务数量。
- 应用部署成功率、部署耗时。
- 自动化脚本的执行次数和异常次数。
- 自研应用与内部服务的健康状态。

这些数据通常通过 Webhook、HTTP API 或其他方式产生，但并不一定提供 Prometheus 原生 Metrics 接口。

传统解决方案需要针对每一种数据源开发独立 Exporter，增加开发和维护成本。

Merlin Metrics Hub 希望通过可视化配置解决这个问题。

## 1.2 项目目标

构建一个轻量、有状态、可配置的指标接入层：

1. 用户在 WebUI 中创建接入单元（Receiver），并选择来源类型。
2. 平台接收推送数据，或主动拉取 / 探测目标，取得 JSON 数据或健康状态。
3. 平台按配置执行字段映射、类型转换和聚合。
4. 平台将结果作为 Prometheus Metrics 保持在自身状态中。
5. 平台通过固定 `/metrics` 接口暴露指标，Prometheus 只需配置一次抓取。

新增数据源、指标或映射规则时，不需要修改 Prometheus 配置，也不需要重启服务。

**平台拥有权威状态。** Prometheus 中保存的是平台状态的采样序列；平台自身保存当前值、最后事件时间、窗口聚合结果和历史事件记录。

## 1.3 非目标

第一阶段不计划实现：

- 替代 Prometheus 的时序数据库。
- 替代 Grafana 的可视化能力。
- 通用日志存储和日志检索。
- 完整的 OpenTelemetry Collector 替代品。
- 分布式多实例指标同步（未来通过独立聚合层解决，见 §18）。
- 通用数据流编排或表达式引擎。
- 完整的黑盒探测能力（TLS 证书链、DNS 解析、ICMP、多跳链路）。

## 1.4 应用场景

| 场景 | 来源类型 | 典型指标 |
|---|---|---|
| Gitea Webhook 推送 Job 状态 | `push` | `gitea_jobs_total`、`gitea_job_duration_seconds` |
| 拉取内部服务返回的 JSON 状态 | `pull` | 队列长度、在线用户数、版本信息 |
| 定时探测服务是否存活 | `probe` | `probe_success`、`probe_duration_seconds` |
| Webhook 推送 Runner 心跳 | `push` | `gitea_runner_busy` |
| 统计最近 7 天部署次数 | `push` + `windowed` | `deployments_last_7d` |

---

# 2. 总体架构

## 2.1 进程与端口拓扑

平台采用**单进程、单镜像、多监听**结构。管理面与数据面在同一个 Python 进程内共享 Runtime，从而保证 `/metrics` 只读内存状态。

```text
┌────────────────────────────── 容器（单进程） ──────────────────────────────┐
│                                                                           │
│   :8080  Hub App                     :8081  Ingest App                    │
│   ┌───────────────────────┐          ┌───────────────────────┐            │
│   │ /           静态 WebUI │          │ POST /ingest/{slug}   │            │
│   │ /api/v1/*   管理 API   │          │ 鉴权 / 限流 / 校验     │            │
│   │ /healthz               │          │ /healthz              │            │
│   └───────────┬───────────┘          └───────────┬───────────┘            │
│               │                                   │                       │
│               ▼                                   ▼                       │
│   ┌───────────────────────────────────────────────────────────┐          │
│   │                    Ingest Pipeline                        │          │
│   │  鉴权 → 校验 → 事件键 → 映射 → 聚合 → 事务 → 内存状态      │          │
│   └───────────────────────────┬───────────────────────────────┘          │
│                               │                                          │
│   ┌───────────────────────────▼───────────────────────────────┐          │
│   │                   Runtime（权威状态）                      │          │
│   │  Series Store · Window Buckets · Probe State · Scheduler   │          │
│   └───────────┬───────────────────────────────┬───────────────┘          │
│               │                               │                          │
│   ┌───────────▼───────────┐      ┌────────────▼────────────┐             │
│   │ SQLite（WAL）          │      │ :9090 Metrics App        │             │
│   │ 配置 / 日志 / 观测 / 状态│      │ GET /metrics             │             │
│   └───────────────────────┘      │ GET /healthz             │             │
│                                  └──────────────────────────┘             │
└───────────────────────────────────────────────────────────────────────────┘
```

### 端口职责

| 端口 | 应用 | 用途 | 暴露范围 |
|---:|---|---|---|
| 8080 | Hub App | 静态 WebUI、管理 API、健康检查 | 仅管理访问 |
| 8081 | Ingest App | 数据接收 | 仅数据来源工作负载 |
| 9090 | Metrics App | Prometheus 指标出口 | 仅 Prometheus |

**为什么把 ingest 单独拆到 8081。** NetworkPolicy 只能按 IP 和端口过滤，无法区分路径。若管理 API 与 ingest 共用 8080，任何被允许发送数据的 Pod 都能调用管理 API。拆分端口后，数据来源只需要放行 8081，管理面保持不可达。

如部署环境足够简单，可通过配置把 ingest 合并回 8080；此时必须接受“能访问 8080 即可管理”的后果。默认配置不合并。

### 对外 Service

| Service | 端口 | 用途 | 访问范围 |
|---|---:|---|---|
| `metrics-hub` | 8080 | WebUI、管理 API | 集群内部 |
| `metrics-hub` | 8081 | 数据接收 | 集群内部 |
| `metrics-hub-exporter` | 9090 | Prometheus Metrics | 集群内部 |

平台不创建 Ingress，不暴露 NodePort 和 LoadBalancer。

WebUI 通过端口转发访问：

```bash
kubectl -n monitoring port-forward svc/metrics-hub 8080:8080
```

## 2.2 三类数据流

```text
push   Gitea / Runner / 脚本 ──POST JSON──▶ :8081 /ingest/{slug}
                                            └─▶ 映射 → 观测 → 状态 / 窗口

pull   Scheduler ──GET JSON──▶ 内部服务     └─▶ 映射（与 push 相同管道）→ 观测

probe  Scheduler ──GET──▶ 内部服务          └─▶ 内建 probe_* 指标（不经过映射）
```

三条数据流最终都写入同一份 Runtime 状态，由同一个 `/metrics` 出口暴露。

## 2.3 核心设计原则

### 固定 Prometheus 抓取出口

所有指标共用一个固定出口：

```text
http://metrics-hub-exporter.monitoring.svc.cluster.local:9090/metrics
```

Prometheus 只需要一个 Scrape Job。新增 Receiver、指标和映射规则不影响 Prometheus 配置。

### 中间件持有权威状态

平台不是无状态转发器。每个指标的当前值、最后事件时间、窗口桶和探测结果都由平台维护：

- `/metrics` 只读取内存状态，不做数据库查询。
- Pod 重启后从 SQLite 恢复状态和窗口。
- WebUI 可以脱离 Grafana 直接展示当前序列和历史窗口值。

### 管理面与数据面分离

管理面负责配置变更，数据面负责接收、转换和输出。二者在进程内共享 Runtime，但在网络层通过端口和 NetworkPolicy 隔离。

### 单进程优先

第一版不引入消息队列、独立 Worker、Redis 或 PostgreSQL。SQLite 与单进程足以支撑目标规模，并显著降低运维复杂度。

---

# 3. Kubernetes 部署设计

## 3.1 网络架构

| 访问方向 | 来源 | 目标 | 说明 |
|---|---|---|---|
| 数据推送 | Gitea / Runner / 脚本 | `metrics-hub:8081` | NetworkPolicy 按命名空间或 Pod 标签放行 |
| 管理访问 | 管理员工作站 | `metrics-hub:8080` | 通过 port-forward |
| 指标抓取 | Prometheus | `metrics-hub-exporter:9090` | 仅监控命名空间 |
| 主动拉取 / 探测 | 平台自身 | 集群内服务 | 出站访问，受 SSRF 策略约束 |

数据接收地址示例：

```text
http://metrics-hub.monitoring.svc.cluster.local:8081/ingest/gitea-actions
```

Prometheus 抓取地址：

```text
metrics-hub-exporter.monitoring.svc.cluster.local:9090
```

## 3.2 Gitea Webhook 配置

Gitea 可以直接访问 Kubernetes 内部 Service DNS。

```text
http://metrics-hub.monitoring.svc.cluster.local:8081/ingest/gitea-actions
```

注意事项：

- Gitea 所在 Pod 必须能够访问目标 Service。
- NetworkPolicy 必须放行 Gitea 命名空间到 8081。
- Gitea Webhook 的 SSRF 安全策略需要允许该内部地址。
- 接收端使用 Bearer Token 鉴权，不依赖网络位置。
- 不建议关闭 Gitea 的全局 SSRF 防护。

Gitea 支持在 Webhook 中配置 Authorization Header，将 Receiver Token 填入即可。

## 3.3 Prometheus 配置

只需要配置一次：

```yaml
scrape_configs:
  - job_name: metrics-hub
    scrape_interval: 15s
    scrape_timeout: 10s
    static_configs:
      - targets:
          - metrics-hub-exporter.monitoring.svc.cluster.local:9090
```

建议通过现有 Prometheus Helm Chart 的 `additionalScrapeConfigs` 注入。

`/metrics` 的响应时间应稳定在毫秒级；平台内部对抓取耗时设有自监控指标（见 §11.5）。

## 3.4 持久化

SQLite 数据库使用 PVC：

| 项目 | 建议 |
|---|---|
| PVC | 1Gi 起步 |
| StorageClass | 现有 SSD StorageClass |
| Access Mode | ReadWriteOnce |
| SQLite Mode | WAL |
| Runtime | 单副本 |
| 备份 | 进程内每日在线备份，见 §16.2 |

以“少量 Job、Runner、服务健康事件”为目标负载，1Gi 足够；但若启用进程内备份并保留 7 份，卷容量需按数据库大小的约 8 倍估算，或把备份放到独立卷。实际容量取决于原始 payload 保留量和观测记录数量。

## 3.5 Pod 策略

- `replicaCount: 1`。
- Deployment 必须使用 `strategy: Recreate`：RWO 卷配合默认的 RollingUpdate 会让新 Pod 卡在挂载阶段。
- 容器以非 root 运行，根文件系统只读，`/tmp` 挂载 `emptyDir`。
- 就绪探针与存活探针指向 8080 的 `/healthz`；指标端口 9090 另设独立健康检查。
- 使用 `ReadWriteOncePod`（若 CSI 支持）可进一步避免误挂载。
- 资源预算见 §15。

---

# 4. 技术选型

| 模块 | 技术 | 说明 |
|---|---|---|
| WebUI | Next.js（`output: 'export'`） | 静态导出，构建期完成，运行期无 Node |
| Backend | FastAPI + Uvicorn | 管理 API、数据接收、指标出口 |
| 进程模型 | 单进程 asyncio | 共享 Runtime，多端口监听 |
| Database | SQLite（WAL） | 配置、事件、观测、状态 |
| ORM | SQLAlchemy | 数据模型 |
| Migration | Alembic | Schema 迁移 |
| Metrics | prometheus-client | 自定义 Collector + 文本输出 |
| JSON Mapping | JSONPath（受限子集） | 字段映射与扇出 |
| 调度 | asyncio 任务 | pull / probe 定时执行 |
| 前端 UI | Tailwind CSS + shadcn/ui | 管理界面组件 |
| 部署 | Helm | Kubernetes 部署 |
| 监控 | Prometheus | 指标抓取 |
| 可视化 | Grafana / 内置 Series Explorer | 数据消费 |

## 4.1 前端形态

采用静态导出：

- `next build` 产出 `out/`，在镜像构建阶段复制进后端镜像。
- FastAPI 使用 `StaticFiles(html=True)` 托管，API 路由先注册，静态资源最后挂载。
- 对未知路径返回 `index.html`，支持前端路由回退。
- UI 与 API 同源，**不启用 CORS**。
- 不使用需要服务端渲染、Server Actions、ISR 或 Route Handlers 的功能。

由于静态导出无法在构建期枚举运行时 ID，详情页使用查询参数而非动态路由段：

```text
/receivers/detail?id=<uuid>
/metrics/detail?id=<uuid>
```

不使用 `/receivers/[id]` 这类动态段。

## 4.2 SQLite 配置

```sql
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
```

使用约束：

- 单进程内使用一把异步写锁串行化所有写事务，避免 SQLite 写竞争。
- 读操作允许并发；报表类查询走只读连接。
- 批量写入不是 v1 必需项；如后续接入量上升，再引入批量提交。
- Prometheus 抓取期间不执行任何 SQL。
- 定期执行 `VACUUM`（低频）并监控数据库文件大小。

`PRAGMA synchronous=NORMAL` 意味着极端掉电场景下可能丢失最近若干事务。该取舍需在部署文档中明确写出。

## 4.3 并发模型

- 单个 Uvicorn 事件循环承载三个 ASGI 应用。
- 三个 `uvicorn.Server` 在同一个事件循环内启动，仅其中一个接管信号处理（新版 Uvicorn 可用 `install_signal_handlers=False`）。
- 写入路径：`asyncio.Lock` → 去重插入 → 观测插入 → 状态 upsert → `COMMIT` → 更新内存。
- pull / probe 由 asyncio 定时任务驱动，全局并发上限、单目标超时、失败退避。
- 不使用 Celery、RabbitMQ、Redis。

---

# 5. 数据源（Receiver）

## 5.1 Receiver 模型

Receiver 是平台的接入单元。为兼容既有 API 命名，实体仍称 Receiver，管理路径仍为 `/api/v1/receivers`，通过 `source_type` 区分来源形态。

| 字段 | 说明 |
|---|---|
| id | 内部 UUID |
| slug | 对外标识，用于 `/ingest/{slug}`，全局唯一 |
| name | 名称 |
| description | 描述 |
| source_type | `push` / `pull` / `probe` |
| enabled | 是否启用 |
| auth_type | `bearer` / `none` |
| token_hash | Bearer Token 哈希（仅 `push`） |
| token_prefix | Token 前缀（如 `mh_7f3c`），用于 UI 识别 |
| token_created_at | Token 创建时间 |
| token_last_used_at | 最近一次成功校验时间（按分钟取整更新） |
| previous_token_hash | 轮换宽限期内仍有效的旧 Token 哈希 |
| previous_token_expires_at | 旧 Token 失效时间 |
| content_type | 期望的数据格式，v1 仅 `application/json` |
| source_config | 类型相关配置（JSON） |
| created_at | 创建时间 |
| updated_at | 更新时间 |

`slug` 必须匹配 `[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?`，创建后不可修改。`id` 用于管理 API；`slug` 用于数据接入地址。两者不再混用。

## 5.2 push：Webhook 推送

- 路径：`POST /ingest/{slug}`。
- 鉴权：`Authorization: Bearer <TOKEN>`。
- Token 仅在创建或轮换时明文返回一次，数据库只保存哈希。
- 请求体上限 1 MiB，JSON 深度上限 32。
- 每个 Receiver 独立令牌、独立限流桶。

示例：

```http
POST /ingest/gitea-actions
Authorization: Bearer mh_7f3c...
Content-Type: application/json

{"action":"completed","workflow_job":{...}}
```

### Token 生命周期

- 创建 `push` Receiver 时自动签发；明文只在创建或轮换响应中出现一次。
- Token **长期有效，不设定期轮换**。轮换是应急操作（Token 泄露、人员变动、审计要求），不是日常任务。
- 轮换需要手动修改来源侧的 Webhook 配置，这是设计使然：平台不保存 Gitea 等来源的管理凭据，无法代为修改。
- 轮换接口默认给 **24 小时宽限期**（`grace_seconds`，0 表示立即失效，上限 7 天）：期间旧 Token 仍能通过校验，便于逐个更新 Webhook，不会出现推送空窗。
- UI 在创建/轮换后展示可直接粘贴的 `Authorization: Bearer ...`，并提供“用新 Token 发送测试事件”的入口；确认新 Token 生效后再更新来源。
- 多个仓库共用同一 Receiver 时，优先使用 Gitea 组织级 Webhook，只需改一处。
- 轮换、禁用、删除都写审计记录，审计中不包含 Token 或哈希。

## 5.3 pull：定时拉取 JSON

- 平台按固定间隔向内部服务发起 `GET`，取回 JSON。
- 响应体经过与 push **完全相同**的映射管道，产出观测并更新指标。
- 适用于“服务暴露一个状态 JSON，但不想为它写 Exporter”的场景。

`source_config`：

```json
{
  "url": "http://my-service.apps.svc.cluster.local:8080/status",
  "method": "GET",
  "interval_seconds": 60,
  "timeout_seconds": 5,
  "max_response_bytes": 262144
}
```

约束：

- **仅支持集群内免鉴权端点**：不发送自定义 Header，不支持 Basic/Bearer，不保存目标侧凭据。
- 仅允许 `http` 与 `https`；`https` 使用系统 CA，不支持跳过校验。
- 禁止重定向。
- 响应必须是 `application/json` 且为对象或数组。
- 拉取是周期性快照，**不做事件去重**；推荐映射为 `instant` 指标。若映射为 `counter`，每次成功拉取都会累加，需由使用者明确承担该语义。

失败处理：

- 连接失败、超时、非 2xx、非 JSON、映射失败 → 记录 `ingest_errors`，不更新指标。
- 连续失败按 2 倍退避，最长 5 分钟；恢复后回到正常间隔。
- 暴露 `metrics_hub_pull_last_success_timestamp_seconds{receiver}`。

## 5.4 probe：主动探测

- 平台按固定间隔对目标发起 `GET`，只关心“是否可达、耗时、状态码”。
- 不经过映射管道，直接产出内建指标。
- 用于“服务是否正常运行”，替代为每个服务单独配置 blackbox exporter 与抓取任务。

`source_config`：

```json
{
  "url": "http://my-service.apps.svc.cluster.local:8080/healthz",
  "method": "GET",
  "interval_seconds": 30,
  "timeout_seconds": 3,
  "expected_status": [200, 204]
}
```

内建指标：

```prometheus
probe_success{receiver="my-service",target="http://..."} 1
probe_duration_seconds{receiver="my-service",target="http://..."} 0.012
probe_status_code{receiver="my-service",target="http://..."} 200
probe_last_check_timestamp_seconds{receiver="my-service",target="http://..."} 1796550000
```

- `probe_success`：命中 `expected_status` 为 1，否则 0。
- 连接失败时 `probe_status_code` 为 0，`probe_success` 为 0，仍输出时间戳。
- 探测结果持久化在 `probe_state` 表，重启后保留最近一次结果。
- `probe_` 前缀为系统保留（见 §7.3）。

## 5.5 出站访问安全

pull 与 probe 让平台主动访问用户填写的 URL，这是设计内的能力，也是设计内的风险。v1 必须实现：

1. 仅允许 `http` / `https`，禁止其它 scheme 与 URL 中的 userinfo。
2. 保存时解析主机名，拒绝解析到以下地址：`169.254.0.0/16`（含云元数据）、`127.0.0.0/8`、`::1`、`fe80::/10`、组播地址。
3. 允许 RFC1918 私网地址与 ClusterIP，这正是本功能的目标范围。
4. 禁止重定向；超时上限 5 秒；响应体上限 256 KiB；响应流读取到上限即中止。
5. 全局并发上限（默认 8），单目标串行执行。
6. 每次请求记录目标、耗时、结果；不记录响应体全文。

若目标域名解析结果与保存时不一致（DNS 重绑定），运行时再次校验并拒绝。

---

# 6. JSON 映射

## 6.1 示例

输入（Gitea `workflow_job` 简化示例）：

```json
{
  "action": "completed",
  "workflow_job": {
    "id": 12345,
    "name": "build",
    "status": "success",
    "runner_name": "runner-01",
    "labels": ["ubuntu-latest"],
    "started_at": "2026-12-08T01:00:00Z",
    "completed_at": "2026-12-08T01:02:06Z"
  },
  "repository": {"full_name": "flint/myproject"}
}
```

映射配置：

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

输出：

```prometheus
gitea_job_duration_seconds_bucket{repository="flint/myproject",workflow="build",runner_class="ubuntu-latest",status="success",le="120"} 1
gitea_job_duration_seconds_bucket{repository="flint/myproject",workflow="build",runner_class="ubuntu-latest",status="success",le="+Inf"} 1
gitea_job_duration_seconds_sum{repository="flint/myproject",workflow="build",runner_class="ubuntu-latest",status="success"} 126
gitea_job_duration_seconds_count{repository="flint/myproject",workflow="build",runner_class="ubuntu-latest",status="success"} 1
```

不要映射 `runner_name`：它可能是每个 Job 临时创建的名字，会为每次运行生成一条新
series，既触发基数上限，又让 `increase()` 每次丢一个基线。`runner_name` 仍保留在
Event Viewer 的 payload 中；需要 runner 维度时，用独立的 `gitea_runner_busy` 这类
低基数 gauge，并按稳定的注册 runner / runner pool 聚合。

`event_id` 必须区分 Job 的状态变化。Gitea 会为同一个 Job 依次发送 `queued`、
`waiting`、`in_progress`、`completed` 等 webhook；只用 `workflow_job.id` 会让
后续状态被视为“同键不同 payload”，返回
`409 idempotency_conflict`。用 `extra` 追加 `action` 与 `status` 后，每个状态
得到独立事件键（如 `gitea-job-12345-in_progress-in_progress`），而同一状态的
重复投递仍按同一键去重。

## 6.2 映射配置结构

| 字段 | 必填 | 说明 |
|---|---|---|
| `event_id` | 否 | 事件键来源；`path` + 可选 `prefix`/`extra`/`delimiter` 组合，缺省时使用 payload 哈希 |
| `timestamp` | 否 | 事件时间；`format` 支持 `iso8601`、`unix_seconds`、`unix_millis`；缺省使用接收时间 |
| `each` | 否 | 数组扇出路径，如 `$.commits[*]` |
| `labels` | 是 | 标签数组，最多 16 个 |
| `value` | 是 | 数值来源或变换；缺失时使用 `constant` |

`labels[]` 字段：

| 字段 | 说明 |
|---|---|
| `name` | 标签名，需符合 Prometheus 标签命名 |
| `path` | JSONPath |
| `default` | 缺失时的默认值 |
| `max_length` | 截断长度，默认 128 |
| `required` | 为 true 时缺失即失败，默认 false |

`value` 字段：

| 字段 | 说明 |
|---|---|
| `path` | JSONPath |
| `constant` | 固定数值，如计数器事件用 `1` |
| `default` | 缺失时的默认值 |
| `transform` | 变换算子，见 §6.3 |
| `value_map` | 字符串到数值的映射，如状态编码 |

## 6.3 变换算子

v1 只支持有限的四个算子，不引入通用表达式引擎：

| `kind` | 参数 | 用途 |
|---|---|---|
| `none` | — | 直接取值 |
| `scale` | `factor` | 单位换算，如毫秒转秒、字节转 MB |
| `timestamp_diff` | `from`、`unit` | 两个时间字段相减，得到秒或毫秒 |
| `value_map` | `map` | 枚举字符串转数值，如 `success → 1` |

示例：把状态编码为数值。

```json
"value": {"path": "$.status", "value_map": {"success": 1, "failure": 0, "cancelled": 0}}
```

## 6.4 数组扇出

`each` 支持一层数组扇出：

```json
{
  "each": "$.commits[*]",
  "labels": [
    {"name": "repository", "path": "$.repository.full_name"},
    {"name": "author", "path": "$.author.name"}
  ],
  "value": {"constant": 1}
}
```

- 设置 `each` 后，`labels` 与 `value` 中的 `path` 相对于当前数组元素求值（`$` 代表元素本身）；`event_id` 与 `timestamp` 始终相对于根对象求值。
- 单事件最多扇出 100 条观测，超出返回 `422 too_many_observations`。
- 不支持嵌套扇出；需要多层展开时，在来源侧预处理或拆分为多个指标。
- 同一事件的所有观测共享同一个事件键，去重仍在事件级生效。

## 6.5 类型与校验

| 映射类型 | 说明 | 校验 |
|---|---|---|
| Value | 数值指标 | 必须是有限数值；布尔值按 1/0 处理 |
| Label | Prometheus 标签 | 字符串；空值走 `default`；超长截断并告警 |
| Enum | 枚举状态 | 以标签形式暴露，或用 `value_map` 编码为数值 |
| Timestamp | 事件时间 | 必须落在合理范围（早于 2000 年或晚于当前 +24h 视为无效） |
| Boolean | 布尔 | `true → 1`，`false → 0` |

映射错误按 `422` 返回，错误体包含失败字段的 JSONPath 与原因，便于在 UI 中直接定位。

## 6.6 预览与测试

- 管理 API 提供 `POST /api/v1/metrics/preview`：提交映射配置与示例 payload，返回解析结果、标签组合、指标名和 Prometheus 文本预览。
- `POST /api/v1/receivers/{id}/test`：使用真实 Receiver 配置测试一条事件，但不写入状态。
- WebUI 的 Data Preview 与以上接口共用同一套映射实现，避免“预览通过、上线失败”。

---

# 7. 指标定义

## 7.1 字段

| 字段 | 说明 |
|---|---|
| id | 内部 UUID |
| receiver_id | 所属 Receiver |
| name | Prometheus 指标名称 |
| help | 指标描述 |
| type | `gauge` / `counter` / `histogram` |
| aggregation | `instant` / `cumulative` / `windowed` |
| window | `1h` / `24h` / `7d`，仅 `windowed` 使用 |
| buckets | Histogram 桶边界，仅 `histogram` 使用 |
| mapping_config | 映射配置 |
| enabled | 启用状态 |
| version | 配置版本，每次修改递增 |
| created_at / updated_at | 时间戳 |

## 7.2 类型与聚合模式组合

| type \ aggregation | instant | cumulative | windowed |
|---|---|---|---|
| gauge | 允许 | 不允许 | 允许（输出 gauge） |
| counter | 不允许 | 允许 | 不允许 |
| histogram | 不允许 | 允许 | 不允许 |

约束：

- `gauge + instant`：每次事件覆盖当前值。
- `counter + cumulative`：每次事件累加；事件带 `constant: 1` 即为计数。
- `histogram + cumulative`：每次事件观察一次数值。
- `gauge + windowed`：窗口内观测值求和，用于“最近 1h / 24h / 7d”类指标。
- 非法组合在保存时直接拒绝。

## 7.3 命名与保留前缀

- 指标名必须匹配 `[a-zA-Z_][a-zA-Z0-9_]*`，不含冒号（冒号保留给 recording rules）。
- 标签名必须匹配 `[a-zA-Z_][a-zA-Z0-9_]*`，且不得使用 `__name__`、`le`、`quantile`。
- 以下前缀为系统保留，用户指标不得占用：
  `metrics_hub_`、`probe_`、`promhttp_`、`go_`、`process_`、`python_`。
- 同一 Receiver 内指标名唯一；全局允许不同 Receiver 使用同名指标，但必须标签集合一致，否则保存失败并提示冲突。
- Counter 名称必须以 `_total` 结尾；Histogram 名称不得以 `_bucket`、`_sum`、`_count`、`_created` 结尾，这些后缀由平台生成。
- 指标名一旦产生系列，改名视为新建指标；旧系列随旧定义删除而消失。

## 7.4 基数与标签限制

| 限制 | 默认值 | 超限行为 |
|---|---:|---|
| 单指标标签数 | 16 | 保存时拒绝 |
| 标签值长度 | 128 | 截断并记录告警 |
| 单指标系列数 | 5000 | 拒绝新系列，事件返回 `422 cardinality_exceeded` |
| 全局系列数 | 50000 | 拒绝新系列，并在 UI 告警 |
| 单事件观测数 | 100 | 返回 `422 too_many_observations` |

超出基数上限时，**已有系列继续更新**，只拒绝新增系列，避免一个坏标签把整个指标打死。

标签只放**有界、可枚举**的维度，不要把每次事件都变化的唯一值放进去：

- 禁止：`runner_name`、`runner_id`、`job_id`、`run_id`、commit SHA、时间戳、Pod 名。
- 推荐：`repository`、`workflow`、`status`、`runner_class`（如 `ubuntu-latest`、
  `self-hosted`、`ephemeral`），其中 `runner_class` 来自
  `workflow_job.labels[0]`，并用 `default: "unknown"` 兜底。
- Counter/Histogram 的每个新 label 组合都会产生一条新 series，它的第一条样本
  是 `increase()` 的基线，因此每出现一个新组合就会少计一次增量；标签越不稳定，
  丢失越频繁。
- 单次运行的 runner 名、job id 等排查信息保留在 Event Viewer 的原始 payload 中；
  如果确实需要 runner 维度，应使用独立的低基数 gauge（如按注册 runner 或
  runner pool），不要把它加到 job 时长直方图上。

## 7.5 Histogram 桶

- 桶边界由用户配置或使用默认值：`[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300]`。
- 桶必须严格递增、为正数，最多 30 个。
- 修改桶边界会清空该指标的旧序列与观测记录，`_created` 重新计时，避免出现“历史桶数与新桶数混用”的错误分布。
- 恢复时需保留 `bucket_counts`、`sum`、`count`，见 §11.1。

---

# 8. 聚合模式

## 8.1 Instant：瞬时状态

每次事件覆盖同标签组合的当前值。

适用场景：

- Runner 当前是否忙碌。
- 服务当前在线状态。
- 当前运行中的 Job 数量。

```json
{"runner": "runner-01", "busy": 1}
```

```prometheus
gitea_runner_busy{runner="runner-01"} 1
```

乱序事件不覆盖较新的状态（见 §9.3）；被判定为陈旧的事件仍记入事件日志，但不更新 gauge。

## 8.2 Cumulative：累计统计

每次有效事件累加或更新分布。

适用场景：

- Job 总执行次数。
- 成功与失败次数。
- 部署次数。
- 执行耗时分布。

```prometheus
gitea_jobs_total{status="success"} 128
```

- Counter 必须单调递增；平台不提供“递减”操作。
- 重复事件通过事件键去重，不重复累加。
- 状态持久化保存绝对值，重启后继续累加；备份回滚可能导致计数回退，Prometheus 会按重置处理，`rate()` 会出现一次尖峰或丢样，需在运维文档中说明。

## 8.3 Windowed：时间窗口

窗口统计“最近一段时间内观测值之和”，输出 gauge。

支持的窗口：

| 窗口 | 桶宽 | 说明 |
|---|---|---|
| `1h` | 1 分钟 | 最近一小时 |
| `24h` | 5 分钟 | 最近 24 小时 |
| `7d` | 1 小时 | 最近 7 天 |

语义：

- **滚动窗口**，终点是当前时间，不按自然日对齐。
- **事件时间**：以映射得到的时间戳入桶，而不是接收时间；晚到事件落入其所属桶。
- 窗口值 = 落在 `[now - window, now]` 内所有桶的和。
- 精度为 ±1 个桶宽（最旧桶可能被整桶计入），对告警与展示足够；需要精确值时使用 Counter + PromQL。

```prometheus
deployments_last_7d{environment="prod"} 82
```

实现：

- 内存中按 `(metric_id, label_hash)` 维护有序桶数组与运行和。
- 抓取时只读取运行和，不扫描历史。
- 启动时从 `event_observations` 重放最近 7 天重建桶（见 §11.3）。
- 观测记录保留 7 天，超过后清理；因此 7d 窗口在清理边界上最多丢失一个桶宽的精度。

自定义窗口与“多个窗口共用同一事件”通过创建多个指标定义实现（例如同时定义 `deployments_24h` 与 `deployments_7d`）。v1 不提供自定义时长。

## 8.4 陈旧值检测

Gauge 只在新事件到达时更新；来源中断后旧值会一直保留。平台为 gauge 类指标同时输出最后事件时间：

```prometheus
gitea_runner_busy_last_event_timestamp_seconds{runner="runner-01"} 1796550000
```

- 默认对 `instant` 与 `windowed` 指标输出，可用指标级配置关闭。
- 命名规则：`<metric>_last_event_timestamp_seconds`，标签与主指标一致。
- 该系列同样计入基数限制，并在系列浏览器中展示。

告警侧据此判断“值是否过期”，而不是依赖 Prometheus 的 staleness 标记。

---

# 9. 事件键、幂等与乱序

## 9.1 事件键

每个推送事件需要一个稳定的事件键：

- 若映射配置提供 `event_id`，键为 `prefix` + `path` 与 `extra` 各段用 `delimiter`
  连接后的值；任一段缺失则退回 payload 哈希。
- 否则使用规范化 payload 的 SHA-256（键稳定、与字段顺序无关）。
- 事件键在 Receiver 内唯一。一个对象有多次状态推送时，必须把状态字段加入
  `extra`；否则后续状态会触发幂等冲突。

pull 不生成事件键，也不参与去重；probe 不产生事件。

## 9.2 重复与冲突

```sql
CREATE UNIQUE INDEX idx_event_dedup ON event_journal(receiver_id, event_key);
```

| 情形 | 处理 | 响应 |
|---|---|---|
| 键与内容均相同 | 视为重复投递，不重复累计 | `200 {"status":"duplicate"}` |
| 键相同、payload 哈希不同 | 视为冲突，不更新状态 | `409 {"error":{"code":"idempotency_conflict"}}` |
| 键不存在 | 正常处理 | `200 {"status":"accepted"}` |
| 事件时间较旧（状态型指标） | 记录事件与观测，不覆盖 gauge | `200 {"status":"stale"}` |

去重记录保留 7 天（与最大窗口一致）。超过保留期的重复投递可能被再次计入，这是明确的取舍，需要在接入文档中告知数据来源方。

## 9.3 乱序

```text
10:00:00 busy = 1
10:00:05 busy = 0
10:00:03 busy = 1   ← 最后到达
```

- 状态型指标（`instant`）保存 `last_event_timestamp`，仅接受时间戳更新的值。
- 时间戳相同时，按事件键字典序比较，保证确定性。
- 累计型指标（`counter`、`histogram`）不关心顺序，晚到事件照常累加。
- 窗口统计按事件时间入桶，晚到事件仍计入其所属窗口。
- 来源无法提供可靠时间戳时，使用接收时间，并在 Receiver 配置中显式标注 `timestamp_source: received_at`。

## 9.4 响应码

| 状态 | 含义 |
|---:|---|
| 200 | 已接收（含 `accepted` / `duplicate` / `stale`） |
| 400 | JSON 格式错误 |
| 401 | Token 缺失或错误 |
| 404 | Receiver 不存在或已禁用 |
| 409 | 幂等键冲突且内容不一致 |
| 413 | 请求体超过上限 |
| 422 | 映射、校验或基数失败 |
| 429 | 超过单 Receiver 限流 |
| 500 | 内部错误（不返回堆栈） |

成功响应体：

```json
{"status":"accepted","event_key":"...","observations":3,"duplicate":false}
```

## 9.5 保留期

| 数据 | 保留期 | 说明 |
|---|---|---|
| 事件键（journal） | 7 天 | 去重与审计 |
| 原始 payload | 24 小时 | 事件查看器排障 |
| 观测记录（observations） | 7 天 | 窗口重建 |
| 错误记录 | 7 天 | Dashboard |
| 状态（metric_state） | 永久 | 直到指标删除 |
| 审计记录 | 180 天 | 配置变更追溯 |

清理任务每 10 分钟执行一次，按批次删除，避免长事务阻塞写入。

---

# 10. SQLite 数据模型

## 10.1 receivers

```text
receivers
├── id                TEXT PK (uuid)
├── slug              TEXT UNIQUE NOT NULL
├── name              TEXT NOT NULL
├── description       TEXT
├── source_type       TEXT NOT NULL        -- push | pull | probe
├── enabled           INTEGER NOT NULL
├── auth_type         TEXT NOT NULL        -- bearer | none
├── token_hash        TEXT
├── token_prefix      TEXT
├── token_created_at  INTEGER
├── token_last_used_at INTEGER
├── previous_token_hash TEXT
├── previous_token_expires_at INTEGER
├── content_type      TEXT NOT NULL
├── source_config     TEXT                 -- JSON
├── created_at        INTEGER
└── updated_at        INTEGER
```

## 10.2 metric_definitions

```text
metric_definitions
├── id                TEXT PK (uuid)
├── receiver_id       TEXT FK
├── name              TEXT NOT NULL
├── help              TEXT NOT NULL
├── type              TEXT NOT NULL        -- gauge | counter | histogram
├── aggregation       TEXT NOT NULL        -- instant | cumulative | windowed
├── window            TEXT                 -- 1h | 24h | 7d
├── buckets           TEXT                 -- JSON array
├── mapping_config    TEXT NOT NULL        -- JSON
├── expose_last_event INTEGER NOT NULL
├── enabled           INTEGER NOT NULL
├── version           INTEGER NOT NULL
├── created_at        INTEGER
└── updated_at        INTEGER
```

`(receiver_id, name)` 唯一。

## 10.3 event_journal

只记录 push 事件。

```text
event_journal
├── id                TEXT PK (uuid)
├── receiver_id       TEXT FK
├── event_key         TEXT NOT NULL
├── payload_hash      TEXT NOT NULL
├── event_timestamp   INTEGER NOT NULL     -- 毫秒
├── received_at       INTEGER NOT NULL     -- 毫秒
├── payload           TEXT                 -- 原始 JSON，24h 后置空
├── mapping_version   INTEGER NOT NULL
├── status            TEXT NOT NULL        -- accepted | stale
├── processed_at      INTEGER
└── created_at        INTEGER
```

重复事件由唯一索引拒绝，不会写入 journal；`status` 只记录 `accepted` 与 `stale`。

## 10.4 event_observations

窗口重建的唯一依据。push、pull 都会写入；probe 不写入。

```text
event_observations
├── id                TEXT PK (uuid)
├── event_journal_id  TEXT                 -- pull 时为 NULL
├── source_type       TEXT NOT NULL        -- push | pull
├── receiver_id       TEXT NOT NULL
├── metric_id         TEXT NOT NULL
├── metric_version    INTEGER NOT NULL
├── label_hash        TEXT NOT NULL
├── labels            TEXT NOT NULL        -- JSON
├── value             REAL NOT NULL
├── observed_at       INTEGER NOT NULL     -- 事件时间，毫秒
└── created_at        INTEGER
```

索引：

```sql
CREATE INDEX idx_obs_metric_time ON event_observations(metric_id, observed_at);
CREATE INDEX idx_obs_receiver_time ON event_observations(receiver_id, observed_at);
```

## 10.5 metric_state

```text
metric_state
├── metric_id         TEXT NOT NULL
├── label_hash        TEXT NOT NULL
├── labels            TEXT NOT NULL        -- JSON
├── value             REAL                 -- gauge / counter
├── bucket_counts     TEXT                 -- histogram，JSON
├── hist_sum          REAL
├── hist_count        INTEGER
├── created_at        INTEGER              -- _created 基准
├── last_event_ts     INTEGER
├── last_event_key    TEXT
├── metric_version    INTEGER NOT NULL
└── updated_at        INTEGER
PRIMARY KEY (metric_id, label_hash)
```

`label_hash` 为标签按名称排序后的 SHA-256，确保同一标签组合在不同事件中稳定映射到同一序列。

## 10.6 probe_state

```text
probe_state
├── receiver_id       TEXT NOT NULL
├── target            TEXT NOT NULL
├── success           INTEGER NOT NULL
├── duration_seconds  REAL NOT NULL
├── status_code       INTEGER NOT NULL
├── last_check_at     INTEGER NOT NULL
└── last_error        TEXT
PRIMARY KEY (receiver_id, target)
```

## 10.7 ingest_errors

```text
ingest_errors
├── id                TEXT PK (uuid)
├── receiver_id       TEXT NOT NULL
├── source_type       TEXT NOT NULL
├── error_code        TEXT NOT NULL
├── error_detail      TEXT
├── payload_sample    TEXT                 -- 截断到 4 KiB
└── created_at        INTEGER NOT NULL
```

## 10.8 admin_audit

```text
admin_audit
├── id                TEXT PK (uuid)
├── action            TEXT NOT NULL        -- create / update / delete / rotate
├── target_type       TEXT NOT NULL
├── target_id         TEXT
├── detail            TEXT                 -- 变更摘要，不含 Token
├── client_addr       TEXT
└── created_at        INTEGER NOT NULL
```

管理面无登录，审计记录仅用于事后追溯，不作为鉴权依据。

---

# 11. Runtime

## 11.1 启动与恢复顺序

1. 打开数据库，执行 `PRAGMA integrity_check`（失败则拒绝启动并保留现场）。
2. 执行 Alembic 迁移。
3. 加载启用的 Receiver 与 Metric Definitions。
4. 校验定义（命名、前缀、组合、桶），非法定义标记为 disabled 并记录错误。
5. 从 `metric_state` 恢复 gauge / counter / histogram；恢复 `_created` 基准。
6. 从 `event_observations` 重放最近 7 天，构建内存窗口桶。
7. 从 `probe_state` 恢复探测结果。
8. 启动 ingest 与 pull/probe 调度任务。
9. 启动 8080 / 8081 / 9090 三个监听。
10. 就绪探针通过后才对外提供服务。

恢复阶段只读数据库；恢复完成前 `/metrics` 返回 `503`，避免 Prometheus 抓到半成品状态。

## 11.2 写入路径

```text
HTTP Request
     │
     ▼
鉴权 / 限流（8081）
     │
     ▼
JSON 校验 + 事件键计算
     │
     ▼
去重检查（唯一索引）
     │
     ▼
映射 → 观测列表
     │
     ▼
事务：journal + observations + metric_state
     │
     ▼
COMMIT
     │
     ▼
更新内存状态 / 窗口桶
     │
     ▼
HTTP 200
```

- 单把 `asyncio.Lock` 串行化写事务，保证顺序与状态一致。
- 先提交数据库，再更新内存；若内存更新抛异常，将该 `(metric_id, label_hash)` 标记为脏并立即从数据库重建该序列。
- 数据库提交成功但响应丢失时，来源方重试会被去重逻辑识别为 `duplicate`，不会重复计数。
- 限流在事务之前执行，避免无效写放大。

## 11.3 窗口重建

```text
启动 → 读取 observations（observed_at >= now - 7d）
     → 按 (metric_id, label_hash) 分组
     → 按桶宽聚合 → 有序桶数组 + 运行和
     → 注册到 Runtime
```

- 仅在启动时全量重建；运行期增量更新。
- 重建耗时与观测条数线性相关；以目标负载（每日数百至数千事件）计，远低于 1 秒。
- 若未来观测条数超过阈值（例如 50 万），再引入持久化桶表作为优化，接口不变。

## 11.4 Collector 与 /metrics

不直接使用 prometheus-client 的全局 Registry 与动态 `Gauge` 对象，而是实现一个自定义 Collector：

- 遍历 Runtime 中的序列快照，输出标准文本格式。
- 支持动态增删指标，不需要重建 Registry。
- 控制 `_created`、`_sum`、`_count` 与 `le` 标签。
- 输出顺序稳定，便于 diff 与测试。

`/metrics` 只读内存，**不执行任何 SQL**。抓取耗时纳入自监控。

## 11.5 自身指标

| 指标 | 类型 | 说明 |
|---|---|---|
| `metrics_hub_build_info` | gauge | 版本、修订号，恒为 1 |
| `metrics_hub_up` | gauge | 进程存活 |
| `metrics_hub_ingest_total{receiver,result}` | counter | `accepted` / `duplicate` / `stale` / `rejected` |
| `metrics_hub_ingest_errors_total{receiver,code}` | counter | 按错误码 |
| `metrics_hub_ingest_duration_seconds` | histogram | 接收处理耗时 |
| `metrics_hub_last_event_timestamp_seconds{receiver,metric}` | gauge | 最近成功事件时间 |
| `metrics_hub_series{metric}` | gauge | 单指标系列数 |
| `metrics_hub_db_size_bytes` | gauge | 数据库文件大小 |
| `metrics_hub_window_buckets{metric}` | gauge | 窗口桶数量 |
| `metrics_hub_pull_last_success_timestamp_seconds{receiver}` | gauge | 拉取最近成功时间 |
| `metrics_hub_backup_last_success_timestamp_seconds` | gauge | 备份最近成功时间 |
| `metrics_hub_backup_last_duration_seconds` | gauge | 备份耗时 |

这些指标与用户指标一起从 9090 输出，命名前缀受保护。

## 11.6 故障处理

| 故障 | 行为 |
|---|---|
| 数据库写失败 | 回滚事务，返回 500，不更新内存，记录错误 |
| 内存更新失败 | 标记脏序列，从数据库重建 |
| 磁盘写满 | 停止接收新事件（503），保留读与 `/metrics`，记录错误并告警 |
| 数据库损坏 | 拒绝启动，保留现场，提示从备份恢复 |
| 单指标配置非法 | 该指标禁用，其它指标正常工作 |
| pull / probe 目标不可达 | 记录错误与退避，不影响其它任务 |
| 抓取期间状态更新 | 读取快照，允许轻微不一致，不做全局锁 |

---

# 12. 管理 WebUI

## 12.1 Dashboard

- Receiver 总数与各类型数量。
- 活跃指标数、系列总数。
- 今日接收事件数、重复数、错误数。
- 最近一次事件时间。
- Runtime 状态、数据库大小、最近备份时间。
- pull / probe 最近成功时间与失败目标。

## 12.2 Receiver 管理

- 创建、编辑、删除、启用、禁用。
- 按类型展示不同表单：push（Token）、pull（URL、间隔）、probe（URL、期望状态码）。
- Token 生成与轮换，明文仅展示一次；列表只显示前缀、创建时间与最后使用时间。
- 轮换时展示可直接粘贴的 `Authorization: Bearer ...`，并提示旧 Token 在宽限期内仍有效。
- 展示接入地址、curl 示例。
- 测试发送 / 立即拉取 / 立即探测。
- 查看最近事件与错误。

## 12.3 Metric Builder

当前 v0.1.0 已实现：

- 指标名、Help、类型、聚合模式（gauge: instant/windowed；counter/histogram: cumulative）、窗口、桶。
- Mapping JSON 编辑器：`event_id`、`timestamp`、`each`、`labels[]`、`value`、`transform`、`value_map`。
- 示例 payload 预览：标签组合、观测值、Prometheus 输出，不写库。
- 类型、聚合、窗口创建后不可修改；Mapping/桶变更会清空旧序列与观测记录，从新结构重新开始。

已支持表单与 JSON 双模式；从示例 payload 自动提取候选路径、标签映射可视化编辑器仍待补。

## 12.4 Series Explorer

平台持有权威状态，因此 UI 可以直接展示：

- 按指标分组的当前序列。
- 每个序列的标签、当前值、最后事件时间。
- 窗口指标的当前窗口值。
- 序列基数与截断状态。
- 支持按标签过滤、按最后更新时间排序。

这是排障时最有用的页面，优先级高于任何图表页。

## 12.5 Event Viewer

- 按 Receiver、时间范围、状态过滤。
- 展示原始 payload（24 小时内）、映射结果、观测数量。
- 展示去重判定与响应码。
- 支持“用这条事件重放预览”。

## 12.6 设置

- 保留期、限流阈值、探测并发、备份计划的只读展示（修改需改 values.yaml 并重启）。
- 数据库状态、迁移版本、构建版本。
- 备份状态与“立即备份”按钮（`GET/POST /api/v1/backup`）。
- 审计记录查询（`GET /api/v1/audit`），保留 180 天，仅记录路径、状态、来源地址和操作者头。

---

# 13. API

## 13.1 管理 API（8080）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/receivers` | 列表，支持 `source_type` / `enabled` 过滤；响应 `{receivers: []}` |
| POST | `/api/v1/receivers` | 创建；push 类型返回一次性明文 Token |
| GET | `/api/v1/receivers/{id}` | 详情 |
| PATCH | `/api/v1/receivers/{id}` | 更新名称、描述、启用状态 |
| DELETE | `/api/v1/receivers/{id}` | 删除（同时清理指标与状态） |
| POST | `/api/v1/receivers/{id}/rotate-token` | 轮换 Token，`grace_seconds` 默认 86400 |
| POST | `/api/v1/receivers/{id}/test` | 用示例 payload 测试映射 |
| POST | `/api/v1/receivers/{id}/pull` | 立即拉取一次，返回观测/接受数量 |
| POST | `/api/v1/receivers/{id}/probe` | 立即探测一次，返回 `last_error` |
| GET | `/api/v1/metrics` | 列表，支持 `receiver_id` 过滤；响应 `{metrics: []}` |
| POST | `/api/v1/receivers/{receiver_id}/metrics` | 在指定 Receiver 下创建指标 |
| GET | `/api/v1/metrics/{id}` | 详情 |
| PATCH | `/api/v1/metrics/{id}` | 更新（递增 version；类型/聚合/窗口不可变） |
| DELETE | `/api/v1/metrics/{id}` | 删除 |
| POST | `/api/v1/metrics/preview` | 映射预览，不落库 |
| GET | `/api/v1/query` | 当前序列查询，参数 `metric`、`labels`、`start`、`end` |
| GET | `/api/v1/events` | 事件查询，参数 `receiver_id`、`status`、`limit` |
| POST | `/api/v1/events/{id}/preview` | 用已保存 payload 重放映射，不写库 |
| GET | `/api/v1/audit` | 管理审计记录，参数 `limit`（1–500） |
| GET | `/api/v1/status` | 运行状态、计数、数据源摘要 |
| GET | `/api/v1/backup` | 备份计划与最近一次结果 |
| POST | `/api/v1/backup` | 立即执行一次 `VACUUM INTO` 备份 |
| POST | `/api/v1/rebuild` | 启动重建任务 |
| GET | `/api/v1/rebuild/{job_id}` | 查询重建任务 |
| GET | `/healthz` | 健康检查（三个监听端口都提供） |

列表响应不使用统一 `items` 键：Receiver 为 `receivers`，指标为 `metrics`，事件为 `events`，审计为 `audit`。尚未实现 `/api/v1/errors`、`/api/v1/series` 与分页参数，后续里程碑补齐。

## 13.2 数据接收 API（8081）

```text
POST /ingest/{slug}
Authorization: Bearer <TOKEN>
Content-Type: application/json
```

响应体：

```json
{"status":"accepted","event_key":"gitea-job-12345-completed-success","observations":2,"duplicate":false}
```

## 13.3 指标出口（9090）

```text
GET /metrics       Prometheus 文本格式
GET /healthz       存活检查
```

9090 不提供管理 API、不提供交互式文档，且只允许 GET。

## 13.4 错误格式

所有错误统一为：

```json
{
  "error": {
    "code": "mapping_failed",
    "message": "label 'runner' path $.workflow_job.runner_name is empty",
    "details": [{"path": "$.workflow_job.runner_name", "reason": "empty"}]
  }
}
```

- 不返回堆栈、SQL 或文件路径。
- 错误码稳定，前端据此做提示分支。

## 13.5 兼容性

- 路径前缀 `/api/v1`，破坏性变更递增主版本。
- 指标输出遵循 Prometheus 文本格式，不新增私有协议。
- 管理 API 默认不做应用层鉴权；设置 `MH_ADMIN_TOKEN` 后要求 `Authorization: Bearer`，安全边界见 §14。

---

# 14. 安全

## 14.1 威胁模型与边界

| 资产 | 风险 | 控制 |
|---|---|---|
| 配置与指标定义 | 被篡改、被删除 | NetworkPolicy 限制管理端口；审计记录 |
| Receiver Token | 泄露 | 只存哈希；日志脱敏；轮换 |
| 事件 payload | 泄露业务数据 | 24h 后清除；不写日志正文 |
| 出站请求 | SSRF | 目标校验、地址黑名单、禁重定向 |
| 指标出口 | 信息暴露 | 只允许 Prometheus 抓取 |

**真正的管理鉴权边界是 Kubernetes RBAC**：能 `pods/portforward` 的人等同管理员。平台不做登录，是因为再加一层应用内认证无法提升这一层的安全性，只会增加运维负担。

要注意 port-forward 的实际路径：连接由 kubelet 发起，在 Pod 看来来源是节点而不是工作站。启用 default-deny 后，要么放行节点网段，要么接受 port-forward 被策略拦截；这也是不能用 NetworkPolicy 代替管理鉴权的原因。

## 14.2 不做登录的补偿措施

1. 管理面与 ingest 分端口，数据来源工作负载无法访问管理 API。
2. NetworkPolicy 默认拒绝，仅按端口放行必要来源。
3. 管理 API 的写操作全部写审计记录。
4. 管理 API 不暴露交互式文档与 OpenAPI 文档（生产配置关闭）。
5. 请求体、字段长度、系列数均有硬上限。
6. 9090 只读，且不监听管理路由。

## 14.3 入站

- `/ingest`：Bearer Token，常量时间比较；按 Receiver 限流（默认 60 次/分钟，突发 120）。
- 请求体上限 1 MiB；JSON 深度 32；数组长度上限 1000。
- 拒绝非 JSON Content-Type。
- 管理 API：默认无应用层鉴权；设置 `MH_ADMIN_TOKEN` 后要求 Bearer。网络隔离与 RBAC 仍是主要边界。
- 所有监听绑定 `0.0.0.0`，隔离由 NetworkPolicy 完成；不使用 Unix Socket 与 sidecar。

## 14.4 出站（pull / probe）

见 §5.5。补充：

- 不允许配置自定义 Header、Cookie、认证信息。
- 不允许访问 Kubernetes API Server 地址（`kubernetes.default.svc`）。
- 解析后的 IP 必须在允许网段内；每次请求前复核。
- 失败原因对外只返回摘要，详细内容写本地日志。

## 14.5 日志与数据

- 不记录 Token、Authorization Header、完整 payload。
- 错误日志记录 Receiver、事件键、错误码、截断后的字段路径。
- 审计日志保留 180 天。
- 数据库文件权限 `0600`，仅运行用户可读。
- 备份文件与数据库同权限，且不包含 Token 明文（只含哈希）。

---

# 15. 资源与性能

## 15.1 资源预算

| 资源 | Request | Limit |
|---|---:|---:|
| CPU | 100m | 1 |
| Memory | 256Mi | 1Gi |
| Storage | 1Gi PVC | — |

前端为静态资源，运行期无 Node 进程。以上是 Helm Chart 的初始值，不是实测承诺；内存上限按 5 万系列预留。

## 15.2 目标容量

以“少量 Job、Runner 与服务健康事件”为目标：

- 推送：峰值 10 次/秒，常态远低于此。
- pull：最多 20 个目标，间隔 ≥ 15 秒。
- probe：最多 50 个目标，间隔 ≥ 15 秒。
- 系列数：≤ 5 万。
- 事件日志：≤ 10 万行（7 天保留）。

超过上述规模时，先评估 SQLite 写入与观测表增长，再决定是否引入批量写入或外部存储。

2026-12-08 实测（Windows 开发机，单进程，`scripts/load_test.py`）：10,000 个系列、2 个
metric、并发 16，写入耗时 38.4 秒（约 260 events/s，p50/p95/p99 =
58/119/142 ms），`/metrics` 抓取 18 ms、528 KB。该结果只用于回归观察，不是生产
SLA；生产部署后应在目标节点复测。

## 15.3 优化方向

- 单进程、单写锁，减少锁竞争与上下文切换。
- SQLite WAL，读写分离。
- 内存状态与桶，抓取不触库。
- 观测表按时间索引，清理分批执行。
- 限制基数与 payload 大小。
- 避免在请求路径上做全表扫描。

---

# 16. 部署与恢复

## 16.1 Helm Chart

```text
deploy/helm/metrics-hub/
├── Chart.yaml
├── values.yaml
├── values.schema.json
└── templates/
    ├── deployment.yaml
    ├── service.yaml
    ├── service-exporter.yaml
    ├── pvc.yaml
    ├── configmap.yaml
    ├── secret.yaml
    ├── serviceaccount.yaml
    ├── networkpolicy.yaml
    ├── servicemonitor.yaml
    └── _helpers.tpl
```

关键配置（`deploy/helm/metrics-hub/values.yaml`）：

```yaml
replicaCount: 1
image:
  repository: registry.example.com/merlin/metrics-hub
  tag: ""                      # 默认 Chart.appVersion；生产用不可变 tag
service:
  hubPort: 8080
  ingestPort: 8081
  metricsPort: 9090
persistence:
  enabled: true
  size: 1Gi
  storageClass: ""             # 空表示集群默认 StorageClass
  accessMode: ReadWriteOnce
ingress:
  enabled: false               # 只建议暴露 hub；ingest 保持集群内
serviceMonitor:
  enabled: false               # 需要 Prometheus Operator CRD
networkPolicy:
  enabled: false               # 启用后按 Git 服务器/监控命名空间收窄
```

- Deployment 固定 `strategy: Recreate`，PVC 为 `ReadWriteOnce`，不允许多副本。
- 镜像由仓库根目录的 `Dockerfile` 构建：Node 阶段生成 `frontend/out`，Python 阶段
  执行 `pip install .` 并把静态文件复制到 `app/web`，运行 `python -m app.main`。
- 管理 API 默认不做应用层认证；设置 `hub.adminToken` 或
  `hub.existingAdminSecret` 后启用 Bearer 校验，供跨网络部署使用。
- Receiver Token 存在 SQLite 中，不进入 Helm values；接入端口只对 Git 服务器开放。
- 备份为可选的进程内每日任务（`backup.enabled`），也可从 UI/API 手动触发；
  `deploy/README.md` 给出 PVC 上的在线 `VACUUM INTO` 备份与恢复步骤。

第一版不需要 Kubernetes Operator。

## 16.2 备份与恢复

v1 提供可选的进程内每日备份：`backup.enabled=true` 时，进程在本地时间
`backup.hour`（默认 03:00）用 SQLite 在线备份（`VACUUM INTO`）写入 PVC 上的
`backups/` 目录；也可以从设置页或 `POST /api/v1/backup` 手动触发。默认关闭，
因为备份与主库同卷，需要为保留份数预留空间。

- 文件名包含日期与 schema 版本：`metrics-hub-20261208-v1.sqlite`。
- 保留最近 `backup.retention` 份（默认 7 份）。
- 备份完成后执行 `PRAGMA integrity_check`；失败时保留主库、记录错误并暴露在
  `/api/v1/backup` 与 `metrics_hub_backup_last_success_timestamp_seconds`。
- 备份与主库同卷，容量需覆盖 7 份副本；数据库增长较快时，改用独立备份 PVC 或外部对象存储。
- 不使用挂载同一 RWO 卷的 CronJob：Longhorn 上跨节点挂载会失败，且与主 Pod 争抢卷。
- 如需异地备份，由外部任务从 PVC 拉取，或在 PVC 上再同步到对象存储。

恢复步骤：

1. 缩容到 0。
2. 备份当前数据库文件。
3. 用备份文件替换主库，删除残留的 `-wal` 与 `-shm`。
4. 启动 Pod，等待迁移与恢复完成。
5. 核对 `/metrics` 中的计数与窗口值。

## 16.3 重启恢复

见 §11.1。验收要点：

- Counter 值不倒退（除非从旧备份恢复）。
- Gauge 保留最后事件时间，旧事件不会覆盖新状态。
- Histogram 的桶、sum、count 完整恢复。
- 窗口值在 ±1 桶宽误差内与重启前一致。
- 去重记录生效，重投事件不重复计数。

## 16.4 版本与回滚

- 启动时自动执行 Alembic `upgrade head`；旧版本 `create_all` 建出的库会核对表完整性后
  标记为当前 head，不丢数据。升级前仍先备份。
- 迁移必须向后兼容一个版本，便于滚动回滚。
- 备份文件名带 schema 版本，禁止用新版本备份恢复到旧版本。
- 镜像 tag 使用不可变标签（如 git sha），不使用 `latest`。

## 16.5 接入与 Grafana 示例

- [`deploy/examples/README.md`](../deploy/examples/README.md)：Gitea Webhook、pull、
  probe、Prometheus 抓取配置。
- [`deploy/examples/grafana-dashboard.json`](../deploy/examples/grafana-dashboard.json)：
  可直接导入的 Grafana Dashboard。

---

# 17. 开发路线

v1 范围为 Phase 1–6。每个阶段结束时系统可运行，不做“最后一起集成”。

## Phase 1：核心链路

- [x] 单进程三监听骨架。
- [x] SQLite schema（启动时 Alembic 自动迁移，旧库自动 stamp）。
- [x] Receiver CRUD（push/pull/probe）。
- [x] Metric Definition CRUD。
- [x] JSONPath 映射与校验。
- [x] Gauge + Counter。
- [x] 自定义 Collector 与 `/metrics`。
- [x] Bearer Token 鉴权。

验收：创建 Receiver，发送 JSON，`curl :9090/metrics` 能看到正确指标。

## Phase 2：可靠性与状态

- [x] 事件键与去重（唯一索引）。
- [x] event_journal + event_observations。
- [x] metric_state 持久化与启动恢复。
- [x] 乱序处理与陈旧事件。
- [x] 保留期与清理任务。
- [x] ingest_errors；[x] 审计记录（`admin_audit` + `GET /api/v1/audit`）。

验收：重复投递不重复计数；重启后计数与状态不变；乱序事件不覆盖新值。

## Phase 3：窗口与直方图

- [x] Histogram（桶、sum、count、`_created`）。
- [x] 1h / 24h / 7d 窗口。
- [x] 启动时从观测表重建窗口。
- [x] 最后事件时间指标。
- [x] 基数限制与截断策略。

验收：窗口值在重启后保持；窗口值与 `increase(counter[7d])` 在允许误差内一致。

## Phase 4：pull 与 probe

- [x] pull 调度器与失败退避。
- [x] probe 调度器与 `probe_*` 指标。
- [x] probe_state 持久化。
- [x] SSRF 校验与出站限制。
- [x] 自身指标（`metrics_hub_*`）。

验收：一个拉取目标和一个探测目标能稳定产出指标；非法目标在保存时被拒绝。

## Phase 5：WebUI

- [x] 静态导出与 FastAPI 托管。
- [x] Dashboard。
- [x] Receiver 管理（三种类型）。
- [x] Metric Builder 与映射编辑器。
- [x] Series Explorer。
- [x] Event Viewer；[x] 用历史事件重放预览（保存的事件 payload 24 小时内有效）。

验收：不修改代码即可完成“新建 Receiver → 配映射 → 看到指标”。

## Phase 6：部署与文档

- [x] Helm Chart（Recreate、PVC、三端口）。
- [x] NetworkPolicy 与 ServiceMonitor（默认关闭，按需启用）。
- [x] 进程内备份与恢复流程。
- [x] Gitea Webhook、pull、probe 示例（`deploy/examples/README.md`）。
- [x] Grafana Dashboard 示例（`deploy/examples/grafana-dashboard.json`）。
- [x] 部署与运维文档。

验收：在 RKE2 中部署，接入真实 Gitea Job 与至少一个探测目标。

## Phase 7（后续）

- 分布式聚合层。
- 自定义窗口。
- OpenTelemetry Metrics 接入。
- 更多变换算子与模板市场。

---

# 18. 后续演进：分布式

单机版明确不做分布式。未来扩容时增加**聚合层**，而不是把单机改成多写：

```text
Prometheus ──▶ Gateway / Aggregator ──▶ Hub 实例 A（分片 0..N）
                                     ├─▶ Hub 实例 B（分片 N..M）
                                     └─▶ ...
```

约束与准备：

- 分片键使用 `receiver_id`，同一 Receiver 的指标只落在一个实例。
- `/metrics` 必须是“可组合”的：每个实例只输出自己负责的系列，聚合层按标签合并。
- 当前固定的单抓取目标由聚合层保持，Prometheus 配置仍然只写一次。
- 状态存储从 SQLite 迁移到共享存储，或每实例独立 SQLite + 全局路由。
- 事件去重需要跨实例一致性，由共享存储或按 Receiver 粘滞路由保证。
- 观测表与窗口重建逻辑保持不变，只是数据源变成远端存储。

因此 v1 需要在代码中预留：

1. `StateStore` 接口（应用观测、读取快照、列出序列）。
2. 所有状态表都带 `receiver_id`。
3. 自定义 Collector（而非全局 Registry）。
4. 窗口重建与查询接口不依赖本地文件路径。

---

# 19. 最终设计决策

| 项目 | 最终方案 |
|---|---|
| 产品定位 | 有状态、可配置的 Prometheus 指标接入层 |
| 进程模型 | 单进程、三监听（8080 / 8081 / 9090） |
| 前端 | Next.js 静态导出，由 FastAPI 托管 |
| 后端 | FastAPI + Uvicorn |
| 数据库 | SQLite（WAL） |
| 部署 | Kubernetes / Helm，单副本，Recreate |
| 管理入口 | kubectl port-forward |
| 管理鉴权 | 默认无应用层登录；可设 `MH_ADMIN_TOKEN` 启用 Bearer；边界为 RBAC + NetworkPolicy |
| 数据来源 | push / pull / probe |
| 数据接收 | `POST /ingest/{slug}` + Bearer Token |
| Token 轮换 | 仅应急，不设定期轮换；默认宽限 24 小时 |
| pull / probe | 仅集群内免鉴权端点 |
| 指标类型 | Gauge / Counter / Histogram |
| 聚合模式 | Instant / Cumulative / Windowed |
| 窗口 | 1h / 24h / 7d |
| 窗口存储 | 内存桶 + 观测表重建（无独立窗口表） |
| 幂等 | `(receiver_id, event_key)` 唯一索引；保留 7 天 |
| 指标出口 | 固定 `:9090/metrics` |
| Prometheus | 固定 Scrape Job |
| Grafana | PromQL 查询 |
| 网络入口 | ClusterIP，无 Ingress |
| 外部依赖 | 无 PostgreSQL、Redis、消息队列 |
| 备份 | 进程内每日备份到 PVC，保留 7 份 |
| 许可证 | Apache-2.0 |

# 20. 项目理念

**Configure once, ingest anywhere, keep the state, expose to Prometheus.**

平台不试图取代现有监控生态：它填补“应用数据”与“Prometheus 指标”之间的空白，并作为这些指标的权威状态持有者，让 WebUI、Grafana 与告警系统都能消费同一份事实。
