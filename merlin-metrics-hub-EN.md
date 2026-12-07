# Merlin Metrics Hub

## Technical Architecture and System Design

| Property | Value |
|---|---|
| Project | Merlin Metrics Hub |
| Version | v0.1.0 |
| Category | Dynamic Prometheus Metrics Exporter |
| Deployment | Kubernetes / RKE2 |
| Frontend | Next.js |
| Backend | FastAPI |
| Database | SQLite |
| License | Apache-2.0 (Proposed) |

**Design Principles:** Lightweight · Dynamic · Self-hosted · Prometheus Native

---

# 1. Project Overview

## 1.1 Background

In self-hosted infrastructure and application development environments, various services generate data that can provide valuable monitoring insights.

Examples include:

- Gitea Actions workflow and job execution status.
- Gitea Runner availability and workload status.
- Application deployment success rates and execution duration.
- Automation script execution counts and failure statistics.
- Business metrics from self-developed applications.

However, many of these services do not expose native Prometheus metrics interfaces. Their data is usually delivered through Webhooks, HTTP APIs, or other application-specific protocols.

Traditional solutions often require developing and maintaining a dedicated Exporter for each data source, increasing implementation and maintenance costs.

Merlin Metrics Hub aims to solve this problem through a configurable, visual interface.

## 1.2 Project Goals

Build a lightweight and dynamically configurable Prometheus Metrics Exporter.

Users can create data receivers through the WebUI and define:

- JSON data structures.
- Field-to-metric mappings.
- Metric types.
- Label definitions.
- Aggregation rules.
- Time-window configurations.

The platform automatically handles:

1. Creating independent data ingestion endpoints.
2. Receiving and validating external JSON payloads.
3. Transforming incoming data according to configured mappings.
4. Performing accumulation, state updates, and time-window aggregation.
5. Registering metrics for Prometheus.
6. Exposing metrics through a fixed `/metrics` endpoint.

Adding new receivers or metrics does not require modifying Prometheus configuration or restarting the platform.

## 1.3 Non-Goals

The initial release does not aim to:

- Replace Prometheus as a time-series database.
- Replace Grafana as a visualization platform.
- Provide general-purpose log storage and search.
- Fully replace OpenTelemetry Collector.
- Support distributed multi-instance metric synchronization.
- Implement a complex data pipeline orchestration system.

---

# 2. Overall Architecture

## 2.1 System Architecture

```text
                 Management Plane
        ┌────────────────────────────┐
        │          Next.js           │
        │          WebUI             │
        └─────────────┬──────────────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │        FastAPI API         │
        │                            │
        │  Receiver Management       │
        │  Metric Schema Management  │
        │  Mapping Configuration     │
        │  Token Management          │
        └─────────────┬──────────────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │          SQLite            │
        │                            │
        │  Configuration             │
        │  Receiver Definitions      │
        │  Metric Definitions        │
        │  Persistent Aggregates     │
        │  Event Journal             │
        └────────────────────────────┘

                    Data Plane

 Gitea ─────────┐
 Runners ───────┤
 Applications ──┼── HTTP POST
 Scripts ───────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │      Metrics Receiver      │
        │                            │
        │ Authentication             │
        │ Validation                 │
        │ Deduplication              │
        └─────────────┬──────────────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │       Data Processor       │
        │                            │
        │ JSON Mapping               │
        │ Type Conversion            │
        │ Aggregation                │
        │ Window Calculation         │
        └─────────────┬──────────────┘
                      │
                      ▼
        ┌────────────────────────────┐
        │       Metric Runtime       │
        │                            │
        │ Dynamic Registry           │
        │ In-memory Metric State     │
        │ State Recovery             │
        └─────────────┬──────────────┘
                      │
                      ▼
                 GET /metrics
                      │
                      ▼
                  Prometheus
                      │
                      ▼
                    Grafana
```

## 2.2 Core Architectural Principles

### Fixed Prometheus Scrape Endpoint

All dynamically created metrics share a single endpoint:

```text
http://metrics-hub.monitoring.svc.cluster.local:9090/metrics
```

Prometheus only needs one Scrape Job configuration.

Adding receivers, metrics, or JSON mappings does not require changes to Prometheus configuration.

### Separation of Management Plane and Data Plane

The Management Plane handles configuration and administration.

The Data Plane handles data ingestion, transformation, aggregation, and metric exposure.

