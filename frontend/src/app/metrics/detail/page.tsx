"use client";

import Link from "next/link";
import { Suspense, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  api,
  ApiError,
  type MetricDefinition,
  type PreviewResult,
  type Receiver,
} from "@/lib/api";
import { formatNumber } from "@/lib/format";
import { Badge, Card, ErrorBox, Loading, PageHeader } from "@/components/ui";

const DEFAULT_MAPPING = {
  event_id: { path: "$.run.id", prefix: "run:" },
  timestamp: { path: "$.run.started_at", format: "iso8601" },
  labels: [{ name: "repository", path: "$.repository.full_name" }],
  value: { path: "$.run.duration_ms", transform: { kind: "scale", factor: 0.001 } },
};

const DEFAULT_SAMPLE = {
  run: { id: 1001, started_at: new Date().toISOString(), duration_ms: 4200 },
  repository: { full_name: "merlin/example" },
};

type FormState = {
  name: string;
  help: string;
  type: "gauge" | "counter" | "histogram";
  aggregation: "instant" | "windowed" | "cumulative";
  window: "" | "1h" | "24h" | "7d";
  buckets: string;
  mappingText: string;
  sampleText: string;
  exposeLastEvent: boolean;
  enabled: boolean;
};

const EMPTY_FORM: FormState = {
  name: "",
  help: "",
  type: "gauge",
  aggregation: "instant",
  window: "",
  buckets: "",
  mappingText: JSON.stringify(DEFAULT_MAPPING, null, 2),
  sampleText: JSON.stringify(DEFAULT_SAMPLE, null, 2),
  exposeLastEvent: true,
  enabled: true,
};

