"use client";

import { useEffect, useState } from "react";
import { api, ApiError, type HubStatus } from "@/lib/api";
import { formatDuration, formatTime } from "@/lib/format";
import { Badge, Card, ErrorBox, Loading, PageHeader, Stat } from "@/components/ui";

export default function SettingsPage() {
  const [status, setStatus] = useState<HubStatus | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    (async () => {
      try {
        setStatus(await api.status());
      } catch (err) {
        setError(err instanceof ApiError ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  return (
    <>
      <PageHeader
        eyebrow="Settings"
        title="设置"
        description="部署参数以 values.yaml / 环境变量为准，这里只读展示当前运行状态。修改保留期、限流或备份计划需要更新部署并重启。"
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
                <dd className="small">无应用层登录，依赖 K8s RBAC + NetworkPolicy</dd>
              </dl>
            </Card>

            <Card title="数据保留" subtitle="Phase 1 默认值">
              <dl className="kv">
                <dt>指标状态</dt>
                <dd>
                  <Badge tone="good">长期保留</Badge>
                </dd>
                <dt>事件日志</dt>
                <dd>7 天，按天清理</dd>
                <dt>原始 payload</dt>
                <dd>24 小时后置空</dd>
                <dt>审计日志</dt>
                <dd>180 天</dd>
                <dt>备份</dt>
                <dd className="small muted">每日 02:00 · 保留 7 份（未启用）</dd>
              </dl>
              <p className="small muted" style={{ marginTop: 12 }}>
                这些值来自部署配置，不从 UI 修改。保留策略在 Phase 3 与备份一起实现。
              </p>
            </Card>
          </div>

          <div style={{ height: 16 }} />

          <Card title="安全边界" subtitle="为什么没有登录页">
            <ul className="small muted" style={{ paddingLeft: 18, margin: 0 }}>
              <li>管理面与 ingest 分端口：数据来源工作负载无法访问管理 API。</li>
              <li>NetworkPolicy 默认拒绝，仅按端口放行必要来源。</li>
              <li>管理写操作全部写审计记录；不暴露 OpenAPI 文档。</li>
              <li>Receiver Token 只存 SHA-256 哈希，列表只展示前缀与最后使用时间。</li>
              <li>9090 只读，且不监听管理路由。</li>
            </ul>
          </Card>
        </>
      )}
    </>
  );
}
