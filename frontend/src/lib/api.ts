const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    cache: "no-store",
  });
  if (response.status === 204) {
    return undefined as T;
  }
  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  if (!response.ok) {
    const err = (body as { error?: { code?: string; message?: string } } | null)?.error;
    throw new ApiError(response.status, err?.code ?? "request_failed", err?.message ?? response.statusText);
  }
  return body as T;
}

export interface ProbeInfo {
  success: boolean;
  duration_seconds: number;
  status_code: number;
  last_check_at: number;
  last_error: string | null;
}

export interface Receiver {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  source_type: "push" | "pull" | "probe";
  enabled: boolean;
  auth_type: "bearer" | "none";
  token_prefix: string | null;
  token_created_at: number | null;
  token_last_used_at: number | null;
  previous_token_expires_at: number | null;
  content_type: string;
  source_config: Record<string, unknown> | null;
  probe: ProbeInfo | null;
  last_event_at: number | null;
  definition_count: number;
  created_at: number;
  updated_at: number;
  ingest_url: string;
  ingest_absolute_url: string | null;
  token?: string;
  grace_seconds?: number;
}

export interface MetricDefinition {
  id: string;
  receiver_id: string;
  name: string;
  help: string;
  type: "gauge" | "counter" | "histogram";
  aggregation: "instant" | "windowed" | "cumulative";
  window: "1h" | "24h" | "7d" | null;
  buckets: number[] | null;
  mapping: Record<string, unknown>;
  expose_last_event: boolean;
  enabled: boolean;
  version: number;
  created_at: number;
  updated_at: number;
}

export interface HubStatus {
  version: string;
  revision: string;
  uptime_seconds: number;
  receivers: number;
  metric_definitions: number;
  active_metric_definitions: number;
  series: number;
  event_journal: number;
  event_observations: number;
  last_event_at: number | null;
  database: string;
}

export interface PreviewObservation {
  name: string;
  type: string;
  labels: Record<string, string>;
  value: number | null;
  buckets: number[] | null;
  bucket_counts: number[] | null;
  count: number | null;
  sum: number | null;
}

export interface PreviewResult {
  event_id: string;
  event_timestamp: number;
  observations: PreviewObservation[];
  prometheus: string;
}

export interface SeriesPoint {
  value: number;
  event_timestamp: number;
  updated_at: number;
}

export interface SeriesItem {
  labels: Record<string, string>;
  value: number;
  count: number | null;
  sum: number | null;
  buckets: number[] | null;
  bucket_counts: number[] | null;
  event_timestamp: number;
  updated_at: number;
  history: SeriesPoint[];
}

export interface QueryResult {
  metric: string;
  type: string;
  aggregation: string;
  window: string | null;
  help: string;
  expose_last_event: boolean;
  series: SeriesItem[];
  truncated: boolean;
}

export interface EventItem {
  id: string;
  receiver_id: string;
  event_key: string;
  payload_hash: string;
  event_timestamp: number;
  received_at: number;
  processed_at: number | null;
  mapping_version: number;
  status: string;
  payload: unknown;
  observation_count: number;
}

export interface BackupInfo {
  enabled: boolean;
  hour: number;
  retention: number;
  last: {
    path?: string;
    size_bytes?: number;
    integrity?: string;
    pruned?: string[];
    created_at?: string;
    finished_at_ms?: number;
    duration_seconds?: number;
    error?: string;
  } | null;
  next_hint: string | null;
}

export interface EventPreview {
  metric_id: string;
  name: string;
  type: string;
  event_id: string;
  event_timestamp: number;
  observations: { labels: Record<string, string>; value: number }[];
  prometheus: string;
}

export interface EventReplay {
  event_id: string;
  receiver_id: string;
  event_key: string;
  event_timestamp: number;
  received_at: number;
  previews: EventPreview[];
}

export interface AuditItem {
  id: string;
  action: string;
  target_type: string;
  target_id: string | null;
  detail: string | null;
  client_addr: string | null;
  created_at: number;
}

export interface RebuildJob {
  id: string;
  status: "running" | "completed" | "failed";
  metric: string | null;
  processed: number;
  error: string | null;
}

export const api = {
  status: () => request<HubStatus>("/status"),
  backupStatus: () => request<BackupInfo>("/backup"),
  backupNow: () => request<NonNullable<BackupInfo["last"]>>("/backup", { method: "POST" }),
  audit: (limit = 50) => request<{ audit: AuditItem[] }>(`/audit?limit=${limit}`),
  receivers: {
    list: () => request<{ receivers: Receiver[] }>("/receivers"),
    get: (id: string) => request<Receiver>(`/receivers/${id}`),
    create: (body: Record<string, unknown>) =>
      request<Receiver>("/receivers", { method: "POST", body: JSON.stringify(body) }),
    update: (id: string, body: Record<string, unknown>) =>
      request<Receiver>(`/receivers/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
    remove: (id: string) => request<void>(`/receivers/${id}`, { method: "DELETE" }),
    rotate: (id: string, graceSeconds: number) =>
      request<Receiver>(`/receivers/${id}/rotate-token`, {
        method: "POST",
        body: JSON.stringify({ grace_seconds: graceSeconds }),
      }),
    test: (id: string, body: Record<string, unknown>) =>
      request<PreviewResult>(`/receivers/${id}/test`, { method: "POST", body: JSON.stringify(body) }),
    pull: (id: string) =>
      request<{ status: string; observations: number }>(`/receivers/${id}/pull`, {
        method: "POST",
      }),
    probe: (id: string) =>
      request<{
        status: string;
        success: boolean;
        duration_seconds: number;
        status_code: number;
        last_error: string | null;
      }>(`/receivers/${id}/probe`, { method: "POST" }),
  },
  metrics: {
    list: (receiverId?: string) =>
      request<{ metrics: MetricDefinition[] }>(
        receiverId ? `/metrics?receiver_id=${encodeURIComponent(receiverId)}` : "/metrics",
      ),
    create: (receiverId: string, body: Record<string, unknown>) =>
      request<MetricDefinition>(`/receivers/${receiverId}/metrics`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    update: (id: string, body: Record<string, unknown>) =>
      request<MetricDefinition>(`/metrics/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
    remove: (id: string) => request<void>(`/metrics/${id}`, { method: "DELETE" }),
    preview: (body: Record<string, unknown>) =>
      request<PreviewResult>("/metrics/preview", { method: "POST", body: JSON.stringify(body) }),
  },
  events: {
    list: (receiverId?: string, status?: string, limit = 50) => {
      const params = new URLSearchParams({ limit: String(limit) });
      if (receiverId) params.set("receiver_id", receiverId);
      if (status) params.set("status", status);
      return request<{ events: EventItem[] }>(`/events?${params.toString()}`);
    },
    preview: (eventId: string, metricId?: string) =>
      request<EventReplay>(`/events/${eventId}/preview`, {
        method: "POST",
        body: JSON.stringify(metricId ? { metric_id: metricId } : {}),
      }),
  },
  query: (metric: string, labels?: Record<string, string>) => {
    const params = new URLSearchParams({ metric });
    if (labels && Object.keys(labels).length > 0) {
      params.set("labels", JSON.stringify(labels));
    }
    return request<QueryResult>(`/query?${params.toString()}`);
  },
  rebuild: (metric?: string) =>
    request<RebuildJob>("/rebuild", { method: "POST", body: JSON.stringify(metric ? { metric } : {}) }),
  rebuildStatus: (jobId: string) => request<RebuildJob>(`/rebuild/${jobId}`),
};
