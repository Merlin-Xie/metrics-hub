"use client";

import { useEffect, useState } from "react";
import { api, ApiError, type EventItem, type EventReplay, type Receiver } from "@/lib/api";
import { formatTime } from "@/lib/format";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader } from "@/components/ui";

function statusTone(status: string): "good" | "warn" | "bad" | "neutral" {
  if (status === "accepted") return "good";
  if (status === "duplicate") return "warn";
  if (status === "rejected") return "bad";
  return "neutral";
}

export default function EventsPage() {
  const [events, setEvents] = useState<EventItem[]>([]);
  const [receivers, setReceivers] = useState<Receiver[]>([]);
  const [receiverFilter, setReceiverFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [selected, setSelected] = useState<EventItem | null>(null);
  const [replay, setReplay] = useState<EventReplay | null>(null);
  const [replayError, setReplayError] = useState("");
  const [replayBusy, setReplayBusy] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    (async () => {
      try {
        const receiverResult = await api.receivers.list();
        setReceivers(receiverResult.receivers);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : String(err));
      }
    })();
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    (async () => {
      try {
        const result = await api.events.list(receiverFilter || undefined, statusFilter || undefined);
        if (!cancelled) {
          setEvents(result.events);
          setSelected((current) => current ?? result.events[0] ?? null);
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof ApiError ? err.message : String(err));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [receiverFilter, statusFilter]);

  const receiverName = (id: string) => receivers.find((receiver) => receiver.id === id)?.name ?? id.slice(0, 8);

  const runReplay = async () => {
    if (!selected) return;
    setReplayBusy(true);
    setReplayError("");
    try {
      setReplay(await api.events.preview(selected.id));
    } catch (err) {
      setReplayError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setReplayBusy(false);
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Event Journal"
        title="事件"
        description="最近接收的原始事件、去重判定与映射结果。payload 仅用于排障，保留策略由部署配置控制。"
      />

      {error && <ErrorBox message={error} />}

      <Card title="筛选" subtitle="按数据源与状态查看最近事件">
        <div className="toolbar">
          <div className="field">
            <label htmlFor="receiver">数据源</label>
            <select id="receiver" value={receiverFilter} onChange={(event) => setReceiverFilter(event.target.value)}>
              <option value="">全部</option>
              {receivers.map((receiver) => (
                <option key={receiver.id} value={receiver.id}>
                  {receiver.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="status">状态</label>
            <select id="status" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="">全部</option>
              <option value="accepted">accepted</option>
              <option value="duplicate">duplicate</option>
              <option value="rejected">rejected</option>
            </select>
          </div>
        </div>
      </Card>

      <div style={{ height: 16 }} />

      <div className="grid-2" style={{ gridTemplateColumns: "minmax(0, 1.35fr) minmax(0, 1fr)" }}>
        <Card title={`最近事件（${events.length}）`} subtitle="按接收时间倒序">
          {loading ? (
            <Loading />
          ) : events.length === 0 ? (
            <Empty title="没有事件" hint="通过 /ingest/<slug> 发送一条事件后，这里会显示接收结果。" />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>事件键</th>
                    <th>数据源</th>
                    <th>状态</th>
                    <th>观测</th>
                    <th>接收时间</th>
                  </tr>
                </thead>
                <tbody>
                  {events.map((event) => (
                    <tr
                      key={event.id}
                      onClick={() => {
                        setSelected(event);
                        setReplay(null);
                        setReplayError("");
                      }}
                      style={{ cursor: "pointer", background: selected?.id === event.id ? "#f0fdfa" : undefined }}
                    >
                      <td>
                        <code className="mono">{event.event_key}</code>
                      </td>
                      <td className="small">{receiverName(event.receiver_id)}</td>
                      <td>
                        <Badge tone={statusTone(event.status)}>{event.status}</Badge>
                      </td>
                      <td>{event.observation_count}</td>
                      <td className="small">{formatTime(event.received_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title="事件详情" subtitle={selected ? selected.event_key : "选择左侧事件"}>
          {!selected ? (
            <Empty title="未选择事件" />
          ) : (
            <div className="stack">
              <dl className="kv">
                <dt>状态</dt>
                <dd>
                  <Badge tone={statusTone(selected.status)}>{selected.status}</Badge>
                </dd>
                <dt>事件时间</dt>
                <dd>{formatTime(selected.event_timestamp)}</dd>
                <dt>接收时间</dt>
                <dd>{formatTime(selected.received_at)}</dd>
                <dt>处理时间</dt>
                <dd>{formatTime(selected.processed_at)}</dd>
                <dt>mapping 版本</dt>
                <dd>{selected.mapping_version}</dd>
                <dt>payload hash</dt>
                <dd>
                  <code className="mono">{selected.payload_hash.slice(0, 16)}…</code>
                </dd>
              </dl>
              <div>
                <div className="small muted" style={{ marginBottom: 6 }}>
                  原始 payload
                </div>
                <pre className="code-block" style={{ maxHeight: 340, overflow: "auto" }}>
                  {JSON.stringify(selected.payload, null, 2)}
                </pre>
              </div>
              <div>
                <div className="toolbar" style={{ marginBottom: 8 }}>
                  <button className="btn btn-ghost btn-sm" onClick={runReplay} disabled={replayBusy || !selected.payload}>
                    {replayBusy ? "预览中…" : "重放映射预览"}
                  </button>
                </div>
                {!selected.payload && <p className="small muted">payload 已按保留期置空，无法重放。</p>}
                {replayError && <ErrorBox message={replayError} />}
                {replay && replay.previews.length === 0 && <p className="small muted">该数据源没有可预览的指标。</p>}
                {replay?.previews.map((preview) => (
                  <div key={preview.metric_id} style={{ marginTop: 12 }}>
                    <div className="small muted" style={{ marginBottom: 4 }}>
                      {preview.name} · {preview.observations.length} 条观测
                    </div>
                    <pre className="code-block" style={{ maxHeight: 180, overflow: "auto" }}>
                      {preview.prometheus || "（无输出）"}
                    </pre>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
