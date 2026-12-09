"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, ApiError, type HubStatus, type Receiver } from "@/lib/api";
import { formatDuration, formatRelative, formatTime, sourceTypeLabel } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader, Stat } from "@/components/ui";

export default function DashboardPage() {
  const [status, setStatus] = useState<HubStatus | null>(null);
  const [receivers, setReceivers] = useState<Receiver[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [nextStatus, nextReceivers] = await Promise.all([api.status(), api.receivers.list()]);
        if (cancelled) return;
        setStatus(nextStatus);
        setReceivers(nextReceivers.receivers);
      } catch (err) {
        if (!cancelled) setError(err instanceof ApiError ? err.message : String(err));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const byType = { push: 0, pull: 0, probe: 0 };
  for (const receiver of receivers) {
    byType[receiver.source_type] += 1;
  }

  return (
    <>
      <PageHeader
        eyebrow="Overview"
        title="运行总览"
        description="Merlin 运行指标的接入、聚合与出口状态。平台持有权威序列状态，Prometheus 只读抓取。"
        actions={
          <>
            <Link className="btn" href="/series/">
              查看序列
            </Link>
            <Link className="btn btn-primary" href="/receivers/">
              接入数据源
            </Link>
          </>
        }
      />

      {error && <ErrorBox message={`无法连接后端：${error}`} />}
      {loading ? (
        <Loading />
      ) : (
        <>
          <div className="stats">
            <Stat
              label="数据源"
              value={status?.receivers ?? 0}
              hint={`push ${byType.push} · pull ${byType.pull} · probe ${byType.probe}`}
              tone="good"
            />
            <Stat
              label="活跃指标"
              value={status?.active_metric_definitions ?? 0}
              hint={`共 ${status?.metric_definitions ?? 0} 个定义`}
              tone="info"
            />
            <Stat label="当前序列" value={status?.series ?? 0} hint="内存中的权威状态" />
            <Stat
              label="事件日志"
              value={status?.event_journal ?? 0}
              hint={`当前保留；观测 ${status?.event_observations ?? 0} 条`}
            />
          </div>

          <div className="grid-2">
            <Card title="Runtime" subtitle="构建版本与数据面状态">
              <dl className="kv">
                <dt>版本</dt>
                <dd>
                  <code className="mono">
                    {status?.version ?? "—"} / {status?.revision ?? "—"}
                  </code>
                </dd>
                <dt>运行时长</dt>
                <dd>{status ? formatDuration(status.uptime_seconds) : "—"}</dd>
                <dt>最近事件</dt>
                <dd>{status?.last_event_at ? formatTime(status.last_event_at) : "尚未接收事件"}</dd>
                <dt>数据库</dt>
                <dd className="small muted">{status?.database ?? "—"}</dd>
              </dl>
            </Card>

            <Card
              title="最近数据源"
              subtitle="按最后事件时间排序"
              actions={
                <Link className="btn btn-ghost btn-sm" href="/receivers/">
                  全部数据源
                </Link>
              }
            >
              {receivers.length === 0 ? (
                <Empty
                  title="还没有数据源"
                  hint={
                    <>
                      先创建第一个 Receiver，再把 <code className="mono">/ingest/&lt;slug&gt;</code> 配置到 CI 或 Gitea Webhook。
                    </>
                  }
                />
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>名称</th>
                        <th>类型</th>
                        <th>最近事件</th>
                        <th>状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[...receivers]
                        .sort((a, b) => (b.last_event_at ?? 0) - (a.last_event_at ?? 0))
                        .slice(0, 6)
                        .map((receiver) => (
                          <tr key={receiver.id}>
                            <td>
                              <Link href={`/receivers/detail/?id=${receiver.id}`}>{receiver.name}</Link>
                              <div className="small muted">
                                <code className="mono">{receiver.slug}</code>
                              </div>
                            </td>
                            <td>{sourceTypeLabel(receiver.source_type)}</td>
                            <td>{formatRelative(receiver.last_event_at)}</td>
                            <td>
                              {receiver.enabled ? (
                                <Badge tone="good">启用</Badge>
                              ) : (
                                <Badge>停用</Badge>
                              )}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          </div>

          <div style={{ height: 16 }} />

          <div className="grid-3">
            <Card title="接入约定" subtitle="Push 数据源">
              <p className="small muted" style={{ marginBottom: 10 }}>
                事件发送到 <code className="mono">/ingest/&lt;slug&gt;</code>，默认要求 Bearer Token；同一事件键 7 天内只接收一次。
              </p>
              <Link className="btn btn-sm" href="/receivers/">
                创建 Receiver
              </Link>
            </Card>
            <Card title="指标定义" subtitle="映射与聚合">
              <p className="small muted" style={{ marginBottom: 10 }}>
                每个 Receiver 可挂多个指标，支持 last / sum / count / avg / delta 与 1h / 24h / 7d 窗口。
              </p>
              <Link className="btn btn-sm" href="/metrics/">
                管理指标
              </Link>
            </Card>
            <Card title="Prometheus 出口" subtitle="只读聚合">
              <p className="small muted" style={{ marginBottom: 10 }}>
                <code className="mono">:9090/metrics</code> 只读，不挂管理路由；文本格式带 HELP、TYPE 与
                <code className="mono">_last_event_timestamp_seconds</code>。
              </p>
              <Link className="btn btn-sm" href="/settings/">
                查看设置
              </Link>
            </Card>
          </div>
        </>
      )}
    </>
  );
}
