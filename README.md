# Merlin Metrics Hub

Merlin Metrics Hub 是一个有状态、可配置的 Prometheus 指标接入层。它通过固定的 `/metrics` 出口，把 Webhook 推送、定时拉取和主动探测得到的 JSON 数据转换成 Prometheus 指标，并作为这些指标的权威状态持有者。

> 仓库目录名为 `metrics-open-platform`，项目名称为 `merlin-metrics-hub`。

## 当前状态

**v0.1.0（Phase 1–6 已实现）**：FastAPI 后端、Next.js 静态 UI、SQLite 持久化、
pull/probe、保留期清理、进程内备份、审计日志、历史事件重放与 Helm Chart 均可运行；
后端 25 个测试通过，启动时由 Alembic 自动迁移。RKE2 实机验收与 Docker 镜像构建
仍需在具备 docker daemon / 集群的环境中完成。

已知边界：

- 管理面默认无应用层登录，依赖 K8s RBAC + NetworkPolicy + 端口拆分。
- 单副本、`Recreate` + RWO 卷；不支持多副本热切换。
- pull/probe 只访问集群内免鉴权 HTTP 端点。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/merlin-metrics-hub-CN.md](docs/merlin-metrics-hub-CN.md) | 中文技术架构与系统设计 |
| [docs/merlin-metrics-hub-EN.md](docs/merlin-metrics-hub-EN.md) | English architecture and design |
| [docs/structure.md](docs/structure.md) | 目标仓库结构与开发顺序 |

## v1 核心特性

- **三种数据源**：`push`（Webhook + Bearer Token）、`pull`（定时拉取 JSON）、`probe`（主动探测）。
- **三种指标类型**：Gauge、Counter、Histogram。
- **三种聚合模式**：Instant、Cumulative、Windowed（1h / 24h / 7d）。
- **单进程三监听**：8080（UI + 管理 API）、8081（数据接收）、9090（指标出口）。
- **前端静态导出**：Next.js `output: 'export'`，由 FastAPI 托管，运行期无 Node。
- **SQLite（WAL）**：配置、事件、观测与指标状态持久化，重启后可恢复。
- **幂等与乱序**：`(receiver_id, event_key)` 唯一约束，事件时间语义。
- **Helm 部署**：单副本、`Recreate`、PVC、NetworkPolicy、进程内备份。

## 设计要点

1. 平台持有权威状态，`/metrics` 只读内存，不查询数据库。
2. 时间窗口由内存桶维护，启动时从 `event_observations` 重建。
3. 管理面不做应用层登录，安全边界是 Kubernetes RBAC + NetworkPolicy + 端口拆分。
4. `pull` / `probe` 仅支持集群内免鉴权端点，并受 SSRF 策略约束。
5. 不引入 PostgreSQL、Redis 或消息队列；规模增长时通过独立聚合层扩展。

## 快速开始

本地运行（Windows / Linux / macOS 通用）：

```bash
cd backend
python -m venv .venv
.venv/bin/pip install -e ".[dev]"     # Windows: .venv\Scripts\pip install -e ".[dev]"
.venv/bin/python -m app.main           # Windows: .venv\Scripts\python -m app.main
```

默认监听：

- `http://127.0.0.1:8080/`：管理 UI 与 `/api/v1/*`
- `http://127.0.0.1:8081/ingest/{slug}`：Gitea / Runner 推送
- `http://127.0.0.1:9090/metrics`：Prometheus 抓取

数据默认写入 `backend/.data/metrics_hub.db`，可用 `MH_DATA_DIR` 修改；端口用
`MH_HUB_PORT`、`MH_INGEST_PORT`、`MH_METRICS_PORT` 覆盖。

测试与前端构建：

```bash
cd backend && .venv/bin/python -m pytest -q
cd frontend && npm install && npm run build   # 产物在 frontend/out
```

Docker 与 Helm 部署、Gitea/pull/probe 示例见
[deploy/README.md](deploy/README.md) 和
[deploy/examples/README.md](deploy/examples/README.md)。

## 许可证

[Apache-2.0](LICENSE)
