# 部署

v1 是单副本拓扑：一个 Pod、一个 SQLite 文件、一个 PVC。Deployment 使用
`Recreate`，升级/重启期间写入中断数秒，Prometheus 抓取会短暂失败，但数据不会分裂。

## 1. 构建镜像

在仓库根目录执行（不是 `backend/`）：

```bash
docker build -t registry.example.com/merlin/metrics-hub:0.1.0 .
docker push registry.example.com/merlin/metrics-hub:0.1.0
```

镜像内已经包含 `frontend/out` 静态 UI，运行命令是 `python -m app.main`，监听
8080（管理 UI/API）、8081（接入）、9090（Prometheus）。

首次构建会下载 Node 与 Python 依赖；生产环境建议在 CI 中构建并固定不可变 tag。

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
| `ingress.enabled` | `false` | 只建议暴露 hub 端口 |
| `serviceMonitor.enabled` | `false` | 需要 Prometheus Operator CRD |
| `networkPolicy.enabled` | `false` | 默认关闭，避免误阻断拉取/探测 |

## 3. 接入 Gitea

1. 打开 `http://<hub>/receivers/new`，创建 receiver，选择 Push。
2. 给 receiver 建一个 metric definition（例如 `build_duration_seconds`，
   `value_path: $.duration_seconds`）。
3. 在 Receiver 详情页复制 `Authorization: Bearer mh_...`。
4. Gitea 仓库 Settings → Webhooks → Add webhook → Gitea：
   - Target URL：`http://<ingest-service>:8081/ingest/<receiver-slug>`
   - HTTP Method：POST
   - Authorization Header：粘贴上一步的 Header
   - Content Type：`application/json`
5. 在 Receiver 详情页点“测试事件”，或让 Gitea 发一次真实 push，确认
   `events_received` 增长。

Receiver Token 长期有效，只在泄露/人员变动时轮换。轮换默认保留 24 小时宽限期：
先创建新 Token、改 Gitea，再让旧 Token 过期。

## 4. 备份与恢复

当前版本没有内置备份任务（Phase 5 范围）。在 PVC 上做在线备份：

```bash
kubectl exec -n ci deploy/metrics-hub -- \
  python -c "import sqlite3, pathlib, datetime; p=pathlib.Path('/data/backups'); p.mkdir(exist_ok=True); dst=p/f'metrics-hub-{datetime.date.today()}-v3.sqlite'; c=sqlite3.connect('/data/metrics_hub.db'); c.execute('VACUUM INTO ?', (str(dst),)); c.close(); print(dst)"
```

然后把备份文件从 PVC 复制到对象存储/外部主机；不要用挂同一 RWO 卷的
CronJob，Longhorn 跨节点挂载会失败。

恢复：

1. `kubectl scale deploy/metrics-hub -n ci --replicas=0`。
2. 备份当前 `/data/metrics_hub.db`。
3. 用备份文件覆盖主库，删除 `metrics_hub.db-wal`、`metrics_hub.db-shm`。
4. 恢复副本数，等待 `/readyz` 通过。
5. 核对 `/metrics` 中的 `metrics_hub_up`、`metrics_hub_series`。

## 5. 升级与回滚

- 镜像 tag 使用 git sha 或版本号，不使用 `latest`。
- 启动时自动执行数据库迁移；迁移需向后兼容一个版本。
- 回滚：`helm rollback metrics-hub <revision>`，再用旧镜像 tag。
- 从新 schema 备份恢复到旧版本不受支持。

## 6. 验证

```bash
kubectl port-forward -n ci svc/metrics-hub 8080:8080
curl -fsS http://127.0.0.1:8080/healthz
curl -fsS http://127.0.0.1:8080/api/v1/status
kubectl port-forward -n ci svc/metrics-hub-metrics 9090:9090
curl -fsS http://127.0.0.1:9090/metrics | Select-String metrics_hub
```
