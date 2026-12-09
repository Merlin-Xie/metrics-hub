"use client";

import Link from "next/link";
import { Suspense, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { api, ApiError, type MetricDefinition, type PreviewResult, type Receiver } from "@/lib/api";
import { formatRelative, formatTime, sourceTypeLabel, windowLabel } from "@/lib/format";
import { Badge, Card, CopyButton, Empty, ErrorBox, Loading, PageHeader } from "@/components/ui";

function Detail() {
  const params = useSearchParams();
  const id = params.get("id") ?? "";
  const [receiver, setReceiver] = useState<Receiver | null>(null);
  const [metrics, setMetrics] = useState<MetricDefinition[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [rotated, setRotated] = useState<Receiver | null>(null);
  const [testing, setTesting] = useState(false);
  const [testMetric, setTestMetric] = useState("");
  const [sample, setSample] = useState(
    JSON.stringify({ event: "workflow_run", action: "completed", repository: { full_name: "merlin/example" }, workflow_run: { id: 1, name: "build", conclusion: "success", run_started_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:01:00Z" } }, null, 2),
  );
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionMessage, setActionMessage] = useState("");

  async function load() {
    if (!id) {
      setError("缺少数据源 id");
      setLoading(false);
      return;
    }
    try {
      const [nextReceiver, nextMetrics] = await Promise.all([
        api.receivers.get(id),
        api.metrics.list(id),
      ]);
      setReceiver(nextReceiver);
      setMetrics(nextMetrics.metrics);
      setName(nextReceiver.name);
      setDescription(nextReceiver.description ?? "");
      setTestMetric((current) => current || nextMetrics.metrics[0]?.id || "");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const ingestUrl = useMemo(() => {
    if (!receiver) return "";
    return receiver.ingest_absolute_url ?? `${window.location.origin}${receiver.ingest_url}`;
  }, [receiver]);

  async function save() {
    if (!receiver) return;
    setSaving(true);
    setError("");
    try {
      const updated = await api.receivers.update(receiver.id, { name, description: description || null });
      setReceiver(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  async function toggle() {
    if (!receiver) return;
    try {
      const updated = await api.receivers.update(receiver.id, { enabled: !receiver.enabled });
      setReceiver(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    }
  }

  async function rotate() {
    if (!receiver) return;
    if (!window.confirm("轮换会生成新 Token，旧 Token 默认保留 24 小时宽限期。继续？")) return;
    try {
      const updated = await api.receivers.rotate(receiver.id, 86400);
      setReceiver(updated);
      setRotated(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    }
  }

  async function remove() {
    if (!receiver) return;
    if (!window.confirm(`删除数据源“${receiver.name}”及其全部指标与序列？此操作不可恢复。`)) return;
    try {
      await api.receivers.remove(receiver.id);
      window.location.href = "/receivers/";
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    }
  }

  async function runTest() {
    if (!receiver) return;
    setTesting(true);
    setError("");
    setPreview(null);
    try {
      let payload: unknown;
      try {
        payload = JSON.parse(sample);
      } catch {
        throw new Error("示例 payload 不是合法 JSON");
      }
      const result = await api.receivers.test(receiver.id, {
        ...(testMetric ? { metric_id: testMetric } : {}),
        sample_payload: payload,
      });
      setPreview(result);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setTesting(false);
    }
  }

  async function runSourceAction(kind: "pull" | "probe") {
    if (!receiver) return;
    setActionBusy(true);
    setError("");
    setActionMessage("");
    try {
      if (kind === "pull") {
        const result = await api.receivers.pull(receiver.id);
        setActionMessage(`拉取成功，写入 ${result.observations} 条观测。`);
      } else {
        const result = await api.receivers.probe(receiver.id);
        setActionMessage(
          result.success
            ? `探测成功，HTTP ${result.status_code}，耗时 ${result.duration_seconds.toFixed(3)}s。`
            : `探测失败：${result.last_error ?? "目标不可达"}`,
        );
      }
      const refreshed = await api.receivers.get(receiver.id);
      setReceiver(refreshed);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setActionBusy(false);
    }
  }

  if (loading) return <Loading />;
  if (!receiver) return <ErrorBox message={error || "数据源不存在"} />;

  const curl = `curl -X POST '${ingestUrl}' \\
  -H 'Content-Type: application/json' \\
  ${receiver.auth_type === "bearer" ? `-H 'Authorization: Bearer <token>' \\` : "\\"}
  -d '${JSON.stringify({ event: "workflow_run", action: "completed" })}'`;

  return (
    <>
      <PageHeader
        eyebrow="Receiver"
        title={receiver.name}
        description={
          <span className="row">
            <code className="mono">{receiver.slug}</code>
            <Badge tone="info">{sourceTypeLabel(receiver.source_type)}</Badge>
            {receiver.enabled ? <Badge tone="good">启用</Badge> : <Badge>停用</Badge>}
            {receiver.description && <span>{receiver.description}</span>}
          </span>
        }
        actions={
          <>
            {receiver.source_type === "pull" && (
              <button className="btn" type="button" disabled={actionBusy} onClick={() => void runSourceAction("pull")}>
                {actionBusy ? "执行中…" : "立即拉取"}
              </button>
            )}
            {receiver.source_type === "probe" && (
              <button className="btn" type="button" disabled={actionBusy} onClick={() => void runSourceAction("probe")}>
                {actionBusy ? "执行中…" : "立即探测"}
              </button>
            )}
            <button className="btn" type="button" onClick={() => void toggle()}>
              {receiver.enabled ? "停用" : "启用"}
            </button>
            <Link className="btn btn-primary" href={`/metrics/detail/?receiver_id=${receiver.id}`}>
              新建指标
            </Link>
          </>
        }
      />

      {error && <ErrorBox message={error} />}

      {rotated?.token && (
        <div className="token-banner">
          <strong>轮换后的新 Token，仅显示一次</strong>
          <div className="token-value">
            <span>{rotated.token}</span>
            <CopyButton value={`Authorization: Bearer ${rotated.token}`} label="复制 Header" />
          </div>
          <p>旧 Token 将在 {formatTime(rotated.previous_token_expires_at)} 前继续有效，请尽量在宽限期内完成 Webhook 更新。</p>
        </div>
      )}

      <div className="grid-2">
        <Card
          title={receiver.source_type === "push" ? "连接信息" : "采集配置"}
          subtitle={
            receiver.source_type === "push"
              ? "把该地址配置到 CI 或 Webhook"
              : "Metrics Hub 主动访问该地址，不需要入站 Token"
          }
        >
          {receiver.source_type === "push" ? (
            <>
              <dl className="kv">
                <dt>Ingest URL</dt>
                <dd>
                  <code className="mono">{ingestUrl}</code>
                </dd>
                <dt>认证</dt>
                <dd>{receiver.auth_type === "bearer" ? "Authorization: Bearer <token>" : "无（仅限受控网络）"}</dd>
                <dt>Token 前缀</dt>
                <dd>
                  <code className="mono">{receiver.token_prefix ?? "—"}</code>
                </dd>
                <dt>Token 创建</dt>
                <dd>{formatTime(receiver.token_created_at)}</dd>
                <dt>最后使用</dt>
                <dd>{formatRelative(receiver.token_last_used_at)}</dd>
                <dt>宽限截止</dt>
                <dd>{receiver.previous_token_expires_at ? formatTime(receiver.previous_token_expires_at) : "—"}</dd>
              </dl>
              <div className="row" style={{ marginTop: 14 }}>
                <button className="btn btn-sm" type="button" onClick={() => void rotate()}>
                  轮换 Token
                </button>
                <CopyButton value={ingestUrl} label="复制 URL" />
              </div>
              <pre className="code-block" style={{ marginTop: 14 }}>
                {curl}
              </pre>
            </>
          ) : (
            <>
              <dl className="kv">
                <dt>目标 URL</dt>
                <dd>
                  <code className="mono">{String(receiver.source_config?.url ?? "—")}</code>
                </dd>
                <dt>采集间隔</dt>
                <dd>{String(receiver.source_config?.interval_seconds ?? "—")} 秒</dd>
                <dt>请求超时</dt>
                <dd>{String(receiver.source_config?.timeout_seconds ?? "—")} 秒</dd>
                {receiver.source_type === "pull" ? (
                  <>
                    <dt>响应上限</dt>
                    <dd>{String(receiver.source_config?.max_response_bytes ?? "—")} 字节</dd>
                  </>
                ) : (
                  <>
                    <dt>期望状态码</dt>
                    <dd>
                      {Array.isArray(receiver.source_config?.expected_status)
                        ? (receiver.source_config.expected_status as number[]).join(", ")
                        : String(receiver.source_config?.expected_status ?? 200)}
                    </dd>
                  </>
                )}
                {receiver.probe && (
                  <>
                    <dt>最近探测</dt>
                    <dd>
                      {receiver.probe.success ? <Badge tone="good">成功</Badge> : <Badge tone="bad">失败</Badge>}{" "}
                      HTTP {receiver.probe.status_code || "—"} · {receiver.probe.duration_seconds.toFixed(3)}s ·{" "}
                      {formatRelative(receiver.probe.last_check_at)}
                    </dd>
                    {receiver.probe.last_error && (
                      <>
                        <dt>错误</dt>
                        <dd className="small mono">{receiver.probe.last_error}</dd>
                      </>
                    )}
                  </>
                )}
              </dl>
              {actionMessage && <p className="small">{actionMessage}</p>}
              <div className="row" style={{ marginTop: 14 }}>
                {receiver.source_type === "pull" ? (
                  <button className="btn btn-primary btn-sm" type="button" disabled={actionBusy} onClick={() => void runSourceAction("pull")}>
                    立即拉取
                  </button>
                ) : (
                  <button className="btn btn-primary btn-sm" type="button" disabled={actionBusy} onClick={() => void runSourceAction("probe")}>
                    立即探测
                  </button>
                )}
                <CopyButton value={String(receiver.source_config?.url ?? "")} label="复制 URL" />
              </div>
            </>
          )}
        </Card>

        <Card title="基本信息" subtitle="名称与描述可随时修改">
          <div className="stack">
            <div className="field">
              <label htmlFor="name">名称</label>
              <input id="name" type="text" value={name} onChange={(event) => setName(event.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="description">描述</label>
              <textarea
                id="description"
                value={description}
                rows={3}
                onChange={(event) => setDescription(event.target.value)}
              />
            </div>
            <div className="field">
              <label>创建 / 更新</label>
              <span className="small muted">
                {formatTime(receiver.created_at)} · {formatTime(receiver.updated_at)}
              </span>
            </div>
            <div className="row">
              <button className="btn btn-primary" type="button" disabled={saving} onClick={() => void save()}>
                {saving ? "保存中…" : "保存"}
              </button>
              <button className="btn btn-danger" type="button" onClick={() => void remove()}>
                删除数据源
              </button>
            </div>
          </div>
        </Card>
      </div>

      <div style={{ height: 16 }} />

      <div className="grid-2">
        <Card
          title={`指标定义（${metrics.length}）`}
          subtitle="该数据源下的映射规则"
          actions={
            <Link className="btn btn-ghost btn-sm" href={`/metrics/detail/?receiver_id=${receiver.id}`}>
              添加
            </Link>
          }
        >
          {metrics.length === 0 ? (
            <Empty title="还没有指标" hint="添加第一个映射，把事件转换成 Prometheus 序列。" />
          ) : (
            <div>
              {metrics.map((metric) => (
                <div className="metric-row" key={metric.id}>
                  <div>
                    <strong>{metric.name}</strong>
                    <small>
                      {metric.type} · {metric.aggregation} · {windowLabel(metric.window)} · {metric.enabled ? "启用" : "停用"}
                    </small>
                  </div>
                  <Link className="btn btn-ghost btn-sm" href={`/metrics/detail/?id=${metric.id}`}>
                    编辑
                  </Link>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card title="测试发送" subtitle="用示例 payload 走完整映射与聚合，不落库">
          <div className="field" style={{ marginBottom: 10 }}>
            <label htmlFor="metric">使用指标</label>
            <select id="metric" value={testMetric} onChange={(event) => setTestMetric(event.target.value)}>
              <option value="">不指定（需要填写 mapping）</option>
              {metrics.map((metric) => (
                <option key={metric.id} value={metric.id}>
                  {metric.name}
                </option>
              ))}
            </select>
          </div>
          {!testMetric && (
            <div className="small muted" style={{ marginBottom: 8 }}>
              选择指标后使用其已保存的 mapping；否则后端要求 body 中带 mapping。
            </div>
          )}
          <div className="field">
            <label htmlFor="sample">示例 payload</label>
            <textarea
              id="sample"
              className="code"
              rows={10}
              value={sample}
              onChange={(event) => setSample(event.target.value)}
            />
          </div>
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn" type="button" disabled={testing} onClick={() => void runTest()}>
              {testing ? "执行中…" : "运行测试"}
            </button>
          </div>
          {preview && (
            <div style={{ marginTop: 12 }}>
              <div className="small muted" style={{ marginBottom: 6 }}>
                event_id <code className="mono">{preview.event_id}</code> · {preview.observations.length} 条观测
              </div>
              <pre className="code-block">{preview.prometheus || "（无输出）"}</pre>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}

export default function ReceiverDetailPage() {
  return (
    <Suspense fallback={<Loading />}>
      <Detail />
    </Suspense>
  );
}