The management interface remains internal and is accessed through Kubernetes port-forwarding. The data plane is exposed through an internal Kubernetes ClusterIP Service.

---

# 3. Kubernetes Deployment Architecture

## 3.1 Network Architecture

The platform does not require:

- Ingress.
- NodePort.
- LoadBalancer.
- Public IP.
- Public DNS.

Two Kubernetes Services are used:

| Service | Port | Purpose | Access |
|---|---:|---|---|
| `metrics-hub` | 8080 | WebUI, Management API, Data Ingestion | Cluster internal |
| `metrics-hub-exporter` | 9090 | Prometheus Metrics | Cluster internal |

The WebUI is accessed through local port-forwarding:

```bash
kubectl -n monitoring port-forward \
  svc/metrics-hub 8080:8080
```

Open the following URL:

```text
http://localhost:8080
```

Data ingestion endpoint:

```text
http://metrics-hub.monitoring.svc.cluster.local:8080/ingest/{receiver_id}
```

Prometheus scrape endpoint:

```text
metrics-hub-exporter.monitoring.svc.cluster.local:9090
```

## 3.2 Gitea Webhook Integration

Gitea can directly access Kubernetes internal Service DNS.

For example:

```text
http://metrics-hub.monitoring.svc.cluster.local:8080/ingest/gitea-actions
```

No public DNS, Ingress, or public IP is required.

Requirements:

- The Gitea Pod must be able to access the target Service.
- NetworkPolicies must not block the connection.
- Gitea Webhook SSRF protection must permit the specified internal destination.
- The receiver must validate API tokens or signatures.
- Global SSRF protection should not be disabled.

## 3.3 Prometheus Configuration

Only one scrape configuration is required:

```yaml
scrape_configs:
  - job_name: metrics-hub
    scrape_interval: 15s
    static_configs:
      - targets:
          - metrics-hub-exporter.monitoring.svc.cluster.local:9090
```

It is recommended to configure this through the existing Prometheus Helm Chart using `additionalScrapeConfigs`.

New metrics do not require additional Scrape Jobs.

An InitContainer is not necessary in the initial release. It can be considered later if automatic scrape configuration generation becomes necessary.

## 3.4 Persistent Storage

SQLite data is stored on a Longhorn PVC.

Initial recommendations:

| Property | Value |
|---|---|
| PVC Size | 1Gi |
| StorageClass | Existing SSD StorageClass |
| Access Mode | ReadWriteOnce |
| SQLite Mode | WAL |
| Runtime | Single replica |
| Backup | Periodic SQLite online backup |

A 1Gi volume should be sufficient as an initial allocation for a small deployment.

---

# 4. Technology Stack

| Component | Technology | Purpose |
|---|---|---|
| WebUI | Next.js | Management interface |
| Backend | FastAPI | Management API and data ingestion |
| Database | SQLite | Configuration and persistent state |
| ORM | SQLAlchemy | Database models |
| Migration | Alembic | Schema migration |
| Metrics | prometheus-client | Prometheus metric registration and exposition |
| JSON Mapping | JSONPath | Field mapping |
| Frontend UI | Tailwind CSS + shadcn/ui | UI components |
| Deployment | Helm | Kubernetes deployment |
| Monitoring | Prometheus | Metric scraping |
| Visualization | Grafana | Dashboard and visualization |

## 4.1 SQLite Configuration

Use SQLite WAL mode:

```sql
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
```

Database connection recommendations:

- Use a single logical write queue.
- Execute write operations within transactions.
- Batch high-frequency writes.
- Allow concurrent read operations.
- Avoid complex database queries during Prometheus scrapes.

SQLite eliminates the need for PostgreSQL, Redis, or other external dependencies in the initial architecture.

## 4.2 Runtime Deployment Model

The first release uses a single-replica architecture:

```yaml
replicaCount: 1
```

Reasons:

1. SQLite is not suitable for concurrent writes from multiple Pods sharing the same database.
2. In-memory metric state is managed by a single Runtime.
3. Distributed synchronization is unnecessary.
4. Event ordering and deduplication are easier to guarantee.
5. Resource consumption remains low.

If horizontal scaling becomes necessary, independent state storage or metric partitioning can be considered in future versions.

---

# 5. Core Features

## 5.1 Receiver Management

Each Receiver represents an independent data ingestion endpoint.

Users can create, update, enable, disable, and delete Receivers through the WebUI.

Receiver properties:

