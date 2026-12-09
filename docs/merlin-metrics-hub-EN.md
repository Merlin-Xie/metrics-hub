# Merlin Metrics Hub

## Technical Architecture and System Design

| Property | Value |
|---|---|
| Project | Merlin Metrics Hub |
| Version | v0.2.0 |
| Date | 2026-12-08 |
| Category | Stateful, Dynamic Prometheus Metrics Hub |
| Deployment | Kubernetes / RKE2 |
| Frontend | Next.js (static export) |
| Backend | FastAPI |
| Database | SQLite |
| License | Apache-2.0 |

**Design Principles:** Lightweight · Stateful · Self-hosted · Prometheus Native

> **Revision summary for v0.2.0**
>
> 1. The frontend is exported statically and served by FastAPI. The process model is a single process with three listeners: 8080 (UI + management API), 8081 (ingestion), and 9090 (metrics).
> 2. Data sources are split into `push`, `pull`, and `probe`. `pull` and `probe` are part of v1 and support only cluster-internal, unauthenticated endpoints.
> 3. The hub holds authoritative state: a new `event_observations` table rebuilds windows; `metric_windows` is removed.
> 4. Time windows are limited to 1h / 24h / 7d, use event time, and use a bucket width that scales with the window.
> 5. The public ingestion identifier is `slug`; the scrape endpoint is corrected; event keys, retention, error tables, audit tables, and self-metrics are specified.
> 6. Security relies on Kubernetes RBAC and NetworkPolicy rather than an application login; `pull` / `probe` add outbound SSRF protection.
> 7. Deployment adds the `Recreate` strategy and in-process backups to avoid RWO volume contention from CronJobs.

---

# 1. Project Overview

## 1.1 Background

In self-hosted infrastructure and application development environments, services generate data that is valuable for monitoring, for example:

- Gitea Actions workflow and job execution status.
- Gitea Runner availability and workload status.
- Application deployment success rates and duration.
- Automation script execution counts and failures.
- Health of internal services and self-developed applications.

This data is usually produced through Webhooks, HTTP APIs, or other application-specific mechanisms, but the sources do not expose Prometheus-native metrics.

Traditional solutions require a dedicated Exporter per data source, which increases development and maintenance cost.

Merlin Metrics Hub solves this through configurable ingestion.

## 1.2 Goals

Build a lightweight, stateful, configurable metrics ingestion layer:

1. Users create Receivers in the WebUI and choose a source type.
2. The platform receives pushed data, or actively pulls JSON or probes targets.
3. The platform applies field mapping, type conversion, and aggregation.
4. The platform keeps the result as Prometheus metrics in its own state.
5. The platform exposes metrics through a fixed `/metrics` endpoint, so Prometheus is configured once.

Adding receivers, metrics, or mappings requires neither Prometheus configuration changes nor a restart.

**The hub owns authoritative state.** Prometheus stores sampled series of that state; the hub stores current values, last event timestamps, window aggregates, and event history.

## 1.3 Non-Goals

The initial release does not aim to:

- Replace Prometheus as a time-series database.
- Replace Grafana as a visualization platform.
- Provide general-purpose log storage and search.
- Fully replace OpenTelemetry Collector.
- Support distributed multi-instance metric synchronization (addressed later by a dedicated aggregation layer, see §18).
- Provide a general pipeline orchestration or expression engine.
- Provide full blackbox probing (TLS chain inspection, DNS resolution, ICMP, multi-hop).

## 1.4 Usage Scenarios

| Scenario | Source type | Typical metrics |
|---|---|---|
| Gitea Webhook pushes job status | `push` | `gitea_jobs_total`, `gitea_job_duration_seconds` |
| Pull JSON status from an internal service | `pull` | Queue length, online users, version |
| Periodically check whether a service is alive | `probe` | `probe_success`, `probe_duration_seconds` |
| Webhook pushes runner heartbeat | `push` | `gitea_runner_busy` |
| Count deployments in the last 7 days | `push` + `windowed` | `deployments_last_7d` |

---

# 2. Overall Architecture

## 2.1 Process and Port Topology

The platform is a single process, single image, and multiple listeners. The management and data planes share one Python process and one Runtime, which guarantees that `/metrics` reads memory only.

```text
┌──────────────────────── Container (single process) ────────────────────────┐
│                                                                           │
│   :8080  Hub App                     :8081  Ingest App                    │
│   ┌───────────────────────┐          ┌───────────────────────┐            │
│   │ /           static UI │          │ POST /ingest/{slug}   │            │
│   │ /api/v1/*   admin API │          │ auth / rate limit     │            │
│   │ /healthz              │          │ /healthz              │            │
│   └───────────┬───────────┘          └───────────┬───────────┘            │
│               │                                   │                       │
│               ▼                                   ▼                       │
│   ┌───────────────────────────────────────────────────────────┐          │
│   │                    Ingest Pipeline                        │          │
│   │  auth → validate → event key → map → aggregate → tx → RAM │          │
│   └───────────────────────────┬───────────────────────────────┘          │
│                               │                                          │
│   ┌───────────────────────────▼───────────────────────────────┐          │
│   │                   Runtime (authoritative state)            │          │
│   │  Series Store · Window Buckets · Probe State · Scheduler   │          │
│   └───────────┬───────────────────────────────┬───────────────┘          │
│               │                               │                          │
│   ┌───────────▼───────────┐      ┌────────────▼────────────┐             │
│   │ SQLite (WAL)          │      │ :9090 Metrics App        │             │
│   │ config / log / obs /  │      │ GET /metrics             │             │
│   │ state                 │      │ GET /healthz             │             │
│   └───────────────────────┘      └──────────────────────────┘             │
└───────────────────────────────────────────────────────────────────────────┘
```

### Port responsibilities

| Port | App | Purpose | Exposure |
|---:|---|---|---|
| 8080 | Hub App | Static UI, management API, health | Management access only |
| 8081 | Ingest App | Data ingestion | Data-source workloads only |
| 9090 | Metrics App | Prometheus exposition | Prometheus only |

**Why ingestion uses a separate port.** NetworkPolicy filters on IP and port, never on path. If the management API and ingestion shared 8080, any Pod allowed to send data could also call the management API. With separate ports, data sources are allowed to reach 8081 only, and the management surface stays unreachable.

Simple deployments may merge ingestion back into 8080 by configuration; doing so accepts that anyone who can reach 8080 can administer the platform. The default does not merge.

### Services

| Service | Port | Purpose | Access |
|---|---:|---|---|
| `metrics-hub` | 8080 | WebUI, management API | Cluster internal |
| `metrics-hub` | 8081 | Data ingestion | Cluster internal |
| `metrics-hub-exporter` | 9090 | Prometheus metrics | Cluster internal |

The platform creates no Ingress and exposes no NodePort or LoadBalancer.

The WebUI is accessed through port-forwarding:

```bash
kubectl -n monitoring port-forward svc/metrics-hub 8080:8080
```

## 2.2 Three Data Flows

```text
push   Gitea / Runner / scripts ──POST JSON──▶ :8081 /ingest/{slug}
                                              └─▶ map → observations → state / windows

pull   Scheduler ──GET JSON──▶ internal service └─▶ same mapping pipeline → observations

probe  Scheduler ──GET──▶ internal service      └─▶ built-in probe_* metrics (no mapping)
```

All three flows write into the same Runtime state and are exposed by the same `/metrics` endpoint.

## 2.3 Core Principles

### Fixed Prometheus scrape endpoint

All metrics share one fixed endpoint:

```text
http://metrics-hub-exporter.monitoring.svc.cluster.local:9090/metrics
```

Prometheus needs a single scrape job. Adding receivers, metrics, or mappings never touches Prometheus configuration.

### The hub owns authoritative state

The platform is not a stateless forwarder. It maintains every metric's current value, last event timestamp, window buckets, and probe results:

- `/metrics` reads memory only and never queries the database.
- After a restart, state and windows are restored from SQLite.
- The WebUI can show live series and window values without Grafana.

