"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, ApiError, type Receiver } from "@/lib/api";
import { formatRelative, sourceTypeLabel } from "@/lib/format";
import { Badge, Card, CopyButton, Empty, ErrorBox, Loading, PageHeader } from "@/components/ui";

const initialDraft = {
  name: "",
  slug: "",
  description: "",
  source_type: "push" as "push" | "pull" | "probe",
  auth_type: "bearer" as "bearer" | "none",
  content_type: "application/json",
  url: "",
  interval_seconds: 60,
  timeout_seconds: 5,
  max_response_bytes: 262144,
  expected_status: 200,
};

export default function ReceiversPage() {
  const [receivers, setReceivers] = useState<Receiver[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [draft, setDraft] = useState(initialDraft);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<Receiver | null>(null);

  async function load() {
    setError("");
    try {
      const result = await api.receivers.list();
      setReceivers(result.receivers);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function create() {
    setCreating(true);
    setError("");
    try {
      const isPush = draft.source_type === "push";
      const receiver = await api.receivers.create({
        name: draft.name,
        slug: draft.slug,
        description: draft.description || null,
        source_type: draft.source_type,
        auth_type: isPush ? draft.auth_type : "none",
        content_type: draft.content_type,
        enabled: true,
        source_config: isPush
          ? null
          : {
              url: draft.url,
              interval_seconds: Number(draft.interval_seconds),
              timeout_seconds: Number(draft.timeout_seconds),
              ...(draft.source_type === "pull"
                ? { max_response_bytes: Number(draft.max_response_bytes) }
                : { expected_status: [Number(draft.expected_status)] }),
            },
      });
      setCreated(receiver);
      setDraft(initialDraft);
      setShowCreate(false);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setCreating(false);
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="Data Sources"
        title="数据源"
        description="每个数据源对应一条采集路径和一组映射规则。Push 使用 Bearer Token（只存哈希）；Pull / Probe 由 Metrics Hub 主动访问目标，不需要入站 Token。"
        actions={
          <button className="btn btn-primary" type="button" onClick={() => setShowCreate((value) => !value)}>
            {showCreate ? "收起表单" : "新建数据源"}
          </button>
        }
      />

      {error && <ErrorBox message={error} />}

      {created?.token && (
        <div className="token-banner">
          <strong>新的 Bearer Token，仅显示一次</strong>
          <div className="token-value">
            <span>{created.token}</span>
            <CopyButton value={`Authorization: Bearer ${created.token}`} label="复制 Header" />
          </div>
          <p>
            在 Gitea Webhook 或 CI 中配置 <code>Authorization: Bearer {created.token.slice(0, 12)}…</code>。关闭本页后无法再次查看。
          </p>
        </div>
      )}

      {showCreate && (
        <Card title="新建数据源" subtitle="push 由外部推送；pull 定时拉取 JSON；probe 只检查目标是否可达">
          <div className="form-grid">
            <div className="field">
              <label htmlFor="name">名称</label>
              <input
                id="name"
                type="text"
                value={draft.name}
                placeholder="Gitea Actions"
                onChange={(event) => setDraft({ ...draft, name: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="slug">Slug</label>
              <input
                id="slug"
                type="text"
                value={draft.slug}
                placeholder="gitea-actions"
                onChange={(event) => setDraft({ ...draft, slug: event.target.value })}
              />
              <span className="hint">小写字母、数字、连字符；影响 /ingest/&lt;slug&gt;</span>
            </div>
            <div className="field">
              <label htmlFor="source-type">数据源类型</label>
              <select
                id="source-type"
                value={draft.source_type}
                onChange={(event) => {
                  const sourceType = event.target.value as "push" | "pull" | "probe";
                  setDraft({
                    ...draft,
                    source_type: sourceType,
                    auth_type: sourceType === "push" ? "bearer" : "none",
                  });
                }}
              >
                <option value="push">Push（Webhook / CI 推送）</option>
                <option value="pull">Pull（定时拉取 JSON）</option>
                <option value="probe">Probe（抓取 /metrics）</option>
              </select>
            </div>
            <div className="field span-2">
              <label htmlFor="description">描述</label>
              <input
                id="description"
                type="text"
                value={draft.description}
                placeholder="可选，说明数据来源与用途"
                onChange={(event) => setDraft({ ...draft, description: event.target.value })}
              />
            </div>
            {draft.source_type !== "push" && (
              <>
                <div className="field span-2">
                  <label htmlFor="url">目标 URL</label>
                  <input
                    id="url"
                    type="text"
                    value={draft.url}
                    placeholder="http://10.0.0.5:8080/state"
                    onChange={(event) => setDraft({ ...draft, url: event.target.value })}
                  />
                  <span className="hint">集群内地址允许 http；禁止 loopback、链路本地与云元数据地址</span>
                </div>
                <div className="field">
                  <label htmlFor="interval">采集间隔（秒）</label>
                  <input
                    id="interval"
                    type="number"
                    min={5}
                    max={86400}
                    value={draft.interval_seconds}
                    onChange={(event) => setDraft({ ...draft, interval_seconds: Number(event.target.value) })}
                  />
                </div>
                <div className="field">
                  <label htmlFor="timeout">请求超时（秒）</label>
                  <input
                    id="timeout"
                    type="number"
                    min={0.1}
                    max={300}
                    step={0.1}
                    value={draft.timeout_seconds}
                    onChange={(event) => setDraft({ ...draft, timeout_seconds: Number(event.target.value) })}
                  />
                </div>
                {draft.source_type === "pull" ? (
                  <div className="field span-2">
                    <label htmlFor="max-bytes">响应体上限（字节）</label>
                    <input
                      id="max-bytes"
                      type="number"
                      min={1024}
                      max={10485760}
                      value={draft.max_response_bytes}
                      onChange={(event) => setDraft({ ...draft, max_response_bytes: Number(event.target.value) })}
                    />
                  </div>
                ) : (
                  <div className="field span-2">
                    <label htmlFor="expected-status">期望状态码</label>
                    <input
                      id="expected-status"
                      type="number"
                      min={100}
                      max={599}
                      value={draft.expected_status}
                      onChange={(event) => setDraft({ ...draft, expected_status: Number(event.target.value) })}
                    />
                  </div>
                )}
              </>
            )}
            {draft.source_type === "push" && (
              <div className="field">
                <label htmlFor="auth">认证方式</label>
                <select
                  id="auth"
                  value={draft.auth_type}
                  onChange={(event) =>
                    setDraft({ ...draft, auth_type: event.target.value as "bearer" | "none" })
                  }
                >
                  <option value="bearer">Bearer Token（推荐）</option>
                  <option value="none">不认证（仅限受控网络）</option>
                </select>
              </div>
            )}
            <div className="field">
              <label htmlFor="content-type">Content-Type</label>
              <input
                id="content-type"
                type="text"
                value={draft.content_type}
                onChange={(event) => setDraft({ ...draft, content_type: event.target.value })}
              />
            </div>
          </div>
          <div className="row" style={{ marginTop: 14 }}>
            <button
              className="btn btn-primary"
              type="button"
              disabled={
                creating ||
                !draft.name ||
                !draft.slug ||
                (draft.source_type !== "push" && !draft.url)
              }
              onClick={() => void create()}
            >
              {creating ? "创建中…" : draft.source_type === "push" ? "创建并生成 Token" : "创建数据源"}
            </button>
            <button className="btn" type="button" onClick={() => setShowCreate(false)}>
              取消
            </button>
          </div>
        </Card>
      )}

      <Card title={`全部数据源（${receivers.length}）`} subtitle="按创建时间倒序">
        {loading ? (
          <Loading />
        ) : receivers.length === 0 ? (
          <Empty title="还没有数据源" hint="点击右上角“新建数据源”开始。" />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>名称</th>
                  <th>类型</th>
                  <th>认证</th>
                  <th>指标</th>
                  <th>最近事件</th>
                  <th>状态</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {receivers.map((receiver) => (
                  <tr key={receiver.id}>
                    <td>
                      <Link href={`/receivers/detail/?id=${receiver.id}`}>
                        <strong>{receiver.name}</strong>
                      </Link>
                      <div className="small muted">
                        <code className="mono">{receiver.slug}</code>
                        {receiver.description ? ` · ${receiver.description}` : ""}
                      </div>
                    </td>
                    <td>
                      <Badge tone="info">{sourceTypeLabel(receiver.source_type)}</Badge>
                    </td>
                    <td className="small">{receiver.auth_type}</td>
                    <td>{receiver.definition_count}</td>
                    <td className="small">{formatRelative(receiver.last_event_at)}</td>
                    <td>
                      {receiver.enabled ? <Badge tone="good">启用</Badge> : <Badge>停用</Badge>}
                    </td>
                    <td>
                      <Link className="btn btn-ghost btn-sm" href={`/receivers/detail/?id=${receiver.id}`}>
                        管理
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