| Field | Description |
|---|---|
| id | Unique identifier |
| name | Receiver name |
| description | Description |
| path | Ingestion endpoint |
| auth_type | Authentication type |
| token_hash | Hashed API token |
| content_type | Expected data format |
| enabled | Whether the receiver is enabled |
| created_at | Creation timestamp |
| updated_at | Last update timestamp |

Example:

```text
Receiver: Gitea Actions
Endpoint: /ingest/gitea-actions
Method: POST
Content-Type: application/json
Authentication: Bearer Token
```

Each Receiver has its own API token.

## 5.2 JSON Mapping

JSON Mapping is the core functionality of the platform.

Users can map JSON fields to Prometheus metric values and labels.

Example input:

```json
{
  "repository": "myproject",
  "workflow": "build",
  "branch": "main",
  "status": "success",
  "duration": 126.5
}
```

Mapping configuration:

| JSON Path | Target Field | Type |
|---|---|---|
| `$.repository` | repository | Label |
| `$.workflow` | workflow | Label |
| `$.branch` | branch | Label |
| `$.status` | status | Enum |
| `$.duration` | duration_seconds | Value |

Supported field types:

- Value: Numeric metric value.
- Label: Prometheus label.
- Enum: Enumerated state.
- Timestamp: Event timestamp.
- Boolean: Boolean-to-numeric conversion.

The first release should support common JSONPath expressions rather than introducing an unnecessarily complex expression engine.

## 5.3 Metric Definitions

Each Metric Definition consists of:

| Field | Description |
|---|---|
| name | Prometheus metric name |
| help | Metric description |
| type | Gauge / Counter / Histogram |
| unit | Measurement unit |
| value_mapping | Numeric value mapping |
| labels | Label definitions |
| aggregation | Aggregation rules |
| enabled | Whether the metric is enabled |

Three core metric types are supported.

### Gauge

Represents a value that can increase, decrease, or be overwritten.

Example:

```prometheus
gitea_runner_busy{runner="runner-01"} 1
```

### Counter

Represents a monotonically increasing cumulative value.

Example:

```prometheus
gitea_jobs_total{status="success"} 128
```

### Histogram

Tracks the distribution of numeric observations.

Example:

```prometheus
gitea_job_duration_seconds_bucket{le="60"} 12
gitea_job_duration_seconds_bucket{le="120"} 28
gitea_job_duration_seconds_bucket{le="+Inf"} 35
```

Histogram buckets can be configured by users or generated from predefined defaults.

Summary is excluded from the initial release to avoid unnecessary complexity.

---

# 6. Data Aggregation Modes

The platform provides three aggregation modes.

## 6.1 Instant: Current State

Every incoming event overwrites the corresponding metric value.

Typical use cases:

- Current Runner busy status.
- Number of online devices.
- Number of currently running Jobs.
- Service availability state.

Example input:

```json
{
  "runner": "runner-01",
  "busy": 1
}
```

Output:

```prometheus
gitea_runner_busy{runner="runner-01"} 1
```

For the same label combination, subsequent events replace the previous value.

## 6.2 Cumulative: Continuous Aggregation

Each valid event increments a counter or updates a distribution.

Typical use cases:

- Total Job executions.
- Successful and failed execution counts.
- Deployment counts.
- Error occurrence counts.
- Job execution duration distributions.

Example input:

```json
{
  "status": "success"
}
```

Output:

```prometheus
gitea_jobs_total{status="success"} 128
```

Counters must remain monotonically increasing.

If a data source can deliver the same event multiple times, event IDs or idempotency keys must be used to prevent duplicate aggregation.

## 6.3 Windowed: Time-Window Aggregation

Events are aggregated within a specified time range.

Typical use cases:

- Job executions in the last 24 hours.
- Deployments in the last 7 days.
- Failed Jobs in the last 7 days.
- Error occurrences in the last hour.

Example:

```prometheus
gitea_jobs_last_7d{status="success"} 82
```

Unlike Counters, time-window metrics can increase or decrease.

The platform should retain event timestamps and calculate statistics based on event time rather than relying exclusively on ingestion time.

Time-bucket pre-aggregation should be used instead of scanning the entire event history for every query.

Initial supported windows:

- 1 minute.
- 5 minutes.
- 15 minutes.
- 1 hour.
- 24 hours.
- 7 days.
- Custom duration.

---

# 7. Event Ordering and Idempotency