### Separate management and data planes

The management plane changes configuration; the data plane ingests, transforms, and exposes. They share the Runtime inside one process but are isolated at the network layer by ports and NetworkPolicy.

### Single process first

The first release adds no message queue, standalone worker, Redis, or PostgreSQL. SQLite and a single process are sufficient for the target scale and keep operations simple.

---

# 3. Kubernetes Deployment

## 3.1 Network Architecture

| Direction | Source | Target | Notes |
|---|---|---|---|
| Push | Gitea / Runner / scripts | `metrics-hub:8081` | NetworkPolicy allows by namespace or Pod label |
| Management | Administrator workstation | `metrics-hub:8080` | Through port-forward |
| Scrape | Prometheus | `metrics-hub-exporter:9090` | Monitoring namespace only |
| Pull / probe | The hub itself | Cluster-internal services | Outbound, constrained by SSRF policy |

Ingestion endpoint example:

```text
http://metrics-hub.monitoring.svc.cluster.local:8081/ingest/gitea-actions
```

Prometheus scrape address:

```text
metrics-hub-exporter.monitoring.svc.cluster.local:9090
```

## 3.2 Gitea Webhook Integration

Gitea can reach Kubernetes internal Service DNS directly:

```text
http://metrics-hub.monitoring.svc.cluster.local:8081/ingest/gitea-actions
```

Requirements:

- The Gitea Pod must be able to reach the Service.
- NetworkPolicy must allow the Gitea namespace to 8081.
- Gitea's webhook SSRF protection must permit this internal address.
- The receiver authenticates with a Bearer token; network location is not the control.
- Global SSRF protection in Gitea should not be disabled.

Gitea supports configuring an Authorization header on webhooks; place the receiver token there.

## 3.3 Prometheus Configuration

A single scrape configuration is required:

```yaml
scrape_configs:
  - job_name: metrics-hub
    scrape_interval: 15s
    scrape_timeout: 10s
    static_configs:
      - targets:
          - metrics-hub-exporter.monitoring.svc.cluster.local:9090
```

Inject it through the existing Prometheus Helm chart's `additionalScrapeConfigs`.

`/metrics` should respond in milliseconds; scrape duration is self-monitored (see §11.5).

## 3.4 Persistence

| Property | Recommendation |
|---|---|
| PVC size | 1Gi initially |
| StorageClass | Existing SSD StorageClass |
| Access mode | ReadWriteOnce |
| SQLite mode | WAL |
| Runtime | Single replica |
| Backup | In-process daily online backup, see §16.2 |

For the target workload (small numbers of job, runner, and health events), 1Gi is sufficient. If in-process backups keep 7 copies, size the volume at roughly 8 times the database size, or place backups on a separate volume. Actual capacity depends on raw payload retention and observation volume.

## 3.5 Pod Strategy

- `replicaCount: 1`.
- The Deployment must use `strategy: Recreate`: an RWO volume plus the default RollingUpdate leaves the new Pod stuck on mounting.
- Run as non-root with a read-only root filesystem and an `emptyDir` for `/tmp`.
- Readiness and liveness probes target `/healthz` on 8080; the metrics port has its own health check.
- Use `ReadWriteOncePod` where the CSI driver supports it.
- Resource budget: see §15.

---

# 4. Technology Stack

| Component | Technology | Purpose |
|---|---|---|
| WebUI | Next.js (`output: 'export'`) | Static export built at image build time, no Node at runtime |
| Backend | FastAPI + Uvicorn | Management API, ingestion, exposition |
| Process model | Single-process asyncio | Shared Runtime, multiple listeners |
| Database | SQLite (WAL) | Configuration, events, observations, state |
| ORM | SQLAlchemy | Database models |
| Migration | Alembic | Schema migration |
| Metrics | prometheus-client | Custom Collector and text exposition |
| JSON mapping | JSONPath (restricted subset) | Field mapping and fan-out |
| Scheduling | asyncio tasks | Periodic pull and probe |
| Frontend UI | Tailwind CSS + shadcn/ui | UI components |
| Deployment | Helm | Kubernetes deployment |
| Monitoring | Prometheus | Metric scraping |
| Visualization | Grafana / built-in Series Explorer | Data consumption |

## 4.1 Frontend Form

The frontend is statically exported:

- `next build` emits `out/`, copied into the backend image at build time.
- FastAPI serves it with `StaticFiles(html=True)`; API routes are registered first and static files are mounted last.
- Unknown paths return `index.html` to support client-side routing.
- The UI and API are same-origin, so **CORS is disabled**.
- Features requiring server rendering, Server Actions, ISR, or Route Handlers are not used.

Static export cannot enumerate runtime IDs at build time, so detail pages use query parameters instead of dynamic route segments:

```text
/receivers/detail?id=<uuid>
/metrics/detail?id=<uuid>
```

Routes such as `/receivers/[id]` are not used.

## 4.2 SQLite Configuration

```sql
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
```

Constraints:

- A single async write lock serializes all write transactions inside the process.
- Concurrent reads are allowed; reporting queries use a read-only connection.
- Batched writes are not required in v1; introduce them if ingestion grows.
- No SQL is executed during a Prometheus scrape.
- Run `VACUUM` occasionally and monitor database file size.

`PRAGMA synchronous=NORMAL` means a power loss may lose the most recent transactions. This trade-off must be documented in the deployment guide.

## 4.3 Concurrency Model

- One Uvicorn event loop hosts three ASGI applications.
- Three `uvicorn.Server` instances run in the same loop; only one installs signal handlers (newer Uvicorn: `install_signal_handlers=False`).
- Write path: `asyncio.Lock` → dedup insert → observations insert → state upsert → `COMMIT` → update memory.
- Pull and probe run as scheduled asyncio tasks with a global concurrency cap, per-target timeout, and failure backoff.
- No Celery, RabbitMQ, or Redis.

---

# 5. Sources (Receivers)

## 5.1 Receiver Model

A Receiver is the platform's ingestion unit. The entity keeps the name Receiver and the management path `/api/v1/receivers` for compatibility; `source_type` distinguishes the three forms.

| Field | Description |
|---|---|
| id | Internal UUID |
| slug | Public identifier used in `/ingest/{slug}`, globally unique |
| name | Display name |
| description | Description |
| source_type | `push` / `pull` / `probe` |
| enabled | Whether the receiver is active |
| auth_type | `bearer` / `none` |
| token_hash | Bearer token hash (push only) |
| token_prefix | Token prefix (for example `mh_7f3c`) for UI identification |
| token_created_at | Token creation time |
| token_last_used_at | Last successful verification (updated at most once per minute) |
| previous_token_hash | Hash of the old token, valid during the rotation grace period |
| previous_token_expires_at | Expiry of the old token |
| content_type | Expected format; v1 supports `application/json` only |
| source_config | Type-specific configuration (JSON) |
| created_at | Creation timestamp |
| updated_at | Last update timestamp |

`slug` must match `[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?` and is immutable after creation. `id` is used by the management API; `slug` is used by ingestion. They are not interchangeable.

## 5.2 push: Webhook Delivery

- Path: `POST /ingest/{slug}`.
- Auth: `Authorization: Bearer <TOKEN>`.
- The token is returned in plaintext once at creation or rotation; only its hash is stored.
- Body limit 1 MiB; JSON depth limit 32.
- Each receiver has its own token and rate-limit bucket.

```http
POST /ingest/gitea-actions
Authorization: Bearer mh_7f3c...
Content-Type: application/json

{"action":"completed","workflow_job":{...}}
```

### Token Lifecycle