function Builder() {
  const params = useSearchParams();
  const id = params.get("id");
  const initialReceiverId = params.get("receiver_id") ?? "";

  const [receivers, setReceivers] = useState<Receiver[]>([]);
  const [metric, setMetric] = useState<MetricDefinition | null>(null);
  const [receiverId, setReceiverId] = useState(initialReceiverId);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [saved, setSaved] = useState("");

  useEffect(() => {
    (async () => {
      try {
        const [receiverResult, metricResult] = await Promise.all([api.receivers.list(), api.metrics.list()]);
        setReceivers(receiverResult.receivers);
        if (id) {
          const found = metricResult.metrics.find((item) => item.id === id);
          if (!found) throw new Error("指标不存在或已被删除");
          setMetric(found);
          setReceiverId(found.receiver_id);
          setForm({
            name: found.name,
            help: found.help,
            type: found.type,
            aggregation: found.aggregation,
            window: (found.window ?? "") as FormState["window"],
            buckets: (found.buckets ?? []).join(", "),
            mappingText: JSON.stringify(found.mapping, null, 2),
            sampleText: JSON.stringify(DEFAULT_SAMPLE, null, 2),
            exposeLastEvent: found.expose_last_event,
            enabled: found.enabled,
          });
        } else if (!initialReceiverId && receiverResult.receivers.length > 0) {
          setReceiverId(receiverResult.receivers[0].id);
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const isEdit = Boolean(metric);
  const parsedMapping = useMemo(() => {
    try {
      return { value: JSON.parse(form.mappingText) as Record<string, unknown>, error: "" };
    } catch (err) {
      return { value: null, error: err instanceof Error ? err.message : "mapping 不是合法 JSON" };
    }
  }, [form.mappingText]);

  function update<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  function buckets(): number[] | null {
    if (form.type !== "histogram") return null;
    const values = form.buckets
      .split(",")
      .map((item) => item.trim())
      .filter((item) => item.length > 0)
      .map((item) => Number(item))
      .filter((value) => Number.isFinite(value));
    return values.length > 0 ? values : null;
  }

  function aggregationsFor(type: FormState["type"]): FormState["aggregation"][] {
    return type === "gauge" ? ["instant", "windowed"] : ["cumulative"];
  }

  function changeType(type: FormState["type"]) {
    update("type", type);
    update("aggregation", type === "gauge" ? "instant" : "cumulative");
    update("window", "");
  }

  function saveWindow(): FormState["window"] | null {
    return form.aggregation === "windowed" ? form.window : null;
  }

  async function runPreview() {
    if (!parsedMapping.value) {
      setError(`mapping JSON 非法：${parsedMapping.error}`);
      return;
    }
    setPreviewing(true);
    setError("");
    setPreview(null);
    try {
      let sample: unknown;
      try {
        sample = JSON.parse(form.sampleText);
      } catch {
        throw new Error("示例 payload 不是合法 JSON");
      }
      const result = await api.metrics.preview({
        mapping: parsedMapping.value,
        sample_payload: sample,
        name: form.name || "preview_metric",
        type: form.type,
        buckets: buckets(),
      });
      setPreview(result);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setPreviewing(false);
    }
  }

  async function save() {
    if (!parsedMapping.value) {
      setError(`mapping JSON 非法：${parsedMapping.error}`);
      return;
    }
    if (!receiverId) {
      setError("请选择数据源");
      return;
    }
    if (form.aggregation === "windowed" && !form.window) {
      setError("windowed 聚合必须选择窗口");
      return;
    }
    setSaving(true);
    setError("");
    setSaved("");
    try {
      if (metric) {
        const updated = await api.metrics.update(metric.id, {
          help: form.help,
          buckets: buckets(),
          mapping: parsedMapping.value,
          expose_last_event: form.exposeLastEvent,
          enabled: form.enabled,
        });
        setMetric(updated);
        setSaved("指标已保存。");
      } else {
        const created = await api.metrics.create(receiverId, {
          name: form.name,
          help: form.help,
          type: form.type,
          aggregation: form.aggregation,
          window: saveWindow(),
          buckets: buckets(),
          mapping: parsedMapping.value,
          expose_last_event: form.exposeLastEvent,
          enabled: form.enabled,
        });
        window.location.href = `/metrics/detail/?id=${created.id}`;
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!metric) return;
    if (!window.confirm(`删除指标“${metric.name}”及其序列？`)) return;
    try {
      await api.metrics.remove(metric.id);
      window.location.href = "/metrics/";
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    }
  }

  if (loading) return <Loading />;

  return (
    <>
      <PageHeader
        eyebrow="Metric Builder"
        title={isEdit ? metric!.name : "新建指标"}
        description={
          isEdit ? (
            <span className="row">
              <Badge tone="info">{metric!.type}</Badge>
              <span>
                {metric!.aggregation} · {metric!.window ?? "瞬时"}
              </span>
              <span className="muted">类型、聚合与窗口创建后不可修改</span>
            </span>
          ) : (
            "定义事件到序列的映射：标签、值、时间戳、聚合方式与窗口。保存后可随时用示例 payload 预览。"
          )
        }
        actions={
          <>
            <Link className="btn" href="/metrics/">
              返回列表
            </Link>
            <button className="btn btn-primary" type="button" disabled={saving} onClick={() => void save()}>
              {saving ? "保存中…" : isEdit ? "保存修改" : "创建指标"}
            </button>
            {isEdit && (
              <button className="btn btn-danger" type="button" onClick={() => void remove()}>
                删除
              </button>
            )}
          </>
        }
      />

      {error && <ErrorBox message={error} />}
      {saved && <div className="success-box">{saved}</div>}

      <div className="grid-2">
        <div className="stack">
          <Card title="基础配置" subtitle="指标名遵循 Prometheus 命名规范">
            <div className="form-grid">
              <div className="field span-2">
                <label htmlFor="metric-name">指标名</label>
                <input
                  id="metric-name"
                  type="text"
                  value={form.name}
                  disabled={isEdit}
                  placeholder="build_duration_seconds"
                  onChange={(event) => update("name", event.target.value)}
                />
                <span className="hint">小写字母、数字、下划线；counter 建议以 _total 结尾</span>
              </div>
              <div className="field span-2">
                <label htmlFor="help">Help</label>
                <input
                  id="help"
                  type="text"
                  value={form.help}
                  placeholder="CI 构建耗时"
                  onChange={(event) => update("help", event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="type">类型</label>
                <select
                  id="type"
                  value={form.type}
                  disabled={isEdit}
                  onChange={(event) => changeType(event.target.value as FormState["type"])}
                >
                  <option value="gauge">gauge</option>
                  <option value="counter">counter</option>
                  <option value="histogram">histogram</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="aggregation">聚合</label>
                <select
                  id="aggregation"
                  value={form.aggregation}
                  disabled={isEdit}
                  onChange={(event) => update("aggregation", event.target.value as FormState["aggregation"])}
                >
                  {aggregationsFor(form.type).map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="window">窗口</label>
                <select
                  id="window"
                  value={form.window}
                  disabled={isEdit || form.aggregation !== "windowed"}
                  onChange={(event) => update("window", event.target.value as FormState["window"])}
                >
                  <option value="">瞬时</option>
                  <option value="1h">1 小时</option>
                  <option value="24h">24 小时</option>
                  <option value="7d">7 天</option>
                </select>
              </div>
              {form.type === "histogram" && (
                <div className="field">
                  <label htmlFor="buckets">桶边界</label>
                  <input
                    id="buckets"
                    type="text"
                    value={form.buckets}
                    placeholder="0.1, 0.5, 1, 2.5, 5, 10"
                    onChange={(event) => update("buckets", event.target.value)}
                  />
                  <span className="hint">逗号分隔；留空使用默认桶</span>
                </div>
              )}
              {!isEdit && (
                <div className="field span-2">
                  <label htmlFor="receiver">数据源</label>
                  <select
                    id="receiver"
                    value={receiverId}
                    onChange={(event) => setReceiverId(event.target.value)}
                  >
                    <option value="">选择数据源…</option>
                    {receivers.map((receiver) => (
                      <option key={receiver.id} value={receiver.id}>
                        {receiver.name}（{receiver.slug}）
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <div className="field">
                <label>
                  <input
                    type="checkbox"
                    checked={form.enabled}
                    onChange={(event) => update("enabled", event.target.checked)}
                  />{" "}
                  启用指标
                </label>
              </div>
              <div className="field">
                <label>
                  <input
                    type="checkbox"
                    checked={form.exposeLastEvent}
                    onChange={(event) => update("exposeLastEvent", event.target.checked)}
                  />{" "}
                  暴露最后事件时间
                </label>
              </div>
            </div>
          </Card>

          <Card title="Mapping" subtitle="JSONPath 子集：$.field、数组下标 [0]、通配 [*]">
            <div className="field">
              <textarea
                className="code"
                rows={18}
                spellCheck={false}
                value={form.mappingText}
                onChange={(event) => update("mappingText", event.target.value)}
              />
            </div>
            <div className="small muted" style={{ marginTop: 8 }}>
              支持 event_id、timestamp、each（数组扇出）、labels[]、value（path 或 constant、transform、value_map）。
            </div>
          </Card>
        </div>

        <div className="stack">
          <Card
            title="数据预览"
            subtitle="使用示例 payload 执行映射，不写入数据库"
            actions={
              <button className="btn btn-sm" type="button" disabled={previewing} onClick={() => void runPreview()}>
                {previewing ? "执行中…" : "预览"}
              </button>
            }
          >
            <div className="field">
              <label htmlFor="sample">示例 payload</label>
              <textarea
                id="sample"
                className="code"
                rows={11}
                spellCheck={false}
                value={form.sampleText}
                onChange={(event) => update("sampleText", event.target.value)}
              />
            </div>
            {parsedMapping.error && (
              <div className="small" style={{ color: "var(--bad)", marginTop: 8 }}>
                mapping JSON：{parsedMapping.error}
              </div>
            )}
            {preview && (
              <div style={{ marginTop: 14 }}>
                <div className="row" style={{ marginBottom: 8 }}>
                  <Badge tone="good">{preview.observations.length} 条观测</Badge>
                  <code className="mono">event_id: {preview.event_id}</code>
                </div>
                {preview.observations.length > 0 && (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>标签</th>
                          <th>值</th>
                        </tr>
                      </thead>
                      <tbody>
                        {preview.observations.map((observation, index) => (
                          <tr key={`${observation.name}-${index}`}>
                            <td className="small">
                              {Object.entries(observation.labels).map(([key, value]) => (
                                <span key={key} className="mono" style={{ marginRight: 4 }}>
                                  {key}={value}
                                </span>
                              ))}
                              {Object.keys(observation.labels).length === 0 && "—"}
                            </td>
                            <td>
                              {observation.type === "histogram"
                                ? `count=${formatNumber(observation.count)} sum=${formatNumber(observation.sum)}`
                                : formatNumber(observation.value)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <pre className="code-block" style={{ marginTop: 10 }}>
                  {preview.prometheus || "（无输出）"}
                </pre>
              </div>
            )}
          </Card>

          <Card title="保存行为" subtitle="指标定义的不可变边界">
            <ul className="small muted" style={{ paddingLeft: 18, margin: 0 }}>
              <li>类型、聚合、窗口创建后不可修改；需要变更时新建指标并迁移序列。</li>
              <li>Mapping 或桶变更会清空该指标的旧序列与观测记录，从新结构重新开始。</li>
              <li>counter 的事件值按非负增量累加，重置按新基线处理。</li>
              <li>同一事件键 7 天内只接收一次，去重发生在映射之前。</li>
            </ul>
          </Card>
        </div>
      </div>
    </>
  );
}

export default function MetricDetailPage() {
  return (
    <Suspense fallback={<Loading />}>
      <Builder />
    </Suspense>
  );
}
