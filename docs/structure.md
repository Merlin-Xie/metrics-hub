# Merlin Metrics Hub — Project Structure

> 本文件描述 v0.2.0 的目标仓库结构。当前仓库仍处于“文档先行”阶段，`backend/`、`frontend/` 等目录尚未创建。

## 1. Repository Overview

```text
merlin-metrics-hub/
├── backend/                    # FastAPI 单进程（三监听）与指标运行时
├── frontend/                   # Next.js 静态导出管理界面
├── deploy/                     # Kubernetes / Helm 部署资源
├── docs/                       # 项目文档
├── examples/                   # 接入示例
├── scripts/                    # 开发与维护脚本
├── tests/                      # 跨组件与集成测试
├── .gitea/                     # Gitea Actions workflows
├── .editorconfig
├── .gitignore
├── Makefile
├── README.md
├── LICENSE
└── CONTRIBUTING.md
```

仓库托管在 Gitea，不使用 `.github/`。

---

## 2. Backend

单进程内承载三个 ASGI 应用、写入管道、状态运行时和调度器。

### 2.1 进程与监听

| 监听 | 应用 | 职责 |
|---:|---|---|
| 8080 | Hub App | 静态 UI、管理 API、健康检查 |
| 8081 | Ingest App | `/ingest/{slug}`、鉴权、限流 |
| 9090 | Metrics App | `/metrics`、健康检查 |

三个应用共享同一个 `Runtime` 与同一个 SQLite 连接池；由 `app/main.py` 在同一事件循环内启动。

```text
backend/
├── app/
│   ├── main.py                 # 进程入口：asyncio + 三个 uvicorn.Server
│   ├── config.py               # 环境变量与运行配置
│   │
│   ├── apps/
│   │   ├── hub.py              # :8080 Hub App（API + 静态资源 + SPA 回退）
│   │   ├── ingest.py           # :8081 Ingest App
│   │   └── metrics.py          # :9090 Metrics App（只读）
│   │
│   ├── api/
│   │   ├── router.py           # 管理 API 路由注册
│   │   └── routes/
│   │       ├── receivers.py    # Receiver CRUD / rotate-token / test
│   │       ├── metrics.py      # Metric Definition CRUD
│   │       ├── preview.py      # 映射预览
│   │       ├── series.py       # 当前系列快照
│   │       ├── events.py       # 事件查询
│   │       ├── errors.py       # 接收错误查询
│   │       ├── runtime.py      # Runtime / 数据库状态
│   │       ├── audit.py        # 审计记录
│   │       └── health.py       # /healthz
│   │
│   ├── core/
│   │   ├── security.py         # Token 哈希与常量时间比较
│   │   ├── ratelimit.py        # 按 Receiver 的令牌桶
│   │   ├── validation.py       # 指标名 / 标签名 / 前缀校验
│   │   ├── exceptions.py       # 应用异常与错误码
│   │   ├── logging.py          # 结构化日志与脱敏
│   │   └── constants.py        # 保留前缀、限制值
│   │
│   ├── models/
│   │   ├── receiver.py
│   │   ├── metric.py
│   │   ├── event.py
│   │   ├── observation.py
│   │   ├── metric_state.py
│   │   ├── probe_state.py
│   │   ├── ingest_error.py
│   │   └── audit.py
│   │
│   ├── schemas/
│   │   ├── receiver.py
│   │   ├── metric.py
│   │   ├── mapping.py
│   │   ├── event.py
│   │   ├── series.py
│   │   ├── runtime.py
│   │   └── common.py
│   │
│   ├── services/
│   │   ├── receiver_service.py # Receiver 生命周期与 Token 轮换
│   │   ├── metric_service.py   # 指标定义校验与版本管理
│   │   ├── ingest_service.py   # 推送事件编排
│   │   ├── pull_service.py     # 拉取结果接入（复用映射管道）
│   │   ├── probe_service.py    # 探测结果写入 probe_state
│   │   ├── event_service.py    # 事件查询与重放预览
│   │   ├── series_service.py   # 序列快照与基数统计
│   │   ├── runtime_service.py  # 状态与健康信息
│   │   ├── cleanup_service.py  # 保留期清理
│   │   └── backup_service.py   # 进程内在线备份
│   │
│   ├── engine/
│   │   ├── mapper/
│   │   │   ├── jsonpath.py     # JSONPath 受限子集
│   │   │   ├── transformer.py  # none / scale / timestamp_diff / value_map
│   │   │   ├── validator.py    # 映射配置校验
│   │   │   └── preview.py      # 预览与 Prometheus 文本生成
│   │   │
│   │   ├── metrics/
│   │   │   ├── collector.py    # 自定义 Collector（读 Runtime 快照）
│   │   │   ├── naming.py       # 指标 / 标签命名规则
│   │   │   └── buckets.py      # Histogram 桶处理
│   │   │
│   │   ├── state/
│   │   │   ├── store.py        # StateStore 协议（为分布式预留）
│   │   │   ├── series.py       # 内存序列与基数控制
│   │   │   ├── window.py       # 时间桶、运行和、重建
│   │   │   └── probe.py        # 探测状态
│   │   │
│   │   ├── scheduler/
│   │   │   ├── scheduler.py    # 定时任务、并发上限、退避
│   │   │   ├── pull.py         # 拉取任务
│   │   │   ├── probe.py        # 探测任务
│   │   │   └── ssrf.py         # 目标校验与地址黑名单
│   │   │
│   │   ├── runtime.py          # 启动装配、恢复、写锁
│   │   └── recovery.py         # 状态与窗口恢复
│   │
│   ├── storage/
│   │   ├── database.py         # 引擎、会话、PRAGMA
│   │   ├── base.py             # SQLAlchemy Declarative Base
│   │   ├── repositories/
│   │   │   ├── receiver.py
│   │   │   ├── metric.py
│   │   │   ├── event.py
│   │   │   ├── observation.py
│   │   │   ├── state.py
│   │   │   ├── probe.py
│   │   │   ├── error.py
│   │   │   └── audit.py
│   │   └── migrations/         # Alembic
│   │
│   └── web/                    # frontend `out/` 的构建产物（镜像内复制）
│
├── alembic.ini
├── pyproject.toml
├── uv.lock
├── Dockerfile                  # 多阶段：Node 构建静态资源 → Python 运行时
└── README.md
```

