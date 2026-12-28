"""Endpoint data collection using only the Python standard library.

Every check that touches the outside world (disk, processes, services,
DNS, TCP) accepts an injectable dependency so the logic can be unit
tested without a real network or a specific operating system.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

# ---------------------------------------------------------------------------
# Disk
# ---------------------------------------------------------------------------


def get_disk_usage(path: str = "/", disk_usage_fn: Callable = shutil.disk_usage) -> dict[str, Any]:
    """Return total/used/free bytes and percent used for *path*."""
    try:
        usage = disk_usage_fn(path)
    except OSError as exc:
        return {"path": path, "status": "unknown", "error": str(exc)}
    percent = round((usage.used / usage.total) * 100, 1) if usage.total else 0.0
    return {
        "path": path,
        "status": "ok",
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "percent_used": percent,
    }


# ---------------------------------------------------------------------------
# CPU / memory (best effort: /proc on Linux, graceful "unknown" elsewhere)
# ---------------------------------------------------------------------------


def _read_proc_meminfo(path: str = "/proc/meminfo") -> Optional[dict[str, int]]:
    try:
        values: dict[str, int] = {}
        with open(path, encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                match = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
                if match:
                    values[match.group(1)] = int(match.group(2)) * 1024
        return values or None
    except OSError:
        return None


def get_memory_usage(meminfo_reader: Callable = _read_proc_meminfo) -> dict[str, Any]:
    """Return memory usage from /proc/meminfo where available."""
    meminfo = meminfo_reader()
    if meminfo and meminfo.get("MemTotal"):
        total = meminfo["MemTotal"]
        available = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        used = max(total - available, 0)
        return {
            "status": "ok",
            "total_bytes": total,
            "used_bytes": used,
            "available_bytes": available,
            "percent_used": round((used / total) * 100, 1),
            "source": "/proc/meminfo",
        }
    # POSIX fallback: page size x physical pages gives a total, but not usage.
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")  # type: ignore[attr-defined]
    except (ValueError, OSError, AttributeError):
        total = None
    return {
        "status": "unknown",
        "total_bytes": total,
        "used_bytes": None,
        "available_bytes": None,
        "percent_used": None,
        "source": None,
        "note": "Memory usage is not available on this platform via the standard library.",
    }


def _read_cpu_times(path: str = "/proc/stat") -> Optional[tuple[int, int]]:
    """Return (idle, total) jiffies from the aggregate ``cpu`` line."""
    try:
        with open(path, encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                if line.startswith("cpu "):
                    parts = [int(value) for value in line.split()[1:]]
                    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)  # idle + iowait
                    return idle, sum(parts)
    except (OSError, ValueError, IndexError):
        return None
    return None


def get_cpu_usage(
    sample_seconds: float = 0.2,
    cpu_times_reader: Callable = _read_cpu_times,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Estimate CPU utilisation by sampling /proc/stat twice.

    Returns ``status: unknown`` (never a guessed number) when the
    platform does not expose CPU times this way.
    """
    first = cpu_times_reader()
    if first is None:
        return {
            "status": "unknown",
            "percent_used": None,
            "cpu_count": os.cpu_count(),
            "load_average": _load_average(),
            "note": "CPU utilisation is not available on this platform via the standard library.",
        }
    if sample_seconds > 0:
        sleep_fn(sample_seconds)
    second = cpu_times_reader()
    if second is None or second[1] == first[1]:
        percent = 0.0
    else:
        idle_delta = second[0] - first[0]
        total_delta = second[1] - first[1]
        percent = round(max(0.0, min(100.0, (1 - idle_delta / total_delta) * 100)), 1)
    return {
        "status": "ok",
        "percent_used": percent,
        "cpu_count": os.cpu_count(),
        "load_average": _load_average(),
        "source": "/proc/stat",
    }


def _load_average() -> Optional[list[float]]:
    try:
        return [round(value, 2) for value in os.getloadavg()]
    except (OSError, AttributeError):
        return None


# ---------------------------------------------------------------------------
# Processes and services (configurable)
# ---------------------------------------------------------------------------


