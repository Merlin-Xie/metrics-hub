# Merlin Metrics Hub — Backend

Single-process FastAPI service with three listeners:

| Port | App | Purpose |
|---:|---|---|
| 8080 | Hub | management API and static Web UI |
| 8081 | Ingest | `POST /ingest/{slug}` |
| 9090 | Metrics | `GET /metrics` for Prometheus |

## Features

- Receiver management for `push`, `pull` and `probe` sources; Bearer tokens are
  stored as SHA-256 hashes and can be rotated with a grace period.
- Metric definitions with a restricted JSONPath mapping (`event_id`, `timestamp`,
  `each`, `labels`, `value` and the supported transforms).
- Gauge, counter and histogram state; instant, cumulative and windowed
  (1h / 24h / 7d) aggregation.
- Event-key idempotency, payload-conflict detection, out-of-order protection and
  a 7-day deduplication window.
- SQLite WAL with Alembic startup migrations; in-memory state rebuilt on boot.
- Retention cleanup, in-process SQLite backups, admin audit records and
  historical-event mapping preview.
- Custom Prometheus collector at `:9090/metrics`; the scrape path never queries
  SQLite.

## Development

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m app.main
```

The service writes to `./data/metrics_hub.db` by default. Configure with `MH_*`
environment variables (see `app/config.py`). The static UI is served from
`app/web/` when present.

Deployment, backups and upgrade notes are in
[`deploy/README.md`](../deploy/README.md).
