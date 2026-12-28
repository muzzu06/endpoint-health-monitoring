"""Transparent 0-100 health scoring.

The score starts at 100 and every deduction is returned with a plain
reason, so a technician reading the report can see *why* points were
lost instead of trusting a magic number. Per-category caps stop one
broken subsystem (for example five dead services) from double-counting
its way to zero on its own. Checks that could not run are ``unknown``:
they cost no points, but they are listed so nobody mistakes "not
checked" for "healthy".
"""

from __future__ import annotations

from typing import Any

# (threshold percent, points deducted), highest threshold first.
DISK_RULES = [(90, 25), (80, 15), (70, 5)]
MEMORY_RULES = [(90, 20), (80, 10), (70, 5)]
CPU_RULES = [(90, 15), (80, 8), (70, 3)]

DISK_CAP = 30
CRITICAL_DOWN_POINTS = 15
CRITICAL_DOWN_CAP = 30
NONCRITICAL_DOWN_POINTS = 5
NONCRITICAL_DOWN_CAP = 10
NETWORK_FAIL_POINTS = 10
NETWORK_FAIL_CAP = 20  # applied separately to DNS and TCP
# (minimum error lines, points deducted), highest first.
LOG_RULES = [(20, 15), (5, 8), (1, 3)]


def _band_points(percent: float, rules: list[tuple[int, int]]) -> int:
    for threshold, points in rules:
        if percent >= threshold:
            return points
    return 0


def grade_for(score: int) -> str:
    if score >= 90:
        return "Healthy"
    if score >= 75:
        return "Good - keep an eye on it"
    if score >= 50:
        return "Degraded - action recommended"
    return "Critical - act now"


def score_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Return score, grade, itemised deductions and unknown checks."""
    deductions: list[dict[str, Any]] = []
    unknowns: list[str] = []

    def deduct(check: str, points: int, reason: str) -> None:
        if points > 0:
            deductions.append({"check": check, "points": points, "reason": reason})

    # Disk (capped across all paths).
    disk_points = 0
    for disk in snapshot.get("disk", []):
        if disk.get("status") != "ok" or disk.get("percent_used") is None:
            unknowns.append(f"Disk usage for {disk.get('path', '?')} could not be read.")
            continue
        points = _band_points(disk["percent_used"], DISK_RULES)
        points = min(points, DISK_CAP - disk_points)
        disk_points += points
        deduct("disk", points,
               f"Disk {disk['path']} is {disk['percent_used']:.0f}% full.")

    # Memory and CPU.
    memory = snapshot.get("memory") or {}
    if memory.get("percent_used") is None:
        unknowns.append("Memory usage unavailable on this platform.")
    else:
        deduct("memory", _band_points(memory["percent_used"], MEMORY_RULES),
               f"Memory is {memory['percent_used']:.0f}% used.")

    cpu = snapshot.get("cpu") or {}
    if cpu.get("percent_used") is None:
        unknowns.append("CPU utilisation unavailable on this platform.")
    else:
        deduct("cpu", _band_points(cpu["percent_used"], CPU_RULES),
               f"CPU is {cpu['percent_used']:.0f}% utilised.")

    # Processes and services.
    critical_points = 0
    noncritical_points = 0
    for item in list(snapshot.get("processes", [])) + list(snapshot.get("services", [])):
        label = f"{item.get('kind', 'check')} '{item.get('name', '?')}'"
        if item.get("status") == "unknown":
            unknowns.append(f"State of {label} could not be determined.")
        elif item.get("status") == "down":
            if item.get("critical"):
                points = min(CRITICAL_DOWN_POINTS, CRITICAL_DOWN_CAP - critical_points)
                critical_points += points
                deduct("critical-service", points, f"Critical {label} is down.")
            else:
                points = min(NONCRITICAL_DOWN_POINTS, NONCRITICAL_DOWN_CAP - noncritical_points)
                noncritical_points += points
                deduct("service", points, f"{label.capitalize()} is down.")

    # Network: DNS and TCP capped separately so one outage is not
    # counted twice for the same root cause.
    for kind, label in (("dns", "DNS"), ("tcp", "TCP")):
        kind_points = 0
        for check in snapshot.get("network", []):
            if check.get("kind") != kind or check.get("status") != "fail":
                continue
            points = min(NETWORK_FAIL_POINTS, NETWORK_FAIL_CAP - kind_points)
            kind_points += points
            target = check.get("host", "?")
            if kind == "tcp":
                target = f"{target}:{check.get('port', '?')}"
            deduct(kind, points, f"{label} check failed for {target}.")

    # Log errors.
    log = snapshot.get("log")
    if log is not None:
        if log.get("status") != "ok" or log.get("error_count") is None:
            unknowns.append(f"Log file {log.get('path', '?')} could not be scanned.")
        else:
            for minimum, points in LOG_RULES:
                if log["error_count"] >= minimum:
                    deduct("log", points,
                           f"Log contains {log['error_count']} error line(s).")
                    break

    total_deducted = sum(item["points"] for item in deductions)
    score = max(0, min(100, 100 - total_deducted))
    return {
        "score": score,
        "grade": grade_for(score),
        "total_deducted": total_deducted,
        "deductions": deductions,
        "unknowns": unknowns,
    }