- A token is issued automatically when a `push` receiver is created; plaintext appears only in the create or rotate response.
- Tokens are **long-lived and are not rotated on a schedule**. Rotation is an incident response (leak, staff change, audit requirement), not routine maintenance.
- Rotation requires editing the source's webhook configuration by hand. That is by design: the platform stores no management credentials for Gitea or other sources and cannot edit their configuration.
- The rotate endpoint grants a **24-hour grace period** by default (`grace_seconds`, 0 means immediate expiry, maximum 7 days). The old token still verifies during the grace period, so webhooks can be updated one by one without an ingestion gap.
- The UI shows a ready-to-paste `Authorization: Bearer ...` after create/rotate and offers a "send a test event with this token" action; update the source only after the new token works.
- When several repositories share one receiver, prefer a Gitea organization-level webhook so there is only one place to edit.
- Rotation, disable, and delete all write audit records; audit records never contain the token or its hash.

## 5.3 pull: Periodic JSON Fetch

- The platform issues a `GET` on a fixed interval and reads a JSON body.
- The response goes through the **same** mapping pipeline as push and produces observations.
- Use it when a service exposes a status JSON but has no Exporter.

`source_config`:

```json
{
  "url": "http://my-service.apps.svc.cluster.local:8080/status",
  "method": "GET",
  "interval_seconds": 60,
  "timeout_seconds": 5,
  "max_response_bytes": 262144
}
```

Constraints:

- **Cluster-internal, unauthenticated endpoints only**: no custom headers, no Basic/Bearer, no stored target credentials.
- Only `http` and `https`; `https` uses the system CA and cannot skip verification.
- Redirects are disabled.
- The response must be `application/json` and an object or array.
- Pull is a periodic snapshot and **bypasses event deduplication**; map it to `instant` metrics. Mapping to `counter` increments on every successful pull, and that semantic is the user's explicit choice.

Failure handling:

- Connection failure, timeout, non-2xx, non-JSON, or mapping failure is written to `ingest_errors`; metrics are not updated.
- Consecutive failures back off exponentially to a 5-minute maximum, then return to the normal interval.
- `metrics_hub_pull_last_success_timestamp_seconds{receiver}` is exposed.

## 5.4 probe: Active Checks

- The platform issues a periodic `GET` and cares only about reachability, duration, and status code.
- The result bypasses the mapping pipeline and produces built-in metrics.
- Use it for "is this service alive", instead of adding a blackbox exporter and scrape job per service.

`source_config`:

```json
{
  "url": "http://my-service.apps.svc.cluster.local:8080/healthz",
  "method": "GET",
  "interval_seconds": 30,
  "timeout_seconds": 3,
  "expected_status": [200, 204]
}
```

Built-in metrics:

```prometheus
probe_success{receiver="my-service",target="http://..."} 1
probe_duration_seconds{receiver="my-service",target="http://..."} 0.012
probe_status_code{receiver="my-service",target="http://..."} 200
probe_last_check_timestamp_seconds{receiver="my-service",target="http://..."} 1796550000
```

- `probe_success` is 1 when the status matches `expected_status`, otherwise 0.
- On connection failure, `probe_status_code` is 0, `probe_success` is 0, and the timestamp is still emitted.
- Probe results persist in `probe_state` and survive restarts.
- The `probe_` prefix is reserved (see §7.3).

## 5.5 Outbound Access Security

Pull and probe make the platform fetch user-supplied URLs. That is the feature and the risk. v1 must implement:

1. Only `http` / `https`; reject other schemes and URLs containing userinfo.
2. Resolve the host at save time and reject `169.254.0.0/16` (including cloud metadata), `127.0.0.0/8`, `::1`, `fe80::/10`, and multicast addresses.
3. Allow RFC1918 private addresses and ClusterIPs; that is the intended scope.
4. Disable redirects; cap timeout at 5 seconds; cap the response body at 256 KiB and abort once the cap is reached.
5. Global concurrency cap (default 8); one in-flight request per target.
6. Log target, duration, and result per request; never log the full response body.

If DNS resolution at request time differs from save time (DNS rebinding), re-validate and reject.

---

# 6. JSON Mapping

## 6.1 Example

Input (simplified Gitea `workflow_job`):

```json
{
  "action": "completed",
  "workflow_job": {
    "id": 12345,
    "name": "build",
    "status": "success",
    "runner_name": "runner-01",
    "labels": ["ubuntu-latest"],
    "started_at": "2026-12-08T01:00:00Z",
    "completed_at": "2026-12-08T01:02:06Z"
  },
  "repository": {"full_name": "flint/myproject"}
}
```

Mapping:

```json
{
  "event_id": {
    "path": "$.workflow_job.id",
    "prefix": "gitea-job-",
    "extra": ["$.action", "$.workflow_job.status"]
  },
  "timestamp": {"path": "$.workflow_job.completed_at", "format": "iso8601"},
  "labels": [
    {"name": "repository", "path": "$.repository.full_name", "max_length": 64},
    {"name": "workflow", "path": "$.workflow_job.name", "max_length": 64},
    {"name": "runner_class", "path": "$.workflow_job.labels[0]", "default": "unknown", "max_length": 32},
    {"name": "status", "path": "$.workflow_job.status", "max_length": 32}
  ],
  "value": {
    "path": "$.workflow_job.completed_at",
    "transform": {
      "kind": "timestamp_diff",
      "from": "$.workflow_job.started_at",
      "unit": "seconds"
    }
  }
}
```

Output:

```prometheus
gitea_job_duration_seconds_bucket{repository="flint/myproject",workflow="build",runner_class="ubuntu-latest",status="success",le="120"} 1
gitea_job_duration_seconds_bucket{repository="flint/myproject",workflow="build",runner_class="ubuntu-latest",status="success",le="+Inf"} 1
gitea_job_duration_seconds_sum{repository="flint/myproject",workflow="build",runner_class="ubuntu-latest",status="success"} 126
gitea_job_duration_seconds_count{repository="flint/myproject",workflow="build",runner_class="ubuntu-latest",status="success"} 1
```

Do not map `runner_name`: Gitea may create a fresh runner per job, so every run produces
a new series, hits the cardinality cap, and loses one `increase()` baseline per new
series. Keep the runner name in the event payload for troubleshooting; if a runner
dimension is required, use a separate low-cardinality gauge such as `gitea_runner_busy`
keyed by a stable registered runner or runner pool.

`event_id` must distinguish job state transitions. Gitea sends the same job as
`queued`, `waiting`, `in_progress`, and `completed`; using only
`workflow_job.id` makes later states look like "same key, different payload" and
returns `409 idempotency_conflict`. Adding `action` and `status` through `extra`
gives each state its own key (for example
`gitea-job-12345-in_progress-in_progress`), while retries of one state still
deduplicate.

## 6.2 Mapping Structure

| Field | Required | Description |
|---|---|---|
| `event_id` | No | Event key source; `path` plus optional `prefix`/`extra`/`delimiter`. Falls back to the payload hash |
| `timestamp` | No | Event time; `format` is `iso8601`, `unix_seconds`, or `unix_millis`. Defaults to receive time |
| `each` | No | Array fan-out path, e.g. `$.commits[*]` |
| `labels` | Yes | At most 16 labels |
| `value` | Yes | Numeric source or transform; may use `constant` |

`labels[]`:

| Field | Description |
|---|---|
| `name` | Label name, Prometheus-compatible |
| `path` | JSONPath |
| `default` | Value when missing |
| `max_length` | Truncation length, default 128 |
| `required` | Fail when missing, default false |

`value`:

| Field | Description |
|---|---|
| `path` | JSONPath |
| `constant` | Fixed number, e.g. `1` for counting events |
| `default` | Value when missing |
| `transform` | Transform operator, see §6.3 |
| `value_map` | String-to-number map, e.g. status encoding |

## 6.3 Transform Operators

v1 supports exactly four operators and no general expression engine:

| `kind` | Parameters | Purpose |
|---|---|---|
| `none` | — | Use the value as-is |
| `scale` | `factor` | Unit conversion, e.g. ms to s, bytes to MB |
| `timestamp_diff` | `from`, `unit` | Subtract two timestamps, yielding seconds or milliseconds |
| `value_map` | `map` | Encode enum strings, e.g. `success → 1` |

Example: encoding status.