### 2.2 Module Responsibilities

| Module | Responsibility |
|---|---|
| `apps` | 三个 ASGI 应用的装配，不包含业务逻辑 |
| `api` | 路由、请求校验、错误码映射 |
| `core` | 安全、限流、命名校验、日志、常量 |
| `models` | SQLAlchemy 模型 |
| `schemas` | Pydantic 请求 / 响应模型 |
| `services` | 业务编排（接入、拉取、探测、清理、备份） |
| `engine.mapper` | JSONPath、变换、校验、预览 |
| `engine.metrics` | 自定义 Collector、命名、桶 |
| `engine.state` | 内存状态、窗口桶、StateStore 协议 |
| `engine.scheduler` | pull / probe 调度与 SSRF 校验 |
| `engine.runtime` | 启动、恢复、写锁、状态装配 |
| `storage` | SQLite 持久化与仓储 |
| `web` | 静态 UI 构建产物 |

### 2.3 Backend Design Notes

- API 层只做协议转换，业务逻辑放在 services。
- `engine` 不依赖 FastAPI、请求对象或 HTTP 上下文。
- `/metrics` 只读内存快照，禁止在抓取路径上执行 SQL。
- 所有状态表带 `receiver_id`，为未来按 Receiver 分片预留。
- `StateStore` 是接口，SQLite 实现只是其中一种。
- 写路径统一经过 `runtime` 的单把异步锁：事务提交后再更新内存。
- 指标定义在写入 Registry 之前完成命名、前缀、组合与基数校验。
- 保留前缀 `metrics_hub_` / `probe_` 由 `core.constants` 统一维护。

---

## 3. Frontend

Next.js App Router，`output: 'export'` 静态导出，运行时无 Node。

