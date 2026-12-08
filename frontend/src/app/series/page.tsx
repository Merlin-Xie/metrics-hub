"use client";

import { useEffect, useMemo, useState } from "react";
import { api, ApiError, type MetricDefinition, type QueryResult, type RebuildJob } from "@/lib/api";
import { formatNumber, formatRelative, formatTime } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from "@/components/ui";

export default function SeriesPage() {
  const [metrics, setMetrics] = useState<MetricDefinition[]>([]);
  const [metricName, setMetricName] = useState("");
  const [labelsText, setLabelsText] = useState("");
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [job, setJob] = useState<RebuildJob | null>(null);
  const [rebuilding, setRebuilding] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const response = await api.metrics.list();
        setMetrics(response.metrics);
        const first = response.metrics.find((metric) => metric.enabled);
        if (first) setMetricName(first.name);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  useEffect(() => {
    if (!metricName) return;
    let cancelled = false;
    setLoading(true);
    setError("");
    const timer = window.setTimeout(async () => {
      try {
        let labels: Record<string, string> | undefined;
        if (labelsText.trim()) {
          labels = JSON.parse(labelsText) as Record<string, string>;
        }
        const next = await api.query(metricName, labels);
        if (!cancelled) setResult(next);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }, 200);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [metricName, labelsText]);

  const selected = useMemo(() => metrics.find((metric) => metric.name === metricName), [metrics, metricName]);

  async function rebuild() {
    if (!metricName) return;
    setRebuilding(true);
    setError("");
    try {
      let next = await api.rebuild(metricName);
      setJob(next);
      for (let i = 0; i < 60 && next.status === "running"; i += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 300));
        next = await api.rebuildStatus(next.id);
        setJob(next);
      }
      const refreshed = await api.query(metricName);
      setResult(refreshed);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setRebuilding(false);
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="Series Explorer"
        title="序列"
        description="平台持有内存中的权威序列状态：当前值、标签、最后事件时间与窗口聚合结果。排障时优先看这里。"
        actions={
          <button className="btn" type="button" disabled={rebuilding || !metricName} onClick={() => void rebuild()}>
            {rebuilding ? "重建中…" : "从数据库重建"}
          </button>
        }
      />

      {error && <ErrorBox message={error} />}
      {job && (
        <div className={job.status === "completed" ? "success-box" : "error-box"}>
          重建任务 {job.id}: {job.status} · 处理 {job.processed} 条
          {job.error ? ` · ${job.error}` : ""}
        </div>
      )}

      <Card title="筛选" subtitle="按指标与标签查询当前序列">
        <div className="toolbar">
          <div className="field">
            <label htmlFor="metric">指标</label>
            <select id="metric" value={metricName} onChange={(event) => setMetricName(event.target.value)}>
              <option value="">选择指标…</option>
              {metrics.map((metric) => (
                <option key={metric.id} value={metric.name}>
                  {metric.name}（{metric.type}）
                </option>
              ))}
            </select>
          </div>
          <div className="field" style={{ flex: 1, minWidth: 260 }}>
            <label htmlFor="labels">标签过滤（JSON，可选）</label>
            <input
              id="labels"
              type="text"
              value={labelsText}
              placeholder='{"repository":"merlin/example"}'
              onChange={(event) => setLabelsText(event.target.value)}
            />
          </div>
        </div>
      </Card>

      <div style={{ height: 16 }} />

      <Card
        title={`当前序列${result ? `（${result.series.length}）` : ""}`}
        subtitle={
          selected
            ? `${selected.type} · ${selected.aggregation} · ${selected.window ?? "瞬时"} · ${selected.help || "无 Help"}`
            : "选择指标查看序列"
        }
        actions={result?.truncated ? <Badge tone="warn">已截断</Badge> : null}
      >
        {loading ? (
          <Loading />
        ) : !result || result.series.length === 0 ? (
          <Empty
            title="没有匹配的序列"
            hint={selected ? "发送一条事件，或检查 mapping 的标签与值路径是否命中。" : "先在上方选择一个指标。"}
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>标签</th>
                  <th>当前值</th>
                  {result.type === "histogram" && <th>count / sum</th>}
                  <th>最后事件</th>
                  <th>更新时间</th>
                </tr>
              </thead>
              <tbody>
                {result.series.map((series, index) => (
                  <tr key={index}>
                    <td>
                      {Object.entries(series.labels).length === 0 ? (
                        <span className="muted">（无标签）</span>
                      ) : (
                        <div className="pill-row">
                          {Object.entries(series.labels).map(([key, value]) => (
                            <span className="mono" key={key}>
                              {key}={value}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td>
                      <strong>{formatNumber(series.value)}</strong>
                    </td>
                    {result.type === "histogram" && (
                      <td className="small">
                        {formatNumber(series.count)} / {formatNumber(series.sum)}
                      </td>
                    )}
                    <td className="small">{formatTime(series.event_timestamp)}</td>
                    <td className="small">{formatRelative(series.updated_at)}</td>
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
