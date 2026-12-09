"""Prometheus text for outbound-source results (probe and pull health)."""

from __future__ import annotations

from app.engine.state.runtime import now_ms


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_source_metrics(state) -> str:
    lines: list[str] = []
    probes = [
        result
        for result in state.probe_results.values()
        if state.registry.receivers_by_id.get(result.receiver_id) is not None
    ]
    if probes:
        lines.extend(
            [
                "# HELP probe_success Whether the probe target responded with an expected status code (1 = success).",
                "# TYPE probe_success gauge",
            ]
        )
        for result in sorted(probes, key=lambda r: (r.receiver_id, r.target)):
            receiver = state.registry.receivers_by_id[result.receiver_id]
            labels = f'receiver="{_escape(receiver.slug)}",target="{_escape(result.target)}"'
            lines.append(f"probe_success{{{labels}}} {1 if result.success else 0}")
        lines.extend(
            [
                "# HELP probe_duration_seconds How long the probe request took.",
                "# TYPE probe_duration_seconds gauge",
            ]
        )
        for result in sorted(probes, key=lambda r: (r.receiver_id, r.target)):
            receiver = state.registry.receivers_by_id[result.receiver_id]
            labels = f'receiver="{_escape(receiver.slug)}",target="{_escape(result.target)}"'
            lines.append(f"probe_duration_seconds{{{labels}}} {result.duration_seconds:.6f}")
        lines.extend(
            [
                "# HELP probe_status_code HTTP status code returned by the probe target (0 = unreachable).",
                "# TYPE probe_status_code gauge",
            ]
        )
        for result in sorted(probes, key=lambda r: (r.receiver_id, r.target)):
            receiver = state.registry.receivers_by_id[result.receiver_id]
            labels = f'receiver="{_escape(receiver.slug)}",target="{_escape(result.target)}"'
            lines.append(f"probe_status_code{{{labels}}} {result.status_code}")
        lines.extend(
            [
                "# HELP probe_last_check_timestamp_seconds Unix timestamp of the last probe check.",
                "# TYPE probe_last_check_timestamp_seconds gauge",
            ]
        )
        for result in sorted(probes, key=lambda r: (r.receiver_id, r.target)):
            receiver = state.registry.receivers_by_id[result.receiver_id]
            labels = f'receiver="{_escape(receiver.slug)}",target="{_escape(result.target)}"'
            lines.append(
                f"probe_last_check_timestamp_seconds{{{labels}}} {result.last_check_at / 1000.0:.3f}"
            )

    pulls = [
        (slug, timestamp)
        for slug, timestamp in state.pull_last_success.items()
        if slug in state.registry.receivers_by_slug
    ]
    if pulls:
        lines.extend(
            [
                "# HELP metrics_hub_pull_last_success_timestamp_seconds Unix timestamp of the last successful pull.",
                "# TYPE metrics_hub_pull_last_success_timestamp_seconds gauge",
            ]
        )
        for slug, timestamp in sorted(pulls):
            lines.append(
                f'metrics_hub_pull_last_success_timestamp_seconds{{receiver="{_escape(slug)}"}} '
                f"{timestamp / 1000.0:.3f}"
            )
    return "\n".join(lines) + ("\n" if lines else "")
