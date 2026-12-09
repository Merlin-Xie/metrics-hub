# Merlin Metrics Hub — Project Structure

> 本文描述 v0.1.0 的实际仓库结构与模块边界。目录和文件以仓库为准；设计细节见
> [`merlin-metrics-hub-CN.md`](merlin-metrics-hub-CN.md)。

## 1. Repository Overview

```text
metrics-open-platform/
├── backend/                    # FastAPI 单进程（三监听）、指标运行时与测试
├── frontend/                   # Next.js 静态导出管理界面
├── deploy/                     # Helm Chart、部署说明与接入示例
│   ├── helm/metrics-hub/
│   └── examples/
├── docs/                       # 设计文档与仓库结构
├── scripts/                    # 压测脚本
├── .gitea/workflows/           # Gitea Actions CI
├── .dockerignore
├── .gitignore
├── Dockerfile                  # 多阶段：Node 构建静态 UI → Python 运行时
├── README.md                   # 部署、接入、PromQL 主入口
└── LICENSE
```

仓库托管在 Gitea，不使用 `.github/`。根目录不保留 `examples/`、`tests/` 或
`Makefile`；接入示例在 `deploy/examples/`，后端测试在 `backend/tests/`。

---

## 2. Backend

单进程内承载三个 ASGI 应用、写入管道、状态运行时与后台调度器。

### 2.1 进程与监听

| 监听 | 应用 | 职责 |
|---:|---|---|
| 8080 | Hub App | 静态 UI、管理 API、健康检查 |
| 8081 | Ingest App | `/ingest/{slug}`、鉴权、限流 |
| 9090 | Metrics App | `/metrics`、健康检查 |

三个应用共享同一个 `AppState`（Registry、Collector、数据库、调度器），由
`app/main.py` 在同一个事件循环内启动。

### 2.2 实际目录

```text
backend/
├── app/
│   ├── main.py                 # 入口：asyncio + 三个 uvicorn.Server、信号处理
│   ├── config.py               # MH_* 环境变量与 Settings
│   │
│   ├── apps/
│   │   ├── admin.py            # :8080 Hub App（API + 静态资源 + 审计中间件）
│   │   ├── ingest.py           # :8081 Ingest App
│   │   └── metrics.py          # :9090 Metrics App（只读）
│   │
│   ├── api/
│   │   ├── admin_api.py        # 管理路由：receivers / metrics / events / query / rebuild / backup / audit
│   │   ├── ingest_api.py       # POST /ingest/{slug}、NDJSON、请求体上限
│   │   ├── metrics_api.py      # GET /metrics
│   │   ├── health.py           # /healthz
│   │   ├── deps.py             # hub()、可选 admin Bearer
│   │   └── errors.py           # 统一错误体与异常处理
│   │
│   ├── core/
│   │   ├── security.py         # Token 生成、SHA-256、常量时间比较
│   │   ├── validation.py       # 指标名 / 标签 / 桶 / 映射组合校验
│   │   ├── errors.py           # AppError 与错误码
│   │   └── constants.py        # 限制值、保留前缀、窗口规格、schema 版本
│   │
│   ├── engine/
│   │   ├── mapper/             # 受限 JSONPath、变换、映射编译与执行
│   │   │   ├── jsonpath.py
│   │   │   ├── transformer.py
│   │   │   ├── validator.py
│   │   │   ├── models.py
│   │   │   └── mapper.py
│   │   ├── metrics/
│   │   │   └── collector.py    # 内存序列、窗口桶、Prometheus 文本渲染
│   │   ├── sources/
│   │   │   ├── config.py       # push/pull/probe source_config 规范化
│   │   │   ├── outbound.py     # SSRF 校验、HTTP 抓取/探测
│   │   │   ├── scheduler.py    # pull/probe 调度、退避、并发上限
│   │   │   ├── metrics.py      # probe_* 与 pull 自监控指标
│   │   │   └── types.py
│   │   └── state/
│   │       ├── runtime.py      # Registry、DefinitionRuntime、labels_hash
│   │       └── state.py        # AppState：数据库、恢复、调度器、备份
│   │
│   ├── schemas/
│   │   └── admin.py            # Receiver/Metric 创建/更新请求模型
│   │
│   ├── services/
│   │   ├── receiver_service.py # Receiver 生命周期与 Token 轮换
│   │   ├── metric_service.py   # 指标定义 CRUD、版本与序列失效
│   │   ├── event_service.py    # 推送事件编排、去重、观测落库
│   │   ├── pull_service.py     # 拉取结果接入
│   │   ├── probe_service.py    # 探测结果写入 probe_state
│   │   ├── preview_service.py  # 映射预览
│   │   ├── query_service.py    # 序列查询与重建任务
│   │   ├── cleanup_service.py  # 保留期清理
│   │   ├── backup_service.py   # VACUUM INTO 备份与调度
│   │   ├── audit_service.py    # 管理写操作审计中间件
│   │   └── source_common.py    # ingest_errors 记录
│   │
│   ├── storage/
│   │   ├── database.py         # async engine、PRAGMA、会话、完整性检查
│   │   ├── base.py             # SQLAlchemy Declarative Base
│   │   ├── models.py           # receivers/metrics/journal/observations/state/probe/errors/audit
│   │   ├── migrate.py          # 启动时 Alembic upgrade + 旧库 stamp
│   │   └── __init__.py
│   │
│   └── web/                    # frontend out/ 的构建产物（镜像内复制）
│
├── migrations/                 # Alembic（env.py、script.py.mako、versions/）
├── alembic.ini
├── pyproject.toml
├── README.md
└── tests/
    ├── conftest.py             # 临时数据目录、AppState、三个 ASGI client
    ├── test_e2e.py             # 推送/去重/乱序/窗口/轮换/序列失效
    ├── test_engine.py          # JSONPath、映射、collector
    ├── test_sources.py         # pull/probe、SSRF、probe 指标
    ├── test_maintenance.py     # 备份、清理、恢复
    ├── test_audit.py
    ├── test_migrations.py
    └── test_config.py
```