```text
frontend/
├── src/
│   ├── app/
│   │   ├── layout.tsx
│   │   ├── page.tsx                    # 重定向到 /dashboard
│   │   ├── globals.css
│   │   │
│   │   ├── dashboard/page.tsx
│   │   │
│   │   ├── receivers/
│   │   │   ├── page.tsx                # 列表 + 新建入口
│   │   │   └── detail/page.tsx         # ?id=<uuid>
│   │   │
│   │   ├── metrics/
│   │   │   ├── page.tsx
│   │   │   └── detail/page.tsx         # ?id=<uuid>
│   │   │
│   │   ├── series/page.tsx
│   │   ├── events/page.tsx
│   │   └── settings/page.tsx
│   │
│   ├── components/
│   │   ├── ui/                         # shadcn/ui
│   │   ├── layout/                     # Sidebar / Header / Nav
│   │   ├── dashboard/
│   │   ├── receivers/                  # push / pull / probe 表单
│   │   ├── metrics/                    # Metric Builder
│   │   ├── mapping/                    # JSONPath 与标签编辑器
│   │   ├── series/                     # 序列表格与过滤
│   │   ├── events/
│   │   └── common/
│   │
│   ├── features/
│   │   ├── receivers/
│   │   ├── metrics/
│   │   ├── series/
│   │   ├── events/
│   │   └── dashboard/
│   │
│   ├── lib/
│   │   ├── api.ts                      # 同源 API 客户端
│   │   ├── utils.ts
│   │   └── validators.ts
│   │
│   ├── hooks/
│   ├── types/
│   └── config/
│
├── public/
├── package.json
├── pnpm-lock.yaml
├── next.config.ts                      # output: 'export'
├── tsconfig.json
├── components.json
└── README.md
```

### Frontend Notes

- 不使用服务端渲染、Server Actions、ISR、Route Handlers。
- 不使用动态路由段；详情页通过查询参数传递 id。
- 与 API 同源，不配置 CORS。
- `next build` 产物 `out/` 在镜像构建阶段复制到 `backend/app/web/`。
- 前端不包含 Token 或任何服务端凭据。

### Important Frontend Features

| Feature | Description |
|---|---|
| Dashboard | Runtime 状态、事件统计、备份状态 |
| Receiver Manager | 三种来源类型的创建、编辑、启停、Token 轮换 |
| Metric Builder | 指标类型、聚合模式、窗口、桶配置 |
| Mapping Editor | JSONPath、标签、变换、扇出 |
| Data Preview | 映射结果与 Prometheus 输出预览 |
| Series Explorer | 当前序列、当前值、最后事件时间 |
| Event Viewer | 原始事件、映射结果、去重判定 |
| Settings | 保留期、限流、备份的只读展示与审计 |

---

## 4. Deployment

```text
deploy/
├── helm/
│   └── metrics-hub/
│       ├── Chart.yaml
│       ├── values.yaml
│       ├── values.schema.json
│       ├── templates/
│       │   ├── deployment.yaml          # strategy: Recreate
│       │   ├── service.yaml             # 8080 + 8081
│       │   ├── service-exporter.yaml    # 9090
│       │   ├── pvc.yaml
│       │   ├── configmap.yaml
│       │   ├── secret.yaml
│       │   ├── serviceaccount.yaml
│       │   ├── networkpolicy.yaml       # 按端口放行
│       │   ├── servicemonitor.yaml
│       │   └── _helpers.tpl
│       └── README.md
│
├── kubernetes/
│   ├── namespace.yaml
│   └── network-policy.yaml
│
└── monitoring/
    ├── prometheus-scrape-config.yaml
    └── grafana-dashboard.json
```

### Deployment Components

- **Hub Service**：8080（管理）与 8081（数据接收）。
- **Exporter Service**：9090（Prometheus）。
- **PVC**：SQLite 与备份文件，RWO。
- **Deployment**：单副本，`Recreate`，非 root，只读根文件系统。
- **NetworkPolicy**：8081 仅放行数据来源；9090 仅放行 Prometheus；8080 仅管理来源。
- **ServiceMonitor**：可选，指向 9090。

---

## 5. Examples

```text
examples/
├── gitea/
│   ├── webhook-payload.json
│   ├── receiver-config.json
│   ├── metric-definitions.json
│   └── README.md
│
├── pull/
│   ├── status-endpoint.json
│   ├── receiver-config.json
│   └── README.md
│
├── probe/
│   ├── receiver-config.json
│   └── README.md
│
├── curl/
│   ├── send-event.sh
│   └── README.md
│
└── generic/
    ├── event-payload.json
    └── receiver-config.json
```

---

## 6. Documentation

