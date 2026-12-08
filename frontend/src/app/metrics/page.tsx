"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, ApiError, type MetricDefinition, type Receiver } from "@/lib/api";
import { windowLabel } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from "@/components/ui";

export default function MetricsPage() {
  const [metrics, setMetrics] = useState<MetricDefinition[]>([]);
  const [receivers, setReceivers] = useState<Receiver[]>([]);
  const [receiverFilter, setReceiverFilter] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    (async () => {
      try {
        const [nextMetrics, nextReceivers] = await Promise.all([api.metrics.list(), api.receivers.list()]);
        setMetrics(nextMetrics.metrics);
        setReceivers(nextReceivers.receivers);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const receiverName = (id: string) => receivers.find((receiver) => receiver.id === id)?.name ?? id.slice(0, 8);
  const visible = receiverFilter ? metrics.filter((metric) => metric.receiver_id === receiverFilter) : metrics;

  return (
    <>
      <PageHeader
        eyebrow="Metric Definitions"
        title="指标"
        description="指标定义描述事件如何映射为序列、如何聚合、暴露为什么类型。每个定义只属于一个数据源。"
        actions={
          <Link className="btn btn-primary" href="/metrics/detail/">
            新建指标
          </Link>
        }
      />

      {error && <ErrorBox message={error} />}

      <Card
        title={`全部指标（${visible.length}）`}
        subtitle="按数据源筛选"
        actions={
          <select value={receiverFilter} onChange={(event) => setReceiverFilter(event.target.value)}>
            <option value="">全部数据源</option>
            {receivers.map((receiver) => (
              <option key={receiver.id} value={receiver.id}>
                {receiver.name}
              </option>
            ))}
          </select>
        }
      >
        {loading ? (
          <Loading />
        ) : visible.length === 0 ? (
          <Empty
            title="还没有指标"
            hint="先创建数据源，再为它添加一个指标定义。"
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>指标名</th>
                  <th>数据源</th>
                  <th>类型</th>
                  <th>聚合</th>
                  <th>窗口</th>
                  <th>状态</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {visible.map((metric) => (
                  <tr key={metric.id}>
                    <td>
                      <Link href={`/metrics/detail/?id=${metric.id}`}>
                        <strong>{metric.name}</strong>
                      </Link>
                      <div className="small muted">{metric.help || "无 Help"}</div>
                    </td>
                    <td className="small">{receiverName(metric.receiver_id)}</td>
                    <td>
                      <Badge tone="info">{metric.type}</Badge>
                    </td>
                    <td className="small">{metric.aggregation}</td>
                    <td className="small">{windowLabel(metric.window)}</td>
                    <td>
                      {metric.enabled ? <Badge tone="good">启用</Badge> : <Badge>停用</Badge>}
                    </td>
                    <td>
                      <Link className="btn btn-ghost btn-sm" href={`/metrics/detail/?id=${metric.id}`}>
                        编辑
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