### 2.3 Module Responsibilities

| Module | Responsibility |
|---|---|
| `apps` | 三个 ASGI 应用装配，不包含业务逻辑 |
| `api` | 路由、请求校验、错误码映射 |
| `core` | 安全、命名/组合校验、错误、常量 |
| `schemas` | Pydantic 请求模型 |
| `services` | 业务编排（接入、拉取、探测、清理、备份、审计） |
| `engine.mapper` | JSONPath、变换、映射编译与执行 |
| `engine.metrics` | 自定义 Collector、窗口桶、文本渲染 |
| `engine.sources` | pull/probe 配置、出站安全、调度与自监控 |
| `engine.state` | 内存 Registry 与 AppState 装配 |
| `storage` | SQLite 持久化、模型与迁移 |
| `web` | 静态 UI 构建产物 |

### 2.4 Backend Design Notes

- API 层只做协议转换，业务逻辑放在 `services`。
- `engine` 不依赖 FastAPI、请求对象或 HTTP 上下文。
- `/metrics` 只读内存快照，不在抓取路径上执行 SQL。
- 写路径先提交事务，再更新内存；单把异步写锁避免并发覆盖。
- 启动时先跑 Alembic 迁移，再加载 Registry 并从 `metric_state`/`observation` 恢复。
- 指标类型、聚合、窗口创建后不可变；Mapping 或 histogram 桶变更会清空该指标的
  旧序列与观测记录，避免新旧结构混用。

---

## 3. Frontend

Next.js App Router，`output: 'export'` 静态导出，运行时无 Node。

```text
frontend/
├── src/
│   ├── app/
│   │   ├── layout.tsx          # AppShell + metadata
│   │   ├── page.tsx            # 重定向到 /dashboard
│   │   ├── globals.css
│   │   ├── dashboard/page.tsx
│   │   ├── receivers/page.tsx
│   │   ├── receivers/detail/page.tsx   # ?id=<uuid>
│   │   ├── metrics/page.tsx
│   │   ├── metrics/detail/page.tsx     # ?id=<uuid>
│   │   ├── series/page.tsx
│   │   ├── events/page.tsx
│   │   └── settings/page.tsx
│   ├── components/
│   │   ├── AppShell.tsx        # 侧边栏与移动端导航
│   │   └── ui.tsx              # Card/Stat/Badge/ErrorBox 等
│   └── lib/
│       ├── api.ts              # 同源 /api/v1 客户端与类型
│       └── format.ts
├── next.config.ts              # output: 'export'
├── package.json
├── package-lock.json
├── tsconfig.json
└── next-env.d.ts
```

### Frontend Notes

- 不使用服务端渲染、Server Actions、ISR、Route Handlers。
- 不使用动态路由段；详情页通过查询参数传递 id。
- 与 API 同源，不配置 CORS；不包含 Token 或服务端凭据。
- `next build` 产物 `out/` 在镜像构建阶段复制到 `backend/app/web/`。
- 样式为自定义 CSS，不依赖 Tailwind/shadcn。

