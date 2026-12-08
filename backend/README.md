# Merlin Metrics Hub — Backend

Single-process FastAPI service with three listeners:

| Port | App | Purpose |
|---:|---|---|
| 8080 | Hub | management API and (later) static UI |
| 8081 | Ingest | `POST /ingest/{slug}` |
| 9090 | Metrics | `GET /metrics` for Prometheus |

## Development

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m app.main
```

The service writes to `./data/metrics_hub.db` by default. Configure with `MH_*`
environment variables (see `app/config.py`).

## M0 scope

This milestone is the first vertical slice:

- Receiver and metric-definition management API
- Bearer-token authenticated push ingest
- Event-key idempotency and conflict detection
- Gauge / counter / histogram state, persisted to SQLite and served from memory
- Custom Prometheus collector at `:9090/metrics`
- End-to-end tests through the ASGI apps

Pull, probe, windowed aggregation, the Web UI and deployment assets follow in
later milestones.
