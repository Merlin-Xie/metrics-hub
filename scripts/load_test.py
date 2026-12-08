#!/usr/bin/env python3
"""Load test for the Metrics Hub push path.

Creates one Bearer receiver and N metric definitions, pushes one observation per
series, then measures query and /metrics scrape latency. It writes real data, so
point it at a test hub (or pass --slug/--keep and clean up afterwards).

Examples:

    python scripts/load_test.py --series 200
    python scripts/load_test.py --series 10000 --concurrency 64
    python scripts/load_test.py --series 10000 --definitions 4 --label-cardinality 2500
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

DEFAULT_HUB = "http://127.0.0.1:8080"
DEFAULT_INGEST = "http://127.0.0.1:8081"


def request_json(
    method: str,
    url: str,
    *,
    body: dict | None = None,
    token: str | None = None,
    timeout: float = 15.0,
) -> tuple[int, dict]:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw.decode(errors="replace")}
        return exc.code, payload


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
    return ordered[index]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hub", default=DEFAULT_HUB)
    parser.add_argument("--ingest", default=DEFAULT_INGEST)
    parser.add_argument("--metrics", default="http://127.0.0.1:9090")
    parser.add_argument("--admin-token", default="")
    parser.add_argument("--series", type=int, default=1000)
    parser.add_argument("--definitions", type=int, default=2)
    parser.add_argument("--concurrency", type=int, default=32)
    parser.add_argument("--slug", default=f"loadtest-{int(time.time())}")
    parser.add_argument("--keep", action="store_true", help="do not delete the receiver")
    args = parser.parse_args()

    if args.series < 1 or args.definitions < 1:
        parser.error("--series and --definitions must be positive")

    hub = args.hub.rstrip("/")
    ingest = args.ingest.rstrip("/")
    prefix = args.slug.replace("-", "_")
    receivers: list[dict] = []
    for index in range(args.definitions):
        slug = args.slug if args.definitions == 1 else f"{args.slug}-{index}"
        status, receiver = request_json(
            "POST",
            f"{hub}/api/v1/receivers",
            body={
                "slug": slug,
                "name": f"Load test {slug}",
                "source_type": "push",
                "auth_type": "bearer",
            },
            token=args.admin_token,
        )
        if status not in (200, 201):
            print(f"create receiver failed: {status} {receiver}")
            return 1
        status, definition = request_json(
            "POST",
            f"{hub}/api/v1/receivers/{receiver['id']}/metrics",
            body={
                "name": f"{prefix}_{index}",
                "help": "load test series",
                "type": "gauge",
                "aggregation": "instant",
                "mapping": {
                    "value": {"path": "$.value"},
                    "labels": [
                        {"name": "repo", "path": "$.repo"},
                        {"name": "series", "path": "$.series"},
                    ],
                    "timestamp": {"path": "$.ts", "format": "unix_millis"},
                },
                "expose_last_event": True,
            },
            token=args.admin_token,
        )
        if status not in (200, 201):
            print(f"create metric failed: {status} {definition}")
            return 1
        receivers.append({"id": receiver["id"], "slug": slug, "token": receiver["token"]})

    def push(sequence: int) -> tuple[float, int, str]:
        receiver = receivers[sequence % len(receivers)]
        definition = sequence % args.definitions
        started = time.perf_counter()
        last_error = ""
        for attempt in range(2):
            try:
                status, payload = request_json(
                    "POST",
                    f"{ingest}/ingest/{receiver['slug']}",
                    body={
                        "value": float(sequence % 1000),
                        "repo": f"repo-{sequence % 50}",
                        "series": f"s-{definition}-{sequence}",
                        "ts": int(time.time() * 1000),
                    },
                    token=receiver["token"],
                    timeout=30.0,
                )
            except (ConnectionError, TimeoutError, OSError) as exc:
                last_error = f"connection: {exc}"
                if attempt == 0:
                    time.sleep(0.05)
                continue
            elapsed = (time.perf_counter() - started) * 1000
            if status not in (200, 202):
                return elapsed, status, json.dumps(payload)[:200]
            return elapsed, status, ""
        return (time.perf_counter() - started) * 1000, 0, last_error

    started = time.perf_counter()
    latencies: list[float] = []
    errors: list[tuple[int, str]] = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [pool.submit(push, i) for i in range(args.series)]
        for future in as_completed(futures):
            elapsed, status, error = future.result()
            latencies.append(elapsed)
            if error:
                errors.append((status, error))
    wall = time.perf_counter() - started

    time.sleep(0.5)
    status_code, status_body = request_json("GET", f"{hub}/api/v1/status", token=args.admin_token)
    series_in_hub = status_body.get("series") if status_code == 200 else None

    queried = 0
    for index in range(args.definitions):
        code, body = request_json(
            "GET", f"{hub}/api/v1/query?metric={prefix}_{index}", token=args.admin_token
        )
        if code == 200:
            queried += len(body.get("series", []))

    scrape_started = time.perf_counter()
    req = urllib.request.Request(f"{args.metrics.rstrip('/')}/metrics")
    with urllib.request.urlopen(req, timeout=30) as resp:
        metrics_body = resp.read()
    scrape_seconds = time.perf_counter() - scrape_started

    print(f"series requested : {args.series}")
    print(f"definitions      : {args.definitions}")
    print(f"ingest wall      : {wall:.2f}s")
    print(f"ingest rate      : {args.series / wall:.1f} events/s")
    print(f"latency p50/p95  : {percentile(latencies, 0.50):.1f} / {percentile(latencies, 0.95):.1f} ms")
    print(f"latency p99      : {percentile(latencies, 0.99):.1f} ms")
    print(f"errors           : {len(errors)}")
    for code, error in errors[:5]:
        print(f"  {code}: {error}")
    print(f"series in hub    : {series_in_hub}")
    print(f"series in query  : {queried}")
    print(f"/metrics scrape  : {scrape_seconds * 1000:.0f} ms, {len(metrics_body)} bytes")

    if not args.keep:
        for receiver in receivers:
            request_json(
                "DELETE",
                f"{hub}/api/v1/receivers/{receiver['id']}",
                token=args.admin_token,
            )
        print("receivers deleted (pass --keep to retain them)")
    else:
        print("receivers kept: " + ", ".join(receiver["id"] for receiver in receivers))

    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
