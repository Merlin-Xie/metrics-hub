"use client";

import { useEffect, useState } from "react";
import { api, ApiError, type AuditItem, type BackupInfo, type HubStatus } from "@/lib/api";
import { formatBytes, formatDuration, formatTime } from "@/lib/format";
import { Badge, Card, ErrorBox, Loading, PageHeader, Stat } from "@/components/ui";

export default function SettingsPage() {
  const [status, setStatus] = useState<HubStatus | null>(null);
  const [backup, setBackup] = useState<BackupInfo | null>(null);
  const [audit, setAudit] = useState<AuditItem[]>([]);
  const [error, setError] = useState("");
  const [backupError, setBackupError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    const [hub, backupInfo, auditInfo] = await Promise.all([
      api.status(),
      api.backupStatus(),
      api.audit(),
    ]);
    setStatus(hub);
    setBackup(backupInfo);
    setAudit(auditInfo.audit);
  };

  useEffect(() => {
    (async () => {
      try {
        await load();
      } catch (err) {
        setError(err instanceof ApiError ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const runBackup = async () => {
    setBusy(true);
    setBackupError("");
    try {
      await api.backupNow();
      await load();
    } catch (err) {
      setBackupError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const last = backup?.last;

  return (
    <>
      <PageHeader
        eyebrow="Settings"
        title="设置"
        description="部署参数以 values.yaml / 环境变量为准，这里只读展示运行状态。备份可以手动触发；修改保留期、限流或计划需要更新部署并重启。"
      />

      {error && <ErrorBox message={error} />}
      {loading ? (
        <Loading />
      ) : (
        <>
          <div className="stats">
            <Stat label="构建版本" value={status?.version ?? "—"} hint={status?.revision ?? ""} tone="good" />
            <Stat label="运行时长" value={status ? formatDuration(status.uptime_seconds) : "—"} />
            <Stat label="事件日志" value={status?.event_journal ?? 0} hint={`观测 ${status?.event_observations ?? 0}`} />
            <Stat label="最近事件" value={status?.last_event_at ? formatTime(status.last_event_at) : "—"} />
          </div>

          <div className="grid-2">
            <Card title="运行时" subtitle="只读诊断信息">
              <dl className="kv">
                <dt>监听端口</dt>
                <dd>
                  <code className="mono">8080 / 8081 / 9090</code>
                </dd>
                <dt>数据库文件</dt>
                <dd className="small muted">{status?.database ?? "—"}</dd>
                <dt>SQLite 模式</dt>
                <dd className="small">WAL · synchronous=NORMAL · foreign_keys=ON</dd>
                <dt>去重窗口</dt>
                <dd className="small">7 天（event_journal）</dd>
                <dt>管理鉴权</dt>
                <dd className="small">
                  默认无应用层登录，依赖 K8s RBAC + NetworkPolicy；设置 MH_ADMIN_TOKEN 后启用 Bearer
                </dd>
              </dl>
            </Card>

            <Card title="数据保留" subtitle="清理任务每 10 分钟分批执行">
              <dl className="kv">
                <dt>指标状态</dt>
                <dd>
                  <Badge tone="good">长期保留</Badge>
                </dd>
                <dt>事件日志</dt>
                <dd>7 天，按批清理</dd>
                <dt>原始 payload</dt>
                <dd>24 小时后置空</dd>
                <dt>观测记录</dt>
                <dd>7 天（窗口重建用）</dd>
                <dt>错误记录</dt>
                <dd>7 天</dd>
                <dt>审计日志</dt>
                <dd>180 天（仅元数据，不含请求体）</dd>
              </dl>
            </Card>
          </div>

          <div style={{ height: 16 }} />

          <Card
            title="数据库备份"
            subtitle="VACUUM INTO 在线备份，写入同一 PVC 的 backups/ 目录"
            actions={
              <button className="btn btn-primary btn-sm" onClick={runBackup} disabled={busy}>
                {busy ? "备份中…" : "立即备份"}
              </button>
            }
          >
            {backupError && <ErrorBox message={backupError} />}
            <dl className="kv">
              <dt>计划</dt>
              <dd>
                {backup?.enabled ? (
                  <>每日 {String(backup.hour).padStart(2, "0")}:00 · 保留 {backup.retention} 份</>
                ) : (
                  <Badge>未启用计划任务</Badge>
                )}
              </dd>
              <dt>最近成功</dt>
              <dd>
                {last?.finished_at_ms && !last.error ? formatTime(last.finished_at_ms) : "—"}
                {last?.size_bytes ? <span className="small muted"> · {formatBytes(last.size_bytes)}</span> : null}
              </dd>
              <dt>完整性</dt>
              <dd>{last?.integrity === "not checked" ? "未校验（重启后读取）" : (last?.integrity ?? "—")}</dd>
              <dt>文件</dt>
              <dd className="small muted mono">{last?.path ?? "—"}</dd>
            </dl>
            {last?.error && <ErrorBox message={`最近一次备份失败：${last.error}`} />}
            {backup?.enabled === false && (
              <p className="small muted" style={{ marginTop: 12 }}>
                设置 values.yaml 的 backup.enabled=true 并分配足够的卷空间后，进程会在每天指定时间自动执行。
              </p>
            )}
          </Card>

          <div style={{ height: 16 }} />

          <Card title="最近审计" subtitle="管理写操作，最近 50 条">
            {audit.length === 0 ? (
              <p className="small muted">还没有管理写操作。</p>
            ) : (
              <dl className="kv">
                {audit.slice(0, 10).map((row) => (
                  <div key={row.id} style={{ display: "contents" }}>
                    <dt>
                      {row.action} · {row.target_type}
                      {row.target_id ? ` ${row.target_id.slice(0, 8)}` : ""}
                    </dt>
                    <dd className="small muted">
                      {formatTime(row.created_at)} · {row.client_addr ?? "—"}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </Card>

          <div style={{ height: 16 }} />

          <Card title="安全边界" subtitle="为什么没有登录页">
            <ul className="small muted" style={{ paddingLeft: 18, margin: 0 }}>
              <li>管理面与 ingest 分端口：数据来源工作负载无法访问管理 API。</li>
              <li>NetworkPolicy 默认拒绝，仅按端口放行必要来源。</li>
              <li>管理写操作写入 admin_audit，仅记录路径、状态、来源地址与操作者头，不记录请求体。</li>
              <li>Receiver Token 只存 SHA-256 哈希，列表只展示前缀与最后使用时间。</li>
              <li>9090 只读，且不监听管理路由。</li>
            </ul>
          </Card>
        </>
      )}
    </>
  );
}