---

## 4. Deployment

```text
deploy/
├── helm/metrics-hub/
│   ├── Chart.yaml
│   ├── values.yaml
│   ├── values.schema.json
│   ├── .helmignore
│   └── templates/
│       ├── deployment.yaml      # strategy: Recreate
│       ├── service.yaml         # 8080 + 8081
│       ├── service-exporter.yaml# 9090
│       ├── pvc.yaml
│       ├── configmap.yaml
│       ├── secret.yaml
│       ├── serviceaccount.yaml
│       ├── ingress.yaml
│       ├── networkpolicy.yaml
│       ├── servicemonitor.yaml
│       ├── _helpers.tpl
│       └── NOTES.txt
├── examples/
│   ├── README.md
│   ├── prometheus-scrape.md
│   └── grafana-dashboard.json
└── README.md
```

- **Hub Service**：8080（管理/UI）与 8081（数据接收）。
- **Exporter Service**：9090（Prometheus）。
- **PVC**：SQLite 与备份文件，RWO。
- **Deployment**：单副本、`Recreate`、非 root、只读根文件系统。
- **NetworkPolicy / ServiceMonitor / Ingress**：默认关闭，按需启用。

---

## 5. Documentation

```text
docs/
├── merlin-metrics-hub-CN.md    # 中文设计主文档
├── merlin-metrics-hub-EN.md    # English design
└── structure.md                # 本文件：实际仓库结构
```

根 `README.md` 是部署与接入入口；`deploy/README.md` 覆盖镜像、Helm、备份恢复与升级；
`deploy/examples/` 提供 Gitea、pull、probe、Prometheus 与 Grafana 示例。

---

## 6. Tests

测试位于 `backend/tests/`，使用临时 SQLite 文件与 `httpx.ASGITransport`，不绑定真实端口：

- `test_e2e.py`：推送、去重、冲突、乱序、counter/histogram、窗口重建、Token 轮换、序列失效。
- `test_engine.py`：JSONPath、映射、定义校验、collector 排序与窗口。
- `test_sources.py`：pull/probe、SSRF、`probe_*` 指标。
- `test_maintenance.py`：清理、备份、恢复备份的指标渲染。
- `test_audit.py`：审计中间件与敏感信息不落审计。
- `test_migrations.py`：新库迁移与旧库 stamp。
- `test_config.py`：ingest URL 配置。

---

## 7. Scripts

```text
scripts/
├── load_test.py                # 真实管理 API + ingest 压测
└── README.md
```

`load_test.py` 创建临时 Receiver/指标、推送事件并测量 ingest、query 与 `/metrics` 延迟；
默认清理自己创建的数据。

---

## 8. Development Order

| Phase | Main Directories | Deliverables |
|---|---|---|
| 1 | `backend/app/{main,apps,storage}` | 单进程三监听、SQLite、Receiver / Metric CRUD |
| 2 | `backend/app/engine/{mapper,metrics}` | 映射、Gauge / Counter、Collector、`/metrics` |
| 3 | `backend/app/services`, `storage/models.py` | 事件键、去重、journal、observations、恢复 |
| 4 | `engine/metrics`, `engine/state` | Histogram、1h / 24h / 7d 窗口与重建 |
| 5 | `engine/sources`, `services/pull*`, `probe*` | pull / probe、SSRF、自身指标 |
| 6 | `frontend/src` | 静态 UI、Metric Builder、Series/Event Viewer |
| 7 | `deploy/`, `docs/`, `scripts/` | Helm、NetworkPolicy、备份、示例与文档 |

每个阶段结束都应可运行，并有对应测试。

---

## 9. Architecture Principles

1. **Separation of Concerns** — API、业务编排、指标引擎、存储彼此独立。
2. **Single Process, Shared State** — 三个监听共享一个 AppState，`/metrics` 只读内存。
3. **The Hub Owns State** — 当前值、窗口、探测结果与事件历史都在平台内。
4. **Runtime First** — 抓取不触库，窗口预聚合成内存桶。
5. **Durable by Default** — 事务先于内存更新；重启后可恢复计数、分布与窗口。
6. **Configuration Driven** — 新增来源与指标不需要改代码，也不需要改 Prometheus 配置。
7. **Network-Isolated Management** — 管理面不做应用登录，边界是 RBAC + NetworkPolicy + 端口拆分。
8. **Lightweight** — SQLite、单进程、无外部中间件；规模增长时通过聚合层扩展。
9. **Composable Metrics Endpoint** — `/metrics` 只输出本实例负责的系列，为未来分片预留。
