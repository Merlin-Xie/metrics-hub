# 部署

v1 是单副本拓扑：一个 Pod、一个 SQLite 文件、一个 PVC。Deployment 使用
`Recreate`，升级/重启期间写入中断数秒，Prometheus 抓取会短暂失败，但数据不会分裂。

## 1. 构建镜像

在仓库根目录执行（不是 `backend/`）：

```bash
docker build -t registry.example.com/merlin/metrics-hub:0.1.0 .
docker push registry.example.com/merlin/metrics-hub:0.1.0
```

镜像在构建阶段执行 `npm run build`，把静态导出复制到 `app/web`；运行命令是
`python -m app.main`，监听 8080（管理 UI/API）、8081（接入）、9090（Prometheus）。

首次构建会下载 Node 与 Python 依赖；生产环境建议在 CI 中构建并固定不可变 tag。

如果构建在下载 `@next/swc-linux-x64-*` 时出现 `ECONNRESET`，先重试一次：该包约
47 MB，冷缓存时由 Verdaccio 回源 npmjs，首次失败较常见。持续失败再临时改用 host
网络，并检查 Verdaccio 的 uplink 日志：

```bash
docker build --network=host -t registry.example.com/merlin/metrics-hub:0.1.0 .
```

宿主网络只改变构建阶段的下载路径，不影响运行镜像。

## 2. 安装 Helm Chart

```bash
helm upgrade --install metrics-hub deploy/helm/metrics-hub \
  --namespace ci --create-namespace \
  --set image.repository=registry.example.com/merlin/metrics-hub \
  --set image.tag=0.1.0 \
  --set persistence.storageClass=longhorn
```

不设置 `hub.adminToken` 时管理 API 不做应用层认证（与设计文档一致），必须靠
Ingress / NetworkPolicy 限制管理端口的访问范围。接入端口只应由 Git 服务器访问，
Receiver Token 存在 SQLite 中，不放进 Helm values。

常用覆盖项：

| Value | 默认 | 说明 |
|---|---|---|
| `replicaCount` | `1` | 必须为 1；SQLite + RWO |
| `image.tag` | Chart appVersion | 生产使用不可变 tag |
| `service.hubPort` | `8080` | 管理 UI / API |
| `service.ingestPort` | `8081` | Gitea / 推送接入 |
| `service.metricsPort` | `9090` | Prometheus `/metrics` |
| `persistence.size` | `1Gi` | 数据盘 |
| `persistence.storageClass` | `""` | 使用集群默认 StorageClass |
| `hub.adminToken` | `""` | 可选管理 API Token |
| `hub.existingAdminSecret` | `""` | 已有 Secret，key 为 `admin-token` |
| `hub.ingestAdvertiseUrl` | `""` | UI 展示的 ingest 基地址；留空自动用 `<service>.<namespace>.svc.cluster.local:<ingestPort>` |
| `ingress.enabled` | `false` | 只建议暴露 hub 端口 |
| `serviceMonitor.enabled` | `false` | 需要 Prometheus Operator CRD |
| `networkPolicy.enabled` | `false` | 默认关闭，避免误阻断拉取/探测 |
| `retention.eventDays` | `7` | 事件日志保留天数 |
| `retention.payloadHours` | `24` | 原始 payload 置空时间 |
| `retention.observationDays` | `7` | 观测记录保留天数 |
| `retention.auditDays` | `180` | 审计记录保留天数 |
| `backup.enabled` | `false` | 进程内每日备份 |
| `backup.hour` | `3` | 备份小时（本地时间） |
| `backup.retention` | `7` | 备份保留份数 |

## 3. 接入 Gitea

1. 打开 `http://<hub>/receivers/`，点“新建 Receiver”，选择 Push。
2. 在详情页新建指标（例如 `build_duration_seconds`），在映射里把 value 指向
   `$.duration_seconds`；完整字段见文档 §6 与
   [`examples/README.md`](./examples/README.md)。
3. 创建时保存 `Authorization: Bearer mh_...`（只显示一次）；之后可在详情页轮换。
4. Gitea 仓库 Settings → Webhooks → Add webhook → Gitea：
   - Target URL：`http://<ingest-service>:8081/ingest/<receiver-slug>`
   - HTTP Method：POST
   - Authorization Header：粘贴上一步的 Header
   - Content Type：`application/json`
5. 在 Receiver 详情页点“发送测试事件”，或让 Gitea 发一次真实 push，确认
   Event Viewer 出现 `accepted`。

Receiver Token 长期有效，只在泄露/人员变动时轮换。轮换默认保留 24 小时宽限期：
先创建新 Token、改 Gitea，再让旧 Token 过期。

## 4. 备份与恢复

设置 `backup.enabled=true` 后，进程会在每天 `backup.hour`（默认 03:00）执行
`VACUUM INTO`，保留 `backup.retention` 份，并在 `/api/v1/backup` 与设置页展示
最近结果。也可以点“立即备份”或：

```bash
curl -fsS -X POST http://<hub>:8080/api/v1/backup
```

备份与主库同卷；如果数据库较大，给卷留出 `retention + 1` 倍空间，或改用独立的
备份 PVC/对象存储。不要用挂同一 RWO 卷的 CronJob，Longhorn 跨节点挂载会失败。

恢复：

1. `kubectl scale deploy/metrics-hub -n ci --replicas=0`。
2. 备份当前 `/data/metrics_hub.db`。
3. 用备份文件覆盖主库，删除 `metrics_hub.db-wal`、`metrics_hub.db-shm`。
4. 恢复副本数，等待 `/healthz` 通过。
5. 核对 `/metrics` 中的 `metrics_hub_up`、`metrics_hub_series`。

## 5. 升级与回滚

- 镜像 tag 使用 git sha 或版本号，不使用 `latest`。
- 启动时执行 Alembic `upgrade head` 自动迁移；由旧版本 `create_all` 建出的数据库没有
  `alembic_version` 时，会先核对表齐全再标记为当前 head，不丢数据。
- 升级前仍然先备份；跨 schema 变更要从新 head 回滚到旧镜像时，用升级前的备份恢复，
  不要直接把新库交给旧版本。
- 回滚：`helm rollback metrics-hub <revision>`，再用旧镜像 tag。

## 6. 验证

```bash
kubectl port-forward -n ci svc/metrics-hub 8080:8080
curl -fsS http://127.0.0.1:8080/healthz
curl -fsS http://127.0.0.1:8080/api/v1/status
kubectl port-forward -n ci svc/metrics-hub-metrics 9090:9090
curl -fsS http://127.0.0.1:9090/metrics | grep metrics_hub
```

让现有 Prometheus 抓取这个 Service 的完整步骤见
[`examples/prometheus-scrape.md`](examples/prometheus-scrape.md)。
