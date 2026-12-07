# Merlin Metrics Hub — Project Structure

## 1. Repository Overview

```text
merlin-metrics-hub/
├── backend/                    # FastAPI backend and metrics runtime
├── frontend/                   # Next.js management interface
├── deploy/                     # Kubernetes deployment resources
├── docs/                       # Project documentation
├── examples/                   # Integration examples and templates
├── scripts/                    # Development and maintenance scripts
├── tests/                      # Cross-component and integration tests
├── .github/                    # CI workflows (if GitHub is used)
├── .gitea/                     # Gitea Actions workflows
├── .gitignore
├── .editorconfig
├── Makefile
├── README.md
├── LICENSE
└── CONTRIBUTING.md
```

---

## 2. Backend

负责事件接收、JSON 映射、指标计算、SQLite 持久化和 Prometheus 指标暴露。

```text
backend/
├── app/
│   ├── main.py                 # FastAPI application entry point
│   ├── config.py               # Application configuration
│   ├── dependencies.py         # Dependency injection
│   │
│   ├── api/
│   │   ├── routes/
│   │   │   ├── receivers.py    # Receiver management APIs
│   │   │   ├── metrics.py      # Metric definition APIs
│   │   │   ├── events.py       # Event query APIs
│   │   │   ├── runtime.py      # Runtime status and health APIs
│   │   │   └── ingest.py       # Event ingestion endpoint
│   │   └── router.py           # API router registration
│   │
│   ├── core/
│   │   ├── security.py         # Token authentication and hashing
│   │   ├── exceptions.py       # Application exceptions
│   │   ├── logging.py          # Logging configuration
│   │   └── constants.py        # Shared constants
│   │
│   ├── models/
│   │   ├── receiver.py         # Receiver ORM model
│   │   ├── metric.py           # Metric definition ORM model
│   │   ├── event.py            # Event journal ORM model
│   │   ├── metric_state.py     # Persistent metric state
│   │   └── metric_window.py    # Time-window aggregation model
│   │
│   ├── schemas/
│   │   ├── receiver.py         # Receiver request/response schemas
│   │   ├── metric.py           # Metric configuration schemas
│   │   ├── event.py            # Event schemas
│   │   └── common.py           # Shared schemas
│   │
│   ├── services/
│   │   ├── receiver_service.py # Receiver lifecycle management
│   │   ├── metric_service.py   # Metric definition management
│   │   ├── ingest_service.py   # Event ingestion orchestration
│   │   ├── event_service.py    # Event journal operations
│   │   └── runtime_service.py  # Runtime status management
│   │
│   ├── engine/
│   │   ├── mapper/
│   │   │   ├── jsonpath.py     # JSONPath evaluation
│   │   │   ├── transformer.py  # Field transformation
│   │   │   └── validator.py    # Mapping validation
│   │   │
│   │   ├── metrics/
│   │   │   ├── registry.py     # Prometheus registry management
│   │   │   ├── gauge.py        # Gauge implementation
│   │   │   ├── counter.py      # Counter implementation
│   │   │   ├── histogram.py    # Histogram implementation
│   │   │   └── exporter.py     # Prometheus exposition
│   │   │
│   │   ├── aggregation/
│   │   │   ├── instant.py      # Instant aggregation
│   │   │   ├── cumulative.py   # Cumulative aggregation
│   │   │   ├── windowed.py     # Windowed aggregation
│   │   │   └── buckets.py      # Time bucket management
│   │   │
│   │   ├── runtime.py          # In-memory metric runtime
│   │   └── synchronizer.py     # Database-to-runtime synchronization
│   │
│   ├── storage/
│   │   ├── database.py         # SQLite engine and session management
│   │   ├── base.py             # SQLAlchemy declarative base
│   │   ├── repositories/
│   │   │   ├── receiver.py
│   │   │   ├── metric.py
│   │   │   ├── event.py
│   │   │   └── aggregation.py
│   │   └── migrations/         # Alembic migration scripts
│   │
│   └── exporter/
│       ├── app.py              # Exporter HTTP application
│       └── routes.py           # /metrics and exporter health endpoints
│
├── alembic.ini
├── pyproject.toml
├── uv.lock
├── Dockerfile
└── README.md
```

### Backend Module Responsibilities

| Module | Responsibility |
|---|---|
| `api` | HTTP API routing and request handling |
| `core` | Security, configuration and shared infrastructure |
| `models` | SQLAlchemy database models |
| `schemas` | Pydantic validation schemas |
| `services` | Business logic and application workflows |
| `engine` | Mapping, aggregation and metric runtime |
| `storage` | SQLite persistence and repositories |
| `exporter` | Prometheus scrape endpoint |

### Backend Design Notes

- API handlers should delegate business logic to services.
- The metrics engine should not depend on FastAPI request objects.
- The Prometheus exporter should expose metrics from the in-memory runtime rather than executing complex SQL queries during every scrape.
- Database persistence and runtime synchronization should be handled explicitly.
- Metric definitions should be validated before being registered in the Prometheus registry.

---

## 3. Frontend

基于 Next.js、TypeScript、Tailwind CSS 和 shadcn/ui 构建管理界面。