```json
"value": {"path": "$.status", "value_map": {"success": 1, "failure": 0, "cancelled": 0}}
```

## 6.4 Array Fan-Out

`each` supports one level of fan-out:

```json
{
  "each": "$.commits[*]",
  "labels": [
    {"name": "repository", "path": "$.repository.full_name"},
    {"name": "author", "path": "$.author.name"}
  ],
  "value": {"constant": 1}
}
```

- With `each` set, `path` values in `labels` and `value` are evaluated relative to the current element (`$` is the element). `event_id` and `timestamp` are always evaluated against the root object.
- A single event may fan out to at most 100 observations; beyond that, `422 too_many_observations`.
- Nested fan-out is unsupported; pre-process at the source or split into multiple metrics.
- All observations from one event share one event key; deduplication remains at event level.

## 6.5 Types and Validation

| Mapping type | Description | Validation |
|---|---|---|
| Value | Numeric metric | Must be a finite number; booleans become 1/0 |
| Label | Prometheus label | String; empty falls back to `default`; truncation warns |
| Enum | Enumerated state | Exposed as a label, or encoded via `value_map` |
| Timestamp | Event time | Must be plausible (before 2000 or more than 24h in the future is invalid) |
| Boolean | Boolean | `true → 1`, `false → 0` |

Mapping failures return `422` with the failing JSONPath and reason, so the UI can point at the field.

## 6.6 Preview and Test

- `POST /api/v1/metrics/preview` accepts a mapping and a sample payload and returns parse results, label sets, metric names, and Prometheus text preview.
- `POST /api/v1/receivers/{id}/test` runs one event against the real receiver configuration without writing state.
- The WebUI Data Preview uses the same implementation, so "preview passed but production failed" does not happen.

---

# 7. Metric Definitions

## 7.1 Fields

| Field | Description |
|---|---|
| id | Internal UUID |
| receiver_id | Owning receiver |
| name | Prometheus metric name |
| help | Metric description |
| type | `gauge` / `counter` / `histogram` |
| aggregation | `instant` / `cumulative` / `windowed` |
| window | `1h` / `24h` / `7d`, windowed only |
| buckets | Histogram bucket bounds, histogram only |
| mapping_config | Mapping configuration |
| enabled | Whether the metric is active |
| version | Configuration version, incremented on change |
| created_at / updated_at | Timestamps |

## 7.2 Type and Aggregation Matrix

| type \ aggregation | instant | cumulative | windowed |
|---|---|---|---|
| gauge | Allowed | Not allowed | Allowed (emits a gauge) |
| counter | Not allowed | Allowed | Not allowed |
| histogram | Not allowed | Allowed | Not allowed |

Rules:

- `gauge + instant`: each event overwrites the current value.
- `counter + cumulative`: each event adds; `constant: 1` makes it an event count.
- `histogram + cumulative`: each event observes one value.
- `gauge + windowed`: sums observations inside the window, for "last 1h / 24h / 7d" metrics.
- Invalid combinations are rejected on save.

## 7.3 Naming and Reserved Prefixes

- Metric names must match `[a-zA-Z_][a-zA-Z0-9_]*` and must not contain colons (reserved for recording rules).
- Label names must match `[a-zA-Z_][a-zA-Z0-9_]*` and must not be `__name__`, `le`, or `quantile`.
- These prefixes are reserved: `metrics_hub_`, `probe_`, `promhttp_`, `go_`, `process_`, `python_`.
- Metric names are unique per receiver. Different receivers may reuse a name only with an identical label set; otherwise the save fails with a conflict.
- Counter names must end with `_total`; histogram names must not end with `_bucket`, `_sum`, `_count`, or `_created`, which the platform generates.

## 7.4 Cardinality and Label Limits

| Limit | Default | Behavior when exceeded |
|---|---:|---|
| Labels per metric | 16 | Reject on save |
| Label value length | 128 | Truncate and warn |
| Series per metric | 5000 | Reject the new series; `422 cardinality_exceeded` |
| Series globally | 50000 | Reject the new series and warn in the UI |
| Observations per event | 100 | `422 too_many_observations` |

When a cardinality limit is hit, **existing series keep updating** and only new series are rejected, so one bad label value cannot take down a metric.

Use only **bounded, enumerable** dimensions as labels; never put a value that changes per event into a label:

- Do not use: `runner_name`, `runner_id`, `job_id`, `run_id`, commit SHA, timestamps, Pod names.
- Prefer: `repository`, `workflow`, `status`, `runner_class` (for example `ubuntu-latest`, `self-hosted`, `ephemeral`). `runner_class` comes from `workflow_job.labels[0]` with `default: "unknown"`.
- Every new label combination creates a new counter/histogram series. Its first sample is the `increase()` baseline, so one increment is lost per new combination; unstable labels lose it constantly.
- Keep per-run runner names and job IDs in the event payload for troubleshooting. If a runner dimension is required, use a separate low-cardinality gauge keyed by a stable registered runner or runner pool, not the job-duration histogram.

## 7.5 Histogram Buckets

- Bucket bounds are user-configured or default to `[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300]`.
- Bounds must be strictly increasing and positive, at most 30.
- Changing bounds clears the metric's old series and observations, and `_created` restarts, preventing a mixed distribution.
- Recovery must preserve `bucket_counts`, `sum`, and `count`, see §11.1.

---

# 8. Aggregation Modes

## 8.1 Instant: Current State

Each event overwrites the current value for the same label set.

Use cases: runner busy status, service availability, running job count.

```json
{"runner": "runner-01", "busy": 1}
```

```prometheus
gitea_runner_busy{runner="runner-01"} 1
```

Out-of-order events do not overwrite newer state (see §9.3). A stale event is still journaled but does not update the gauge.

## 8.2 Cumulative: Continuous Aggregation

Each valid event increments a counter or updates a distribution.

Use cases: total job executions, success and failure counts, deployment counts, duration distributions.

```prometheus
gitea_jobs_total{status="success"} 128
```

- Counters are monotonically increasing; the platform offers no decrement.
- Duplicate events are deduplicated by event key.
- State persists the absolute value and continues after a restart. Restoring an older backup can move a counter backwards; Prometheus treats it as a reset and `rate()` shows one spike or a dropped sample. This must be documented for operators.

## 8.3 Windowed: Time Windows

A window sums observations over the recent period and emits a gauge.

| Window | Bucket width | Meaning |
|---|---|---|
| `1h` | 1 minute | Last 60 minutes |
| `24h` | 5 minutes | Last 24 hours |
| `7d` | 1 hour | Last 7 days |

Semantics:

- **Rolling window** ending at the current time, not aligned to calendar boundaries.
- **Event time**: observations are bucketed by the mapped timestamp, not receive time; late observations land in their own bucket.
- The window value is the sum of all buckets in `[now - window, now]`.
- Precision is ±1 bucket width (the oldest bucket may be counted whole), which is sufficient for alerting and display. Use counters with PromQL when exact values are required.

```prometheus
deployments_last_7d{environment="prod"} 82
```

Implementation:

- Memory holds an ordered bucket array and a running sum per `(metric_id, label_hash)`.
- Scrapes read only the running sum; history is never scanned.
- On startup, the last 7 days of `event_observations` rebuild the buckets (see §11.3).
- Observations are retained for 7 days; at the cleanup boundary a 7d window loses at most one bucket width of precision.

Multiple windows over the same events are separate metric definitions (for example `deployments_24h` and `deployments_7d`). v1 offers no custom durations.

## 8.4 Staleness Detection

A gauge only changes when a new event arrives, so it keeps its last value after the source stops sending. For gauge-like metrics the platform also exposes the last event time:

```prometheus
gitea_runner_busy_last_event_timestamp_seconds{runner="runner-01"} 1796550000
```

- Emitted for `instant` and `windowed` metrics by default; can be disabled per metric.
- Name: `<metric>_last_event_timestamp_seconds`, same labels as the main metric.
- It counts toward cardinality limits and appears in the Series Explorer.