Correct event processing is essential for reliable metrics.

## 7.1 Duplicate Event Handling

Webhooks may be delivered multiple times because of network failures or retries.

The platform should support:

```json
{
  "event_id": "gitea-run-12345",
  "timestamp": 1796550000,
  "status": "completed"
}
```

Events are identified by:

- receiver_id
- event_id

The event ID must be unique within its Receiver.

A database uniqueness constraint should prevent duplicate event insertion.

Duplicate events must not increment Counters or Windowed statistics again.

## 7.2 Out-of-Order Event Handling

Consider the following Runner state updates:

```text
10:00:00 busy = 1
10:00:05 busy = 0
10:00:03 busy = 1
```

The third event arrives last but represents an earlier state.

It must not overwrite the newer state.

Each state-based metric should retain:

- Current value.
- Last event timestamp.
- Last event version or sequence number.

Update logic:

```text
if incoming_timestamp > current_timestamp:
    update_state()
else:
    ignore_stale_event()
```

If the source provides a monotonically increasing version or sequence number, it should take precedence over timestamps.

For sources without reliable timestamps, ingestion order should be used explicitly as the ordering strategy.

## 7.3 HTTP Response Codes

Recommended response behavior:

| Status | Meaning |
|---|---|
| 2xx | Successfully accepted and committed |
| 400 | Invalid JSON or malformed payload |
| 401 | Invalid API token |
| 404 | Receiver not found |
| 409 | Idempotency conflict with different content |
| 422 | Mapping or validation failure |
| 429 | Request rate limit exceeded |
| 500 | Internal server error |

Successfully processed duplicate events may return HTTP 200 with a duplicate status in the response body.

---

# 8. SQLite Data Model

The first release should include the following tables.

## 8.1 receivers

Stores receiver definitions.

```text
receivers
├── id
├── name
├── description
├── path
├── auth_type
├── token_hash
├── content_type
├── enabled
├── created_at
└── updated_at
```

## 8.2 metric_definitions

Stores metric definitions.

```text
metric_definitions
├── id
├── receiver_id
├── name
├── help
├── type
├── unit
├── mapping_config
├── aggregation_config
├── enabled
├── version
├── created_at
└── updated_at
```

`mapping_config` and `aggregation_config` use JSON serialization.

## 8.3 event_journal

Stores events required for state recovery and time-window calculations.

```text
event_journal
├── id
├── receiver_id
├── event_id
├── event_timestamp
├── received_at
├── payload
├── processed
└── created_at
```

Recommended uniqueness constraint:

```sql
CREATE UNIQUE INDEX idx_event_dedup
ON event_journal(receiver_id, event_id);
```

## 8.4 metric_state

Stores recoverable metric states.

```text
metric_state
├── id
├── metric_id
├── label_hash
├── label_values
├── current_value
├── last_event_timestamp
├── updated_at
└── version
```

## 8.5 metric_windows

Stores time-window aggregation buckets.

```text
metric_windows
├── id
├── metric_id
├── label_hash
├── window_start
├── bucket_value
├── updated_at
└── version
```

Time-bucket aggregation supports sliding-window calculations.

---

# 9. Runtime Architecture

## 9.1 Dynamic Registry

The platform needs a dynamically configurable Metric Registry driven by database definitions.

Startup sequence:

1. Load all enabled Receivers.
2. Load Metric Definitions.
3. Initialize Prometheus Collectors.
4. Restore Metric State from SQLite.
5. Restore time-window aggregation state.
6. Start HTTP ingestion services.
7. Start the `/metrics` exporter.

When metric configurations change, the Runtime updates the registry dynamically.

Adding a metric must not require restarting the Pod.

## 9.2 Metric Update Pipeline

```text
HTTP Request
     |
     v
Authentication
     |
     v
JSON Validation
     |
     v
Idempotency Check
     |
     v
JSON Mapping
     |
     v
Aggregation
     |
     v
SQLite Transaction
     |
     v
Update Runtime State
     |
     v
HTTP 200
```

Database transactions should be committed before updating in-memory metric state.

This ensures that a successful HTTP response indicates that the event has been durably accepted.

## 9.3 Prometheus Scraping

The `/metrics` endpoint should read directly from in-memory Runtime state.

Complex SQL queries must not be executed during each Prometheus scrape.

This approach:

- Reduces SQLite read pressure.
- Minimizes scrape latency.
- Provides consistent metric exposition.
- Prevents Prometheus scraping from affecting ingestion performance.