def list_running_processes() -> Optional[set[str]]:
    """Best-effort set of running process names, or None if unavailable."""
    proc = Path("/proc")
    if proc.is_dir():
        names: set[str] = set()
        for entry in proc.iterdir():
            if entry.name.isdigit():
                try:
                    names.add((entry / "comm").read_text(encoding="utf-8", errors="ignore").strip())
                except OSError:
                    continue
        return names
    try:
        output = subprocess.run(
            ["ps", "-eo", "comm="], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if output.returncode != 0:
        return None
    return {Path(line.strip()).name for line in output.stdout.splitlines() if line.strip()}


def check_processes(
    expected: Iterable[dict[str, Any]],
    process_lister: Callable[[], Optional[set[str]]] = list_running_processes,
) -> list[dict[str, Any]]:
    """Check that each configured process is (or is not) running."""
    running = process_lister()
    results = []
    for item in expected:
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        critical = bool(item.get("critical", False))
        if running is None:
            results.append(
                {"name": name, "kind": "process", "critical": critical, "status": "unknown",
                 "detail": "Process list unavailable on this platform."}
            )
            continue
        is_running = name in running
        results.append(
            {
                "name": name,
                "kind": "process",
                "critical": critical,
                "status": "ok" if is_running else "down",
                "detail": "Running." if is_running else "Not found in the running process list.",
            }
        )
    return results


def _systemctl_is_active(name: str) -> Optional[str]:
    if not shutil.which("systemctl"):
        return None
    try:
        output = subprocess.run(
            ["systemctl", "is-active", name], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return output.stdout.strip() or None


def check_services(
    expected: Iterable[dict[str, Any]],
    service_checker: Callable[[str], Optional[str]] = _systemctl_is_active,
) -> list[dict[str, Any]]:
    """Check configured systemd services (``systemctl is-active``).

    On Windows, use ``scripts/Get-EndpointHealth.ps1`` instead; here a
    missing ``systemctl`` yields ``unknown``, never a false pass/fail.
    """
    results = []
    for item in expected:
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        critical = bool(item.get("critical", False))
        state = service_checker(name)
        if state is None:
            status, detail = "unknown", "Service state unavailable (no systemctl on this host)."
        elif state == "active":
            status, detail = "ok", "Active."
        else:
            status, detail = "down", f"systemctl reports: {state}."
        results.append(
            {"name": name, "kind": "service", "critical": critical, "status": status, "detail": detail}
        )
    return results


# ---------------------------------------------------------------------------
# Network checks (mockable: inject resolver / connector in tests)
# ---------------------------------------------------------------------------


def check_dns(
    host: str,
    resolver: Callable = socket.getaddrinfo,
) -> dict[str, Any]:
    """Resolve *host* and report the addresses found."""
    started = time.monotonic()
    try:
        infos = resolver(host, None)
    except (socket.gaierror, UnicodeError) as exc:
        return {"host": host, "kind": "dns", "status": "fail", "addresses": [],
                "detail": f"DNS resolution failed: {exc}",
                "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}
    addresses = sorted({info[4][0] for info in infos if info[4]})
    return {
        "host": host,
        "kind": "dns",
        "status": "ok" if addresses else "fail",
        "addresses": addresses,
        "detail": f"Resolved to {', '.join(addresses)}." if addresses else "No addresses returned.",
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }


def check_tcp(
    host: str,
    port: int,
    timeout_seconds: float = 3.0,
    connector: Callable = socket.create_connection,
) -> dict[str, Any]:
    """Attempt a TCP connection to host:port with an explicit timeout."""
    started = time.monotonic()
    try:
        connection = connector((host, int(port)), timeout=timeout_seconds)
    except (OSError, UnicodeError) as exc:
        return {"host": host, "port": int(port), "kind": "tcp", "status": "fail",
                "detail": f"TCP connect failed: {exc}",
                "timeout_seconds": timeout_seconds,
                "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}
    try:
        connection.close()
    except Exception:  # pragma: no cover - close failures are not health signals
        pass
    return {"host": host, "port": int(port), "kind": "tcp", "status": "ok",
            "detail": "TCP connection succeeded.",
            "timeout_seconds": timeout_seconds,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}


# ---------------------------------------------------------------------------
# Log / event error scan
# ---------------------------------------------------------------------------

_ERROR_RE = re.compile(r"\b(CRITICAL|FATAL|ERROR)\b", re.IGNORECASE)
_WARN_RE = re.compile(r"\b(WARN|WARNING)\b", re.IGNORECASE)


def scan_log(path: str, max_examples: int = 5) -> dict[str, Any]:
    """Count ERROR/CRITICAL and WARN lines in a text log file.

    This is deliberately a simple keyword scan for triage, not a log
    parser: it answers "are there errors, and what do the latest ones
    look like?" without pretending to understand every format.
    """
    log_path = Path(path)
    if not log_path.is_file():
        return {"path": str(path), "status": "unknown", "error_count": None,
                "warning_count": None, "recent_errors": [],
                "detail": "Log file not found."}
    error_count = 0
    warning_count = 0
    recent_errors: list[str] = []
    try:
        with log_path.open(encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                if _ERROR_RE.search(line):
                    error_count += 1
                    recent_errors.append(line.strip()[:300])
                elif _WARN_RE.search(line):
                    warning_count += 1
    except OSError as exc:
        return {"path": str(path), "status": "unknown", "error_count": None,
                "warning_count": None, "recent_errors": [], "detail": str(exc)}
    return {
        "path": str(path),
        "status": "ok",
        "error_count": error_count,
        "warning_count": warning_count,
        "recent_errors": recent_errors[-max_examples:],
        "detail": f"{error_count} error line(s), {warning_count} warning line(s).",
    }


# ---------------------------------------------------------------------------
# Whole-endpoint collection + deterministic demo data
# ---------------------------------------------------------------------------


def collect(config: dict[str, Any]) -> dict[str, Any]:
    """Collect a live snapshot according to *config* (see README)."""
    network = config.get("network", {}) or {}
    dns_checks = [check_dns(str(item["host"])) for item in network.get("dns", []) if item.get("host")]
    tcp_checks = [
        check_tcp(str(item["host"]), int(item["port"]), float(item.get("timeout_seconds", 3.0)))
        for item in network.get("tcp", [])
        if item.get("host") and item.get("port")
    ]
    log_file = config.get("log_file")
    return {
        "mode": "live",
        "hostname": platform.node() or "unknown-host",
        "platform": platform.platform(),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "disk": [get_disk_usage(str(path)) for path in config.get("disk_paths", ["/"])],
        "cpu": get_cpu_usage(sample_seconds=float(config.get("cpu_sample_seconds", 0.2))),
        "memory": get_memory_usage(),
        "processes": check_processes(config.get("processes", [])),
        "services": check_services(config.get("services", [])),
        "network": dns_checks + tcp_checks,
        "log": scan_log(str(log_file)) if log_file else None,
    }


def demo_snapshot() -> dict[str, Any]:
    """Deterministic, fictional sample data for demos and screenshots.

    Every value here is invented for illustration. It is not data from
    any employer, client, or real device.
    """
    gib = 1024 ** 3
    return {
        "mode": "demo",
        "hostname": "demo-endpoint-01",
        "platform": "Demo data (fictional)",
        "generated_at": "2026-01-15T09:00:00+00:00",
        "disk": [
            {"path": "/", "status": "ok", "total_bytes": 256 * gib,
             "used_bytes": int(256 * gib * 0.78), "free_bytes": int(256 * gib * 0.22),
             "percent_used": 78.0}
        ],
        "cpu": {"status": "ok", "percent_used": 64.0, "cpu_count": 8,
                "load_average": [2.10, 1.85, 1.60], "source": "demo"},
        "memory": {"status": "ok", "total_bytes": 16 * gib,
                   "used_bytes": int(16 * gib * 0.76),
                   "available_bytes": int(16 * gib * 0.24),
                   "percent_used": 76.0, "source": "demo"},
        "processes": [
            {"name": "sshd", "kind": "process", "critical": True, "status": "ok", "detail": "Running."},
            {"name": "endpoint-agent", "kind": "process", "critical": True, "status": "down",
             "detail": "Not found in the running process list."},
            {"name": "cron", "kind": "process", "critical": False, "status": "ok", "detail": "Running."},
        ],
        "services": [
            {"name": "ssh", "kind": "service", "critical": True, "status": "ok", "detail": "Active."},
            {"name": "cups", "kind": "service", "critical": False, "status": "down",
             "detail": "systemctl reports: inactive."},
        ],
        "network": [
            {"host": "example.com", "kind": "dns", "status": "ok",
             "addresses": ["93.184.215.14"], "detail": "Resolved to 93.184.215.14.", "elapsed_ms": 12.4},
            {"host": "example.com", "port": 443, "kind": "tcp", "status": "ok",
             "detail": "TCP connection succeeded.", "timeout_seconds": 3.0, "elapsed_ms": 48.2},
            {"host": "intranet.example.invalid", "port": 8443, "kind": "tcp", "status": "fail",
             "detail": "TCP connect failed: timed out", "timeout_seconds": 3.0, "elapsed_ms": 3001.0},
        ],
        "log": {
            "path": "sample_data/sample.log",
            "status": "ok",
            "error_count": 7,
            "warning_count": 4,
            "recent_errors": [
                "2026-01-15 08:41:12 ERROR endpoint-agent heartbeat missed (attempt 3)",
                "2026-01-15 08:47:03 ERROR failed to reach intranet.example.invalid:8443",
                "2026-01-15 08:52:44 CRITICAL endpoint-agent service stopped unexpectedly",
            ],
            "detail": "7 error line(s), 4 warning line(s).",
        },
    }