```text
frontend/
├── src/
│   ├── app/
│   │   ├── layout.tsx
│   │   ├── page.tsx
│   │   ├── globals.css
│   │   │
│   │   ├── dashboard/
│   │   │   └── page.tsx
│   │   │
│   │   ├── receivers/
│   │   │   ├── page.tsx
│   │   │   ├── new/
│   │   │   │   └── page.tsx
│   │   │   └── [id]/
│   │   │       └── page.tsx
│   │   │
│   │   ├── metrics/
│   │   │   ├── page.tsx
│   │   │   ├── new/
│   │   │   │   └── page.tsx
│   │   │   └── [id]/
│   │   │       └── page.tsx
│   │   │
│   │   ├── events/
│   │   │   └── page.tsx
│   │   │
│   │   └── settings/
│   │       └── page.tsx
│   │
│   ├── components/
│   │   ├── ui/                 # shadcn/ui components
│   │   ├── layout/             # Sidebar, Header, Navigation
│   │   ├── dashboard/          # Dashboard components
│   │   ├── receivers/          # Receiver management components
│   │   ├── metrics/            # Metric management components
│   │   ├── metric-builder/     # Visual metric configuration
│   │   ├── events/             # Event viewer components
│   │   └── common/             # Shared components
│   │
│   ├── features/
│   │   ├── receivers/
│   │   ├── metrics/
│   │   ├── events/
│   │   └── dashboard/
│   │
│   ├── lib/
│   │   ├── api.ts              # Backend API client
│   │   ├── utils.ts
│   │   └── validators.ts
│   │
│   ├── hooks/
│   ├── types/
│   └── config/
│
├── public/
├── package.json
├── pnpm-lock.yaml
├── next.config.ts
├── tsconfig.json
├── components.json
├── Dockerfile
└── README.md
```

### Important Frontend Features

| Feature | Description |
|---|---|
| Dashboard | Runtime status, event statistics and receiver overview |
| Receiver Manager | Create, edit, enable, disable and rotate tokens |
| Metric Builder | Visual metric definition editor |
| JSON Mapping Editor | Configure JSONPath field mappings |
| Data Preview | Preview mapped labels, values and Prometheus exposition |
| Event Viewer | Inspect received events and processing results |
| Settings | Runtime and application configuration |

---

## 4. Deployment

负责 Kubernetes 部署、Helm Chart 和相关配置。

```text
deploy/
├── helm/
│   └── metrics-hub/
│       ├── Chart.yaml
│       ├── values.yaml
│       ├── values.schema.json
│       ├── templates/
│       │   ├── deployment.yaml
│       │   ├── service.yaml
│       │   ├── service-exporter.yaml
│       │   ├── pvc.yaml
│       │   ├── configmap.yaml
│       │   ├── secret.yaml
│       │   ├── serviceaccount.yaml
│       │   ├── networkpolicy.yaml
│       │   ├── servicemonitor.yaml
│       │   └── _helpers.tpl
│       └── README.md
│
├── kubernetes/
│   ├── namespace.yaml
│   └── network-policy.yaml
│
└── monitoring/
    ├── prometheus-scrape-config.yaml
    └── grafana-dashboard.json
```

### Deployment Components

- Main Service: WebUI backend and ingestion API.
- Exporter Service: Prometheus `/metrics` endpoint.
- PersistentVolumeClaim: SQLite database and persistent application data.
- NetworkPolicy: Restrict access to ingestion and exporter endpoints.
- Prometheus: Scrape the exporter through a fixed target.

---

## 5. Examples

提供常见的数据接入示例，降低接入成本。

```text
examples/
├── gitea/
│   ├── webhook-payload.json
│   ├── receiver-config.json
│   └── README.md
│
├── gitea-actions/
│   ├── workflow-example.yaml
│   ├── runner-status.json
│   └── README.md
│
├── curl/
│   ├── send-event.sh
│   └── README.md
│
└── generic/
    ├── event-payload.json
    └── receiver-config.json
```

---

## 6. Documentation

```text
docs/
├── TECHNICAL_DESIGN.md
├── ARCHITECTURE.md
├── API_REFERENCE.md
├── DATABASE_SCHEMA.md
├── METRIC_MAPPING.md
├── DEPLOYMENT.md
├── CONFIGURATION.md
├── SECURITY.md
├── DEVELOPMENT.md
└── ROADMAP.md
```

---

## 7. Tests

```text
tests/
├── backend/
│   ├── test_receivers.py
│   ├── test_metrics.py
│   ├── test_ingestion.py
│   ├── test_mapping.py
│   ├── test_aggregation.py
│   ├── test_idempotency.py
│   ├── test_runtime.py
│   └── test_exporter.py
│
├── frontend/
│   ├── components/
│   └── features/
│
├── integration/
│   ├── test_ingest_to_export.py
│   ├── test_database_recovery.py
│   └── test_metric_lifecycle.py
│
└── fixtures/
    ├── payloads/
    └── metric-definitions/
```

---

## 8. Development Scripts

```text
scripts/
├── dev-backend.sh
├── dev-frontend.sh
├── build-images.sh
├── build-chart.sh
├── lint.sh
├── test.sh
└── generate-api-types.sh
```

---

## 9. Recommended Development Order

| Phase | Main Directories | Deliverables |
|---|---|---|
| Phase 1 | `backend/app/storage` | SQLite, ORM and database migrations |
| Phase 2 | `backend/app/engine` | JSON mapping and metric runtime |
| Phase 3 | `backend/app/api` | Receiver, metric and ingestion APIs |
| Phase 4 | `frontend/src` | Dashboard and visual configuration |
| Phase 5 | `deploy/helm` | Kubernetes deployment |
| Phase 6 | `examples`, `docs`, `tests` | Integration examples and documentation |

---

## 10. Architecture Principles

1. **Separation of Concerns** — API, business logic, metric engine and storage remain independent.
2. **Runtime First** — Prometheus scraping reads in-memory metric state instead of performing expensive database queries.
3. **Persistent State** — Metric state and aggregation data must survive Pod restarts.
4. **Configuration Driven** — New receivers and metrics should not require code changes or Prometheus scrape configuration changes.
5. **Lightweight Deployment** — SQLite and a single backend instance are sufficient for the initial release.
6. **Extensibility** — New metric types, transformations and ingestion adapters should be added without restructuring the entire application.

