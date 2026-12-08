# Merlin Metrics Hub

Merlin Metrics Hub 是一个有状态、可配置的 Prometheus 指标接入层。它通过固定的 `/metrics` 出口，把 Webhook 推送、定时拉取和主动探测得到的 JSON 数据转换成 Prometheus 指标，并作为这些指标的权威状态持有者。

> 仓库目录名为 `metrics-open-platform`，项目名称为 `merlin-metrics-hub`。

## 当前状态

**设计阶段（v0.2.0）**：设计文档已定稿，`backend/`、`frontend/` 等目录尚未创建。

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

尚未实现。开发顺序见 [docs/structure.md](docs/structure.md) 第 9 节。

## 许可证

[Apache-2.0](LICENSE)