```text
docs/
├── merlin-metrics-hub-CN.md      # 中文设计主文档
├── merlin-metrics-hub-EN.md      # English design
├── structure.md                  # 目标仓库结构（本文件）
├── ARCHITECTURE.md
├── API_REFERENCE.md
├── DATABASE_SCHEMA.md
├── METRIC_MAPPING.md
├── SOURCES.md              # push / pull / probe
├── WINDOWS.md              # 窗口语义与精度
├── SECURITY.md             # 威胁模型与 NetworkPolicy
├── DEPLOYMENT.md
├── CONFIGURATION.md
├── OPERATIONS.md           # 备份、恢复、保留期
├── DEVELOPMENT.md
└── ROADMAP.md
```

设计主文档与结构文档均位于 `docs/`，`README.md` 只在仓库根目录保留入口。

---

## 7. Tests

```text
tests/
├── backend/
│   ├── test_receivers.py
│   ├── test_metrics.py
│   ├── test_mapping.py
│   ├── test_mapping_fanout.py
│   ├── test_ingestion.py
│   ├── test_idempotency.py
│   ├── test_ordering.py
│   ├── test_aggregation.py
│   ├── test_windows.py          # 含重启重建与精度
│   ├── test_runtime.py
│   ├── test_collector.py
│   ├── test_pull.py
│   ├── test_probe.py
│   ├── test_ssrf_guard.py
│   ├── test_retention.py
│   └── test_backup.py
│
├── frontend/
│   ├── components/
│   └── features/
│
├── integration/
│   ├── test_ingest_to_export.py
│   ├── test_pull_to_export.py
│   ├── test_probe_to_export.py
│   ├── test_database_recovery.py
│   └── test_metric_lifecycle.py
│
└── fixtures/
    ├── payloads/
    ├── mappings/
    └── metric-definitions/
```

测试要点：

- 时钟必须可注入，窗口、乱序、保留期用例不依赖真实时间。
- 使用临时 SQLite 文件而非内存库，覆盖 WAL 与重启路径。
- 端到端用例直接抓取 9090，断言文本输出而非内部对象。

---

## 8. Development Scripts

```text
scripts/
├── dev-backend.sh
├── dev-frontend.sh
├── build-images.sh
├── build-chart.sh
├── lint.sh
├── test.sh
├── e2e.sh
└── generate-api-types.sh
```

`build-images.sh` 负责两阶段构建：前端静态导出 → 复制进后端镜像。

---

## 9. Recommended Development Order

| Phase | Main Directories | Deliverables |
|---|---|---|
| 1 | `backend/app/{main,apps,storage}` | 单进程三监听、SQLite、Receiver / Metric CRUD |
| 2 | `backend/app/engine/{mapper,state}` | 映射、Gauge / Counter、Collector、`/metrics` |
| 3 | `backend/app/services`, `storage/repositories` | 事件键、去重、journal、observations、恢复 |
| 4 | `engine/{metrics,state}` | Histogram、1h / 24h / 7d 窗口与重建 |
| 5 | `engine/scheduler`, `services/pull*`, `probe*` | pull / probe、SSRF、自身指标 |
| 6 | `frontend/src` | 静态 UI、Metric Builder、Series Explorer |
| 7 | `deploy/helm`, `examples`, `docs` | Helm、NetworkPolicy、备份、接入示例 |

每个阶段结束都应可运行，并在 `tests/` 中有对应用例。

---

## 10. Architecture Principles

1. **Separation of Concerns** — API、业务编排、指标引擎、存储彼此独立。
2. **Single Process, Shared State** — 三个监听共享一个 Runtime，`/metrics` 只读内存。
3. **The Hub Owns State** — 当前值、窗口、探测结果与事件历史都在平台内，Prometheus 只是采样消费者。
4. **Runtime First** — 抓取不触库，窗口预聚合成内存桶。
5. **Durable by Default** — 事务先于内存更新；重启后可恢复计数、分布与窗口。
6. **Configuration Driven** — 新增来源与指标不需要改代码，也不需要改 Prometheus 配置。
7. **Network-Isolated Management** — 管理面不做应用登录，边界是 RBAC + NetworkPolicy + 端口拆分。
8. **Lightweight** — SQLite、单进程、无外部中间件；规模增长时通过聚合层扩展，而不是改造单机写入。
9. **Composable Metrics Endpoint** — `/metrics` 只输出本实例负责的系列，为未来分片与聚合预留。