Alerts should use this to detect stale values rather than relying on Prometheus staleness markers.

---

# 9. Event Keys, Idempotency, and Ordering

## 9.1 Event Keys

Every pushed event needs a stable key:

- When `event_id` is configured, the key is `prefix` plus the `path` and `extra`
  values joined by `delimiter`; if any part is missing, fall back to the payload hash.
- Otherwise it is the SHA-256 of the canonicalized payload (stable regardless of field order).
- The key is unique within a receiver. If one object emits multiple state updates, the
  state field must be included in `extra`; otherwise later states hit an idempotency conflict.

Pull produces no event key and is not deduplicated. Probe produces no events.

## 9.2 Duplicates and Conflicts

```sql
CREATE UNIQUE INDEX idx_event_dedup ON event_journal(receiver_id, event_key);
```

| Case | Behavior | Response |
|---|---|---|
| Same key, same content | Treated as a duplicate; no second increment | `200 {"status":"duplicate"}` |
| Same key, different payload hash | Conflict; state unchanged | `409 {"error":{"code":"idempotency_conflict"}}` |
| New key | Processed normally | `200 {"status":"accepted"}` |
| Older event time for a state metric | Journaled and observed, gauge not overwritten | `200 {"status":"stale"}` |

Deduplication records are retained for 7 days, matching the largest window. A duplicate delivered after retention may be counted again; that trade-off must be communicated to data sources.

## 9.3 Ordering

```text
10:00:00 busy = 1
10:00:05 busy = 0
10:00:03 busy = 1   ← arrives last
```

- State metrics (`instant`) keep `last_event_timestamp` and accept only newer timestamps.
- On equal timestamps, the event key is compared lexicographically for determinism.
- Cumulative metrics (`counter`, `histogram`) do not care about order; late events still add.
- Window statistics bucket by event time; late events still count.
- When a source has no reliable timestamp, receive time is used and the receiver records `timestamp_source: received_at`.

## 9.4 Response Codes

| Status | Meaning |
|---:|---|
| 200 | Accepted (`accepted` / `duplicate` / `stale`) |
| 400 | Malformed JSON |
| 401 | Missing or invalid token |
| 404 | Receiver missing or disabled |
| 409 | Idempotency conflict with different content |
| 413 | Body too large |
| 422 | Mapping, validation, or cardinality failure |
| 429 | Receiver rate limit exceeded |
| 500 | Internal error (no stack trace) |

Success body:

```json
{"status":"accepted","event_key":"...","observations":3,"duplicate":false}
```

## 9.5 Retention

| Data | Retention | Purpose |
|---|---|---|
| Event keys (journal) | 7 days | Dedup and audit |
| Raw payload | 24 hours | Event viewer |
| Observations | 7 days | Window rebuild |
| Error records | 7 days | Dashboard |
| Metric state | Forever | Until the metric is deleted |
| Audit records | 180 days | Configuration history |

Cleanup runs every 10 minutes in batches to avoid long write transactions.

---

# 10. SQLite Data Model

## 10.1 receivers

```text
receivers
├── id                TEXT PK (uuid)
├── slug              TEXT UNIQUE NOT NULL
├── name              TEXT NOT NULL
├── description       TEXT
├── source_type       TEXT NOT NULL        -- push | pull | probe
├── enabled           INTEGER NOT NULL
├── auth_type         TEXT NOT NULL        -- bearer | none
├── token_hash        TEXT
├── token_prefix      TEXT
├── token_created_at  INTEGER
├── token_last_used_at INTEGER
├── previous_token_hash TEXT
├── previous_token_expires_at INTEGER
├── content_type      TEXT NOT NULL
├── source_config     TEXT                 -- JSON
├── created_at        INTEGER
└── updated_at        INTEGER
```

## 10.2 metric_definitions

```text
metric_definitions
├── id                TEXT PK (uuid)
├── receiver_id       TEXT FK
├── name              TEXT NOT NULL
├── help              TEXT NOT NULL
├── type              TEXT NOT NULL        -- gauge | counter | histogram
├── aggregation       TEXT NOT NULL        -- instant | cumulative | windowed
├── window            TEXT                 -- 1h | 24h | 7d
├── buckets           TEXT                 -- JSON array
├── mapping_config    TEXT NOT NULL        -- JSON
├── expose_last_event INTEGER NOT NULL
├── enabled           INTEGER NOT NULL
├── version           INTEGER NOT NULL
├── created_at        INTEGER
└── updated_at        INTEGER
```

`(receiver_id, name)` is unique.

## 10.3 event_journal

Push events only.

```text
event_journal
├── id                TEXT PK (uuid)
├── receiver_id       TEXT FK
├── event_key         TEXT NOT NULL
├── payload_hash      TEXT NOT NULL
├── event_timestamp   INTEGER NOT NULL     -- epoch millis
├── received_at       INTEGER NOT NULL     -- epoch millis
├── payload           TEXT                 -- raw JSON, nulled after 24h
├── mapping_version   INTEGER NOT NULL
├── status            TEXT NOT NULL        -- accepted | stale
├── processed_at      INTEGER
└── created_at        INTEGER
```

Duplicate events are rejected by the unique index before insert, so `status` records only `accepted` and `stale`.

## 10.4 event_observations

The single source for window rebuilds. Written by push and pull; probe does not write here.

```text
event_observations
├── id                TEXT PK (uuid)
├── event_journal_id  TEXT                 -- NULL for pull
├── source_type       TEXT NOT NULL        -- push | pull
├── receiver_id       TEXT NOT NULL
├── metric_id         TEXT NOT NULL
├── metric_version    INTEGER NOT NULL
├── label_hash        TEXT NOT NULL
├── labels            TEXT NOT NULL        -- JSON
├── value             REAL NOT NULL
├── observed_at       INTEGER NOT NULL     -- event time, epoch millis
└── created_at        INTEGER
```

Indexes:

```sql
CREATE INDEX idx_obs_metric_time ON event_observations(metric_id, observed_at);
CREATE INDEX idx_obs_receiver_time ON event_observations(receiver_id, observed_at);
```

## 10.5 metric_state

```text
metric_state
├── metric_id         TEXT NOT NULL
├── label_hash        TEXT NOT NULL
├── labels            TEXT NOT NULL        -- JSON
├── value             REAL                 -- gauge / counter
├── bucket_counts     TEXT                 -- histogram, JSON
├── hist_sum          REAL
├── hist_count        INTEGER
├── created_at        INTEGER              -- _created baseline
├── last_event_ts     INTEGER
├── last_event_key    TEXT
├── metric_version    INTEGER NOT NULL
└── updated_at        INTEGER
PRIMARY KEY (metric_id, label_hash)
```

`label_hash` is the SHA-256 of labels sorted by name, so the same label set always maps to the same series.

## 10.6 probe_state

```text
probe_state
├── receiver_id       TEXT NOT NULL
├── target            TEXT NOT NULL
├── success           INTEGER NOT NULL
├── duration_seconds  REAL NOT NULL
├── status_code       INTEGER NOT NULL
├── last_check_at     INTEGER NOT NULL
└── last_error        TEXT
PRIMARY KEY (receiver_id, target)
```

## 10.7 ingest_errors

```text
ingest_errors
├── id                TEXT PK (uuid)
├── receiver_id       TEXT NOT NULL
├── source_type       TEXT NOT NULL
├── error_code        TEXT NOT NULL
├── error_detail      TEXT
├── payload_sample    TEXT                 -- truncated to 4 KiB
└── created_at        INTEGER NOT NULL
```

## 10.8 admin_audit

```text
admin_audit
├── id                TEXT PK (uuid)
├── action            TEXT NOT NULL        -- create / update / delete / rotate
├── target_type       TEXT NOT NULL
├── target_id         TEXT
├── detail            TEXT                 -- change summary, never tokens
├── client_addr       TEXT
└── created_at        INTEGER NOT NULL
```

The management plane has no login. Audit records are for after-the-fact investigation, not authorization.

