"""JSON and self-contained HTML report generation (stdlib only)."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Iterable

from .scoring import score_snapshot


def build_report(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Combine a snapshot with its score into the report document."""
    scoring = score_snapshot(snapshot)
    return {
        "report_version": 1,
        "mode": snapshot.get("mode", "live"),
        "hostname": snapshot.get("hostname", "unknown-host"),
        "platform": snapshot.get("platform", ""),
        "generated_at": snapshot.get("generated_at", ""),
        "score": scoring["score"],
        "grade": scoring["grade"],
        "total_deducted": scoring["total_deducted"],
        "deductions": scoring["deductions"],
        "unknowns": scoring["unknowns"],
        "checks": {
            "disk": snapshot.get("disk", []),
            "cpu": snapshot.get("cpu"),
            "memory": snapshot.get("memory"),
            "processes": snapshot.get("processes", []),
            "services": snapshot.get("services", []),
            "network": snapshot.get("network", []),
            "log": snapshot.get("log"),
        },
    }


def render_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2) + "\n"


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _human_bytes(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return "unknown"
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TiB"  # pragma: no cover


def _status_cell(status: Any) -> str:
    text = _esc(status)
    css = {"ok": "ok", "down": "bad", "fail": "bad", "unknown": "warn"}.get(str(status), "warn")
    return f'<span class="status {css}">{text}</span>'


def render_html(report: dict[str, Any]) -> str:
    """Render a single-file HTML report (inline CSS, no external assets)."""
    checks = report["checks"]
    score = report["score"]
    score_class = "ok" if score >= 75 else ("warn" if score >= 50 else "bad")

    deduction_rows = "".join(
        f"<tr><td>{_esc(item['check'])}</td><td>-{_esc(item['points'])}</td>"
        f"<td>{_esc(item['reason'])}</td></tr>"
        for item in report["deductions"]
    ) or '<tr><td colspan="3">No deductions. Nothing crossed a threshold.</td></tr>'

    unknown_items = "".join(f"<li>{_esc(item)}</li>" for item in report["unknowns"]) or (
        "<li>None - every configured check produced a result.</li>"
    )

    disk_rows = "".join(
        f"<tr><td>{_esc(d.get('path'))}</td><td>{_status_cell(d.get('status'))}</td>"
        f"<td>{_esc(d.get('percent_used'))}%</td>"
        f"<td>{_human_bytes(d.get('used_bytes'))} / {_human_bytes(d.get('total_bytes'))}</td></tr>"
        for d in checks["disk"]
    ) or '<tr><td colspan="4">No disk paths configured.</td></tr>'

    cpu = checks.get("cpu") or {}
    memory = checks.get("memory") or {}

    workload_rows = "".join(
        f"<tr><td>{_esc(i.get('kind'))}</td><td>{_esc(i.get('name'))}</td>"
        f"<td>{'yes' if i.get('critical') else 'no'}</td><td>{_status_cell(i.get('status'))}</td>"
        f"<td>{_esc(i.get('detail'))}</td></tr>"
        for i in list(checks["processes"]) + list(checks["services"])
    ) or '<tr><td colspan="5">No processes or services configured.</td></tr>'

    network_rows = "".join(
        f"<tr><td>{_esc(n.get('kind'))}</td>"
        f"<td>{_esc(n.get('host'))}{(':' + _esc(n.get('port'))) if n.get('port') else ''}</td>"
        f"<td>{_status_cell(n.get('status'))}</td><td>{_esc(n.get('elapsed_ms'))} ms</td>"
        f"<td>{_esc(n.get('detail'))}</td></tr>"
        for n in checks["network"]
    ) or '<tr><td colspan="5">No network checks configured.</td></tr>'

    log = checks.get("log")
    if log:
        recent = "".join(f"<li><code>{_esc(line)}</code></li>" for line in log.get("recent_errors", []))
        log_html = (
            f"<p>File: <code>{_esc(log.get('path'))}</code> - {_esc(log.get('detail'))}</p>"
            f"<ul>{recent or '<li>No recent error lines.</li>'}</ul>"
        )
    else:
        log_html = "<p>No log file configured.</p>"

    demo_banner = (
        '<p class="banner">Demo mode: all values on this page are fictional sample data.</p>'
        if report["mode"] == "demo" else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Endpoint health - {_esc(report['hostname'])}</title>
<style>
  body {{ font-family: system-ui, -apple-system, "Segoe UI", sans-serif; margin: 2rem auto;
         max-width: 920px; padding: 0 1rem; color: #1a1a2e; background: #f7f8fa; }}
  h1 {{ font-size: 1.5rem; margin-bottom: 0.25rem; }}
  h2 {{ font-size: 1.1rem; margin-top: 2rem; }}
  .meta {{ color: #555; margin-top: 0; }}
  .banner {{ background: #fff3cd; border: 1px solid #e6c65c; padding: 0.6rem 0.9rem; border-radius: 6px; }}
  .score {{ display: flex; align-items: center; gap: 1rem; background: #fff; border: 1px solid #ddd;
            border-radius: 8px; padding: 1rem 1.25rem; }}
  .score .number {{ font-size: 3rem; font-weight: 700; line-height: 1; }}
  .ok {{ color: #137333; }} .warn {{ color: #b06000; }} .bad {{ color: #b3261e; }}
  table {{ border-collapse: collapse; width: 100%; background: #fff; }}
  th, td {{ border: 1px solid #ddd; padding: 0.45rem 0.6rem; text-align: left; font-size: 0.92rem; }}
  th {{ background: #eef0f4; }}
  .status {{ font-weight: 600; text-transform: uppercase; font-size: 0.8rem; }}
  code {{ font-size: 0.85rem; word-break: break-all; }}
</style>
</head>
<body>
<h1>Endpoint health report</h1>
<p class="meta">{_esc(report['hostname'])} &middot; {_esc(report['platform'])} &middot;
generated {_esc(report['generated_at'])} &middot; mode: {_esc(report['mode'])}</p>
{demo_banner}
<div class="score">
  <div class="number {score_class}">{score}</div>
  <div><strong>{_esc(report['grade'])}</strong><br>
  Score starts at 100; {_esc(report['total_deducted'])} point(s) deducted below.</div>
</div>

<h2>Why points were deducted</h2>
<table><tr><th>Check</th><th>Points</th><th>Reason</th></tr>{deduction_rows}</table>

<h2>Checks that could not run</h2>
<ul>{unknown_items}</ul>

<h2>Disk</h2>
<table><tr><th>Path</th><th>Status</th><th>Used</th><th>Used / total</th></tr>{disk_rows}</table>

<h2>CPU and memory</h2>
<table>
<tr><th>Resource</th><th>Status</th><th>Used</th><th>Detail</th></tr>
<tr><td>CPU</td><td>{_status_cell(cpu.get('status'))}</td><td>{_esc(cpu.get('percent_used'))}%</td>
<td>{_esc(cpu.get('cpu_count'))} logical CPU(s), load average {_esc(cpu.get('load_average'))}</td></tr>
<tr><td>Memory</td><td>{_status_cell(memory.get('status'))}</td><td>{_esc(memory.get('percent_used'))}%</td>
<td>{_human_bytes(memory.get('used_bytes'))} / {_human_bytes(memory.get('total_bytes'))}</td></tr>
</table>

<h2>Processes and services</h2>
<table><tr><th>Kind</th><th>Name</th><th>Critical</th><th>Status</th><th>Detail</th></tr>{workload_rows}</table>

<h2>Network</h2>
<table><tr><th>Kind</th><th>Target</th><th>Status</th><th>Time</th><th>Detail</th></tr>{network_rows}</table>

<h2>Log scan</h2>
{log_html}
</body>
</html>
"""


def write_reports(
    report: dict[str, Any], output_dir: str | Path, formats: Iterable[str] = ("json", "html")
) -> list[Path]:
    """Write the requested report formats into *output_dir*."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    if "json" in formats:
        path = directory / "endpoint-health.json"
        path.write_text(render_json(report), encoding="utf-8")
        written.append(path)
    if "html" in formats:
        path = directory / "endpoint-health.html"
        path.write_text(render_html(report), encoding="utf-8")
        written.append(path)
    return written
