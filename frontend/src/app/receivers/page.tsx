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
  auth_type: "bearer" as "bearer" | "none",
  content_type: "application/json",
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
      const receiver = await api.receivers.create({
        ...draft,
        description: draft.description || null,
        source_type: "push",
        enabled: true,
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
        description="每个数据源对应一个 ingest 路径和一组映射规则。Push 数据源使用 Bearer Token；Token 只存哈希，明文仅创建或轮换时展示一次。"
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
        <Card title="新建 Push 数据源" subtitle="Phase 1 先开放 push；pull / probe 在 Phase 2 接入" className="mb">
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
              disabled={creating || !draft.name || !draft.slug}
              onClick={() => void create()}
            >
              {creating ? "创建中…" : "创建并生成 Token"}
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