---

# 10. Management WebUI

## 10.1 Dashboard

The Dashboard should display:

- Total number of Receivers.
- Number of active Receivers.
- Total registered Metrics.
- Number of events received today.
- Recent ingestion errors.
- Last received timestamp.
- Runtime status.
- SQLite database status.

## 10.2 Receiver Management

Supported operations:

- Create Receiver.
- Edit Receiver.
- Delete Receiver.
- Enable and disable Receiver.
- Generate and rotate API tokens.
- View ingestion endpoint.
- View ingestion records.
- Test payload submission.

## 10.3 Metric Builder

The visual metric configuration interface should support:

- Metric Name.
- Help.
- Metric Type.
- JSON Path.
- Label Mapping.
- Unit.
- Aggregation Mode.
- Window Duration.
- Histogram Buckets.

Both form-based configuration and JSON-based configuration should be supported.

Basic users can configure metrics through forms, while advanced users can edit JSON configuration directly.

## 10.4 Data Preview

Before saving a configuration, users can submit test JSON payloads.

The platform should display:

1. JSON parsing results.
2. Field mapping results.
3. Generated metric names.
4. Label combinations.
5. Expected Prometheus exposition output.

This significantly reduces configuration errors.

---

# 11. API Design

## 11.1 Management API

```text
GET    /api/v1/receivers
POST   /api/v1/receivers
GET    /api/v1/receivers/{id}
PUT    /api/v1/receivers/{id}
DELETE /api/v1/receivers/{id}

POST   /api/v1/receivers/{id}/rotate-token
POST   /api/v1/receivers/{id}/test

GET    /api/v1/metrics
POST   /api/v1/metrics
PUT    /api/v1/metrics/{id}
DELETE /api/v1/metrics/{id}

GET    /api/v1/events
GET    /api/v1/runtime/status
GET    /api/v1/health
```

## 11.2 Data Ingestion API

```text
POST /ingest/{receiver_id}
```

Authentication:

```http
Authorization: Bearer <TOKEN>
Content-Type: application/json
```

## 11.3 Prometheus API

```text
GET /metrics
```

The endpoint uses the standard Prometheus text exposition format.

A custom PromQL API is not required in the first release.

---

# 12. Security Design

Although the platform is not publicly exposed, basic security controls are still necessary.

1. Each Receiver has an independent API token.
2. Only token hashes are stored in SQLite.
3. WebUI access is provided through port-forwarding.
4. Management API access is restricted to administrators.
5. Data ingestion is restricted to authorized cluster workloads.
6. Kubernetes NetworkPolicies control access.
7. Request body size is limited.
8. Request rates are limited per Receiver.
9. Label counts and label value lengths are restricted.
10. Arbitrary user input cannot directly become a Metric Name.
11. High-cardinality labels are prohibited or restricted.
12. Sensitive tokens and authentication headers are never logged.

Port-forwarding is an access mechanism, not a complete authentication system.

---

# 13. Resource and Performance Design

The first release prioritizes minimal resource consumption.

Initial resource budget:

| Resource | Request | Limit |
|---|---:|---:|
| CPU | 50m | 500m |
| Memory | 64Mi | 256Mi |
| Storage | 1Gi PVC | — |

These values are initial resource targets, not measured performance guarantees.

Optimization strategies:

- Single-process Runtime.
- SQLite WAL.
- In-memory metric state.
- Batched event writes.
- Time-bucket aggregation.
- Periodic cleanup of expired events.
- No database queries during normal metric exposition.
- Strict limits on metric and label cardinality.

The initial deployment should use a single FastAPI process with Uvicorn.

Celery, RabbitMQ, Redis, and other additional infrastructure dependencies are unnecessary in the first release.

---

# 14. Deployment and Recovery

## 14.1 Helm Chart

Recommended Chart structure:

```text
charts/metrics-hub/
├── Chart.yaml
├── values.yaml
└── templates/
    ├── deployment.yaml
    ├── service.yaml
    ├── pvc.yaml
    ├── configmap.yaml
    ├── secret.yaml
    ├── serviceaccount.yaml
    └── networkpolicy.yaml
```

A Kubernetes Operator is not required in the first release.

## 14.2 SQLite Backup

Use SQLite Online Backup API or `VACUUM INTO` to create consistent backups.

Do not simply copy the main database file in WAL mode while ignoring its WAL file.