---

# 11. Runtime

## 11.1 Startup and Recovery

1. Open the database and run `PRAGMA integrity_check`; refuse to start and preserve the file on failure.
2. Run Alembic migrations.
3. Load enabled receivers and metric definitions.
4. Validate definitions (naming, prefixes, combinations, buckets); invalid definitions are disabled and logged.
5. Restore gauges, counters, and histograms from `metric_state`, including the `_created` baseline.
6. Replay the last 7 days of `event_observations` to rebuild in-memory window buckets.
7. Restore probe results from `probe_state`.
8. Start ingest and the pull/probe scheduler.
9. Start the 8080, 8081, and 9090 listeners.
10. Report ready only after recovery completes.

Recovery only reads the database. `/metrics` returns `503` until recovery finishes, so Prometheus never scrapes a half-restored state.

## 11.2 Write Path

```text
HTTP Request
     │
     ▼
auth / rate limit (8081)
     │
     ▼
JSON validation + event key
     │
     ▼
dedup check (unique index)
     │
     ▼
mapping → observations
     │
     ▼
transaction: journal + observations + metric_state
     │
     ▼
COMMIT
     │
     ▼
update in-memory state / window buckets
     │
     ▼
HTTP 200
```

- A single `asyncio.Lock` serializes write transactions, preserving order and consistency.
- Commit the database first, then update memory. If the memory update throws, mark `(metric_id, label_hash)` dirty and rebuild that series from the database immediately.
- If the commit succeeds but the response is lost, the retry hits deduplication and returns `duplicate` without double counting.
- Rate limiting runs before the transaction to avoid amplifying invalid writes.

## 11.3 Window Rebuild

```text
startup → read observations (observed_at >= now - 7d)
        → group by (metric_id, label_hash)
        → aggregate by bucket width → ordered buckets + running sum
        → register in Runtime
```

- Full rebuild happens only at startup; updates are incremental at runtime.
- Rebuild time is linear in observation count and well under a second for the target workload (hundreds to thousands of events per day).
- If observations exceed a threshold later (for example 500k), add a persisted bucket table as an optimization without changing interfaces.

## 11.4 Collector and /metrics

Instead of the global prometheus-client registry and dynamically created `Gauge` objects, implement a custom Collector:

- Iterate a snapshot of Runtime series and emit standard text format.
- Add and remove metrics without rebuilding a registry.
- Control `_created`, `_sum`, `_count`, and the `le` label.
- Emit in stable order for diffing and tests.

`/metrics` reads memory only and executes **no SQL**. Scrape duration is self-monitored.

## 11.5 Self-Metrics

| Metric | Type | Description |
|---|---|---|
| `metrics_hub_build_info` | gauge | Version and revision, always 1 |
| `metrics_hub_up` | gauge | Process liveness |
| `metrics_hub_ingest_total{receiver,result}` | counter | `accepted` / `duplicate` / `stale` / `rejected` |
| `metrics_hub_ingest_errors_total{receiver,code}` | counter | By error code |
| `metrics_hub_ingest_duration_seconds` | histogram | Ingestion processing time |
| `metrics_hub_last_event_timestamp_seconds{receiver,metric}` | gauge | Last successful event |
| `metrics_hub_series{metric}` | gauge | Series per metric |
| `metrics_hub_db_size_bytes` | gauge | Database file size |
| `metrics_hub_window_buckets{metric}` | gauge | Window bucket count |
| `metrics_hub_pull_last_success_timestamp_seconds{receiver}` | gauge | Last successful pull |
| `metrics_hub_backup_last_success_timestamp_seconds` | gauge | Last successful backup |
| `metrics_hub_backup_last_duration_seconds` | gauge | Backup duration |

These are exposed on 9090 with protected prefixes.

## 11.6 Failure Handling

| Failure | Behavior |
|---|---|
| Database write fails | Roll back, return 500, do not update memory, record the error |
| Memory update fails | Mark the series dirty and rebuild it from the database |
| Disk full | Stop accepting events (503); keep reads and `/metrics`; alert |
| Corrupted database | Refuse to start, preserve the file, restore from backup |
| Invalid metric definition | Disable that metric; others continue |
| Pull/probe target unreachable | Record the error and back off; other tasks unaffected |
| State update during scrape | Serve a snapshot; tolerate minor inconsistency; no global lock |

---

# 12. Management WebUI

## 12.1 Dashboard

- Total receivers and counts by source type.
- Active metrics and total series.
- Events received today, duplicates, and errors.
- Last event time.
- Runtime status, database size, last backup time.
- Last successful pull/probe and failing targets.

## 12.2 Receiver Management

- Create, edit, delete, enable, and disable.
- Type-specific forms: push (token), pull (URL, interval), probe (URL, expected status).
- Generate and rotate tokens; plaintext shown once. The list shows only the prefix, creation time, and last use.
- On rotation, show a ready-to-paste `Authorization: Bearer ...` and note that the old token remains valid during the grace period.
- Show ingestion URL and a `curl` example.
- Test send / pull now / probe now.
- View recent events and errors.

## 12.3 Metric Builder

Current v0.1.0 implements:

- Name, help, type, aggregation (gauge: instant/windowed; counter/histogram: cumulative), window, buckets.
- Mapping JSON editor: `event_id`, `timestamp`, `each`, `labels[]`, `value`, `transform`, `value_map`.
- Sample-payload preview: label sets, observation values, Prometheus output, without writing.

Form and JSON modes are implemented; candidate-path extraction and a visual label editor are still pending.

## 12.4 Series Explorer

Because the hub owns state, the UI can show:

- Current series grouped by metric.
- Labels, current value, and last event time per series.
- Current window value for windowed metrics.
- Series cardinality and truncation status.
- Filtering by label and sorting by last update.

This is the most useful troubleshooting page and outranks any chart page in priority.

## 12.5 Event Viewer

- Filter by receiver, time range, and status.
- Show raw payload (within 24 hours), mapping result, and observation count.
- Show dedup decisions and response codes.
- "Replay as preview" using a stored event.

## 12.6 Settings

- Read-only view of retention, rate limits, probe concurrency, and backup schedule (change via values.yaml and restart).
- Database status, migration version, build version.
- Backup status and a "Back up now" button (`GET/POST /api/v1/backup`).
- Audit query (`GET /api/v1/audit`), retained for 180 days; records path, status, client address and actor header only.

---

# 13. API

## 13.1 Management API (8080)

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/receivers` | List, filter by `source_type` / `enabled`; response `{receivers: []}` |
| POST | `/api/v1/receivers` | Create; push type returns a one-time plaintext token |
| GET | `/api/v1/receivers/{id}` | Detail |
| PATCH | `/api/v1/receivers/{id}` | Update name, description, enabled |
| DELETE | `/api/v1/receivers/{id}` | Delete (also removes metrics and state) |
| POST | `/api/v1/receivers/{id}/rotate-token` | Rotate token; `grace_seconds` defaults to 86400 |
| POST | `/api/v1/receivers/{id}/test` | Test mapping with a sample payload |
| POST | `/api/v1/receivers/{id}/pull` | Pull once; returns observation/accepted counts |
| POST | `/api/v1/receivers/{id}/probe` | Probe once; returns `last_error` |
| GET | `/api/v1/metrics` | List, filter by `receiver_id`; response `{metrics: []}` |
| POST | `/api/v1/receivers/{receiver_id}/metrics` | Create a metric under a receiver |
| GET | `/api/v1/metrics/{id}` | Detail |
| PATCH | `/api/v1/metrics/{id}` | Update (increments version; type/aggregation/window immutable) |
| DELETE | `/api/v1/metrics/{id}` | Delete |
| POST | `/api/v1/metrics/preview` | Mapping preview, no persistence |
| GET | `/api/v1/query` | Current series query; `metric`, `labels`, `start`, `end` |
| GET | `/api/v1/events` | Event query; `receiver_id`, `status`, `limit` |
| POST | `/api/v1/events/{id}/preview` | Replay a stored payload through the mapping without writing |
| GET | `/api/v1/audit` | Admin audit records; `limit` (1–500) |
| GET | `/api/v1/status` | Runtime status, counts, source summary |
| GET | `/api/v1/backup` | Backup schedule and last result |
| POST | `/api/v1/backup` | Run one `VACUUM INTO` backup now |
| POST | `/api/v1/rebuild` | Start a rebuild job |
| GET | `/api/v1/rebuild/{job_id}` | Rebuild job status |
| GET | `/healthz` | Health check (all three listeners) |

List responses do not use a shared `items` key: receivers use `receivers`, metrics use `metrics`, events use `events`, audit uses `audit`. `/api/v1/errors`, `/api/v1/series` and pagination are not implemented yet.

## 13.2 Ingestion API (8081)

```text
POST /ingest/{slug}
Authorization: Bearer <TOKEN>
Content-Type: application/json
```

Response:

```json
{"status":"accepted","event_key":"gitea-job-12345-completed-success","observations":2,"duplicate":false}
```

## 13.3 Metrics Endpoint (9090)

```text
GET /metrics      Prometheus text format
GET /healthz      Liveness
```

9090 exposes no management API and no interactive documentation, and accepts GET only.

## 13.4 Error Format

All errors share one shape:

```json
{
  "error": {
    "code": "mapping_failed",
    "message": "label 'runner' path $.workflow_job.runner_name is empty",
    "details": [{"path": "$.workflow_job.runner_name", "reason": "empty"}]
  }
}
```

- No stack traces, SQL, or file paths.
- Error codes are stable so the frontend can branch on them.

## 13.5 Compatibility

- Path prefix `/api/v1`; breaking changes bump the major version.
- Metrics use the Prometheus text format; no private protocol.
- The management API has no application-layer authentication by default; setting `MH_ADMIN_TOKEN` requires `Authorization: Bearer`. See §14 for the security boundary.

---

# 14. Security

## 14.1 Threat Model and Boundaries

| Asset | Risk | Control |
|---|---|---|
| Configuration and metrics | Tampering, deletion | NetworkPolicy on the management port; audit log |
| Receiver tokens | Leakage | Hash only; log redaction; rotation |
| Event payloads | Business data exposure | Cleared after 24h; never logged in full |
| Outbound requests | SSRF | Target validation, address denylist, no redirects |
| Metrics endpoint | Information exposure | Prometheus sources only |

**The real management authorization boundary is Kubernetes RBAC**: anyone who can `pods/portforward` is effectively an administrator. The platform adds no login because an application-level login cannot improve that boundary and only adds operational overhead.

Note the actual port-forward path: the kubelet opens the connection, so the Pod sees the node as the source rather than the workstation. Under default-deny, either allow the node CIDR or accept that port-forward is blocked. This is another reason NetworkPolicy cannot replace management authorization.

## 14.2 Compensating Controls

1. Management and ingestion use separate ports, so data-source workloads cannot reach the management API.
2. NetworkPolicy defaults to deny and allows only the necessary source per port.
3. Every management write appends an audit record.
4. Interactive and OpenAPI docs are disabled in production.
5. Request body, field length, and series count have hard limits.
6. 9090 is read-only and exposes no management routes.

## 14.3 Inbound

- `/ingest`: Bearer token with constant-time comparison; per-receiver rate limit (default 60/min, burst 120).
- Body limit 1 MiB; JSON depth 32; array length limit 1000.
- Reject non-JSON content types.
- Management API: no application auth by default; `MH_ADMIN_TOKEN` enables Bearer auth. Network isolation and RBAC remain the primary boundary.
- All listeners bind `0.0.0.0`; isolation is enforced by NetworkPolicy. No Unix socket or sidecar.

## 14.4 Outbound (pull / probe)

See §5.5. In addition:

- Custom headers, cookies, and credentials are not configurable.
- The Kubernetes API server address (`kubernetes.default.svc`) is not allowed.
- Resolved IPs must fall within allowed ranges and are re-checked before every request.
- Failures return a summary externally; details stay in local logs.

## 14.5 Logging and Data

- Never log tokens, Authorization headers, or full payloads.
- Error logs include receiver, event key, error code, and a truncated field path.
- Audit logs are kept for 180 days.
- The database file is mode `0600`, readable only by the runtime user.
- Backups use the same permissions and contain only token hashes.

---

# 15. Resources and Performance

## 15.1 Budget

| Resource | Request | Limit |
|---|---:|---:|
| CPU | 100m | 1 |
| Memory | 256Mi | 1Gi |
| Storage | 1Gi PVC | — |

The frontend is static at runtime. These are the Helm Chart defaults, not measured guarantees; the memory limit is sized for 50k series.

## 15.2 Target Capacity

For "small numbers of job, runner, and service health events":

- Push: peak 10 events/second, far lower in normal operation.
- Pull: up to 20 targets, interval ≥ 15 seconds.
- Probe: up to 50 targets, interval ≥ 15 seconds.
- Series: ≤ 50k.
- Event journal: ≤ 100k rows (7-day retention).

Beyond this, evaluate SQLite write throughput and observation growth before adding batching or external storage.

Measured on 2026-12-08 (Windows dev machine, one process, `scripts/load_test.py`):
10,000 series across 2 metrics with concurrency 16 took 38.4 s to ingest (about
260 events/s; p50/p95/p99 = 58/119/142 ms); `/metrics` scraped in 18 ms and
528 KB. This is a regression observation, not a production SLA; re-measure on
the real node after deployment.

## 15.3 Optimizations

- One process and one write lock minimize contention and context switching.
- SQLite WAL separates reads from writes.
- In-memory state and buckets keep scrapes off the database.
- Observations are time-indexed and cleaned in batches.
- Cardinality and payload size are bounded.
- No full scans on the request path.

---

# 16. Deployment and Recovery

## 16.1 Helm Chart

```text
deploy/helm/metrics-hub/
├── Chart.yaml
├── values.yaml
├── values.schema.json
└── templates/
    ├── deployment.yaml
    ├── service.yaml
    ├── service-exporter.yaml
    ├── pvc.yaml
    ├── configmap.yaml
    ├── secret.yaml
    ├── serviceaccount.yaml
    ├── networkpolicy.yaml
    ├── servicemonitor.yaml
    └── _helpers.tpl
```

Key values (`deploy/helm/metrics-hub/values.yaml`):

```yaml
replicaCount: 1
image:
  repository: registry.example.com/merlin/metrics-hub
  tag: ""                      # Chart.appVersion by default; use immutable tags
service:
  hubPort: 8080
  ingestPort: 8081
  metricsPort: 9090
persistence:
  enabled: true
  size: 1Gi
  storageClass: ""             # empty means the cluster default
  accessMode: ReadWriteOnce
ingress:
  enabled: false               # expose hub only; keep ingest cluster-internal
serviceMonitor:
  enabled: false               # requires Prometheus Operator CRDs
networkPolicy:
  enabled: false               # narrow to the Git server / monitoring namespaces
```

- The Deployment is fixed to `strategy: Recreate` with a `ReadWriteOnce` PVC;
  multiple replicas are not supported.
- The image is built from the repository-root `Dockerfile`: a Node stage produces
  `frontend/out`, the Python stage runs `pip install .`, copies the static files
  to `app/web`, and starts `python -m app.main`.
- The management API has no application-level auth by default; set
  `hub.adminToken` or `hub.existingAdminSecret` to require Bearer auth when the
  hub is reachable from an untrusted network.
- Receiver tokens live in SQLite, not in Helm values. Only the Git server should
  reach the ingest port.
- Backups are an optional in-process daily job (`backup.enabled`), also triggerable
  from the UI/API; `deploy/README.md` documents the `VACUUM INTO` procedure on the PVC.

No Kubernetes Operator is required in v1.

## 16.2 Backup and Restore

v1 ships an optional in-process daily backup. With `backup.enabled=true`, the
process runs a SQLite online backup (`VACUUM INTO`) into `backups/` on the PVC at
local time `backup.hour` (default 03:00); the settings page or
`POST /api/v1/backup` can trigger one manually. It is off by default because
backups share the volume with the main database.

- The filename includes the date and schema version: `metrics-hub-20261208-v1.sqlite`.
- Keep the last `backup.retention` files (default 7).
- Run `PRAGMA integrity_check` after each backup; on failure keep the main database,
  record the error and expose it through `/api/v1/backup` and
  `metrics_hub_backup_last_success_timestamp_seconds`.
- Backups share the volume with the main database, so size it for 7 copies; use a separate backup PVC or object storage when the database grows quickly.
- Do not use a CronJob mounting the same RWO volume: Longhorn cannot attach it across nodes and it competes with the running Pod.
- For off-site copies, pull from the PVC with an external job or sync to object storage.

Restore:

1. Scale to zero.
2. Back up the current database file.
3. Replace the main database file, removing any remaining `-wal` and `-shm` files.
4. Start the Pod and wait for migration and recovery.
5. Verify counters and window values via `/metrics`.

## 16.3 Restart Recovery

See §11.1. Acceptance points:

- Counter values do not move backwards (unless restored from an old backup).
- Gauges keep their last event timestamp so stale events cannot overwrite newer state.
- Histogram buckets, sum, and count are fully restored.
- Window values match pre-restart values within one bucket width.
- Deduplication works, so redelivered events do not double count.

## 16.4 Versioning and Rollback

- Startup runs Alembic `upgrade head`; a database created by the older `create_all` path is checked for completeness and stamped at head without losing data. Back up before upgrading.
- Migrations must be backward compatible with one previous version to allow rollback.
- Backup filenames include the schema version; never restore a newer backup into an older binary.
- Images use immutable tags (for example a git sha), never `latest`.

## 16.5 Onboarding and Grafana Examples

- [`deploy/examples/README.md`](../deploy/examples/README.md): Gitea webhook, pull,
  probe, and Prometheus scrape examples.
- [`deploy/examples/grafana-dashboard.json`](../deploy/examples/grafana-dashboard.json):
  a ready-to-import Grafana dashboard.

---

# 17. Development Roadmap

v1 covers Phases 1–6. Each phase leaves the system runnable; there is no big-bang integration at the end.

## Phase 1: Core Path

- [x] Single-process skeleton with three listeners.
- [x] SQLite schema (Alembic migration at startup; legacy databases auto-stamped).
- [x] Receiver CRUD (push/pull/probe).
- [x] Metric definition CRUD.
- [x] JSONPath mapping and validation.
- [x] Gauge + counter.
- [x] Custom Collector and `/metrics`.
- [x] Bearer token auth.

Acceptance: create a receiver, send JSON, and see correct metrics from `curl :9090/metrics`.

## Phase 2: Reliability and State

- [x] Event keys and deduplication (unique index).
- [x] `event_journal` + `event_observations`.
- [x] `metric_state` persistence and startup recovery.
- [x] Ordering and stale events.
- [x] Retention and cleanup.
- [x] `ingest_errors`; [x] audit records (`admin_audit` + `GET /api/v1/audit`).

Acceptance: duplicates do not double count; counters and state survive a restart; out-of-order events do not overwrite newer values.

## Phase 3: Windows and Histograms

- [x] Histogram (buckets, sum, count, `_created`).
- [x] 1h / 24h / 7d windows.
- [x] Window rebuild from observations at startup.
- [x] Last-event-timestamp metrics.
- [x] Cardinality limits and truncation.

Acceptance: window values survive restarts and agree with `increase(counter[7d])` within tolerance.

## Phase 4: pull and probe

- [x] Pull scheduler with backoff.
- [x] Probe scheduler and `probe_*` metrics.
- [x] `probe_state` persistence.
- [x] SSRF validation and outbound limits.
- [x] Self-metrics (`metrics_hub_*`).

Acceptance: one pull target and one probe target produce stable metrics; an invalid target is rejected on save.

## Phase 5: WebUI

- [x] Static export served by FastAPI.
- [x] Dashboard.
- [x] Receiver management for all three types.
- [x] Metric Builder and mapping editor.
- [x] Series Explorer.
- [x] Event Viewer; [x] replay a historical event as preview (stored payload valid for 24 hours).

Acceptance: a new receiver, mapping, and metric can be configured entirely through the UI.

## Phase 6: Deployment and Docs

- [x] Helm chart (Recreate, PVC, three ports).
- [x] NetworkPolicy and ServiceMonitor (off by default, opt in).
- [x] In-process backup and restore procedure.
- [x] Gitea webhook, pull, and probe examples (`deploy/examples/README.md`).
- [x] Grafana dashboard example (`deploy/examples/grafana-dashboard.json`).
- [x] Deployment and operations documentation.

Acceptance: deploy to RKE2, ingest real Gitea jobs, and monitor at least one probe target.

## Phase 7 (Later)

- Distributed aggregation layer.
- Custom windows.
- OpenTelemetry metrics ingestion.
- More transforms and receiver templates.

---

# 18. Future Evolution: Distribution

The single-node release does not do distribution. Scaling adds an **aggregation layer** instead of turning the hub into a multi-writer:

```text
Prometheus ──▶ Gateway / Aggregator ──▶ Hub instance A (shards 0..N)
                                     ├─▶ Hub instance B (shards N..M)
                                     └─▶ ...
```

Constraints and preparation:

- Shard by `receiver_id`; a receiver's metrics live on exactly one instance.
- `/metrics` must be composable: each instance exposes only its own series and the aggregator merges by label.
- The aggregator preserves the single fixed scrape target, so Prometheus configuration still changes only once.
- State storage moves to a shared store, or each instance keeps SQLite with global routing.
- Deduplication needs cross-instance consistency through shared storage or sticky routing.
- Observation storage and window rebuild logic remain, only the data source changes.

v1 must therefore reserve:

1. A `StateStore` interface (apply observation, read snapshot, list series).
2. `receiver_id` on every state table.
3. A custom Collector (not the global registry).
4. Window rebuild and query interfaces that do not depend on local file paths.

---

# 19. Final Architecture Decisions

| Category | Decision |
|---|---|
| Product | Stateful, configurable Prometheus metrics ingestion layer |
| Process model | Single process, three listeners (8080 / 8081 / 9090) |
| Frontend | Next.js static export served by FastAPI |
| Backend | FastAPI + Uvicorn |
| Database | SQLite (WAL) |
| Deployment | Kubernetes / Helm, single replica, Recreate |
| Management access | `kubectl port-forward` |
| Management auth | No application login by default; optional `MH_ADMIN_TOKEN` Bearer; boundary is RBAC + NetworkPolicy |
| Source types | push / pull / probe |
| Ingestion | `POST /ingest/{slug}` with Bearer token |
| Token rotation | Incident response only; no scheduled rotation; 24h grace by default |
| pull / probe | Cluster-internal, unauthenticated endpoints only |
| Metric types | Gauge / Counter / Histogram |
| Aggregation modes | Instant / Cumulative / Windowed |
| Windows | 1h / 24h / 7d |
| Window storage | In-memory buckets rebuilt from observations (no window table) |
| Idempotency | Unique `(receiver_id, event_key)`, retained 7 days |
| Metrics endpoint | Fixed `:9090/metrics` |
| Prometheus | One fixed scrape job |
| Grafana | PromQL queries |
| Network exposure | ClusterIP, no Ingress |
| External dependencies | No PostgreSQL, Redis, or message queue |
| Backup | In-process daily backup to the PVC, keep 7 |
| License | Apache-2.0 |

---

# 20. Project Philosophy

**Configure once, ingest anywhere, keep the state, expose to Prometheus.**

Merlin Metrics Hub does not try to replace the monitoring ecosystem. It fills the gap between application data and Prometheus metrics, and acts as the authoritative holder of that state so the WebUI, Grafana, and alerting all consume the same facts.