Recommendations:

- Daily backups.
- Retain the latest 7–14 backups.
- Support manual backups.
- Support manual restoration.
- Record the database schema version in backup metadata.

## 14.3 Restart Recovery

When a Pod starts:

1. Check database integrity.
2. Load configuration.
3. Load event deduplication records.
4. Restore Counter states.
5. Restore Gauge states.
6. Restore Histogram states.
7. Restore time-window aggregation states.
8. Start the Prometheus Exporter.

Gauge recovery must preserve the last event timestamp to prevent stale events from overwriting newer states.

Histogram recovery must preserve bucket counts, sum, and observation count to maintain correct distribution statistics after restarts.

---

# 15. Development Roadmap

## Phase 1: Core Engine

**Goal:** Build the minimum viable Metrics Hub.

- [ ] Initialize FastAPI project.
- [ ] Initialize SQLite database.
- [ ] Implement Receiver CRUD.
- [ ] Implement Metric Definition CRUD.
- [ ] Implement JSONPath mapping.
- [ ] Implement Gauge.
- [ ] Implement Counter.
- [ ] Implement Histogram.
- [ ] Implement fixed `/metrics` endpoint.
- [ ] Implement basic token authentication.

Acceptance criteria:

A Receiver can be created, JSON can be submitted, and Prometheus can scrape the transformed metrics.

## Phase 2: Dynamic Management WebUI

- [ ] Initialize Next.js project.
- [ ] Implement Dashboard.
- [ ] Implement Receiver management.
- [ ] Implement Metric Builder.
- [ ] Implement JSON Mapping Editor.
- [ ] Implement token management.
- [ ] Implement test payload submission.
- [ ] Implement Prometheus exposition preview.

Acceptance criteria:

Users can create and manage metrics through the WebUI without modifying application code.

## Phase 3: Reliability

- [ ] Implement SQLite WAL.
- [ ] Implement Event Journal.
- [ ] Implement idempotency handling.
- [ ] Implement out-of-order event handling.
- [ ] Implement persistent metric state.
- [ ] Implement Pod restart recovery.
- [ ] Implement time-window aggregation.
- [ ] Implement data retention policies.
- [ ] Implement database backups.

Acceptance criteria:

Cumulative statistics and recent time-window metrics remain correct after Pod restarts.

## Phase 4: Integration and Deployment

- [ ] Implement Helm Chart.
- [ ] Configure Prometheus scraping.
- [ ] Implement Gitea Webhook template.
- [ ] Implement Runner status integration template.
- [ ] Provide example Grafana Dashboard.
- [ ] Implement Kubernetes NetworkPolicies.
- [ ] Write deployment documentation.

Acceptance criteria:

Metrics Hub can be deployed to RKE2 and used to monitor real Gitea Actions events.

## Phase 5: Extensions

- [ ] Batch Push.
- [ ] Additional JSON transformation rules.
- [ ] OpenTelemetry Metrics ingestion.
- [ ] Receiver templates.
- [ ] Additional data source adapters.
- [ ] More advanced time-window aggregation.

---

# 16. Final Architecture Decisions

| Category | Decision |
|---|---|
| Product | Dynamic Prometheus Metrics Exporter |
| WebUI | Next.js |
| Backend | FastAPI |
| Database | SQLite |
| SQLite Mode | WAL |
| Deployment | Kubernetes / Helm |
| Replicas | Single replica |
| Management Access | kubectl port-forward |
| Data Ingestion | HTTP POST / JSON |
| Data Storage | SQLite + Runtime Memory |
| Data Processing | Dynamic JSON Mapping |
| Metric Types | Gauge / Counter / Histogram |
| Aggregation Modes | Instant / Cumulative / Windowed |
| Metric Endpoint | Fixed `/metrics` |
| Monitoring | Prometheus |
| Visualization | Grafana |
| Network Exposure | ClusterIP |
| Ingress | Not required |
| External Dependencies | No PostgreSQL, Redis, or message queue |

---

# 17. Project Philosophy

**Configure once, ingest anywhere, expose to Prometheus.**

Merlin Metrics Hub enables any application capable of sending HTTP JSON payloads to participate in the Prometheus monitoring ecosystem.

It does not aim to replace existing monitoring infrastructure.

Instead, it fills the gap between application-specific data sources and Prometheus by providing a lightweight, configurable, and dynamically extensible metric ingestion layer.