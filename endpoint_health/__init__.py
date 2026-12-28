"""Endpoint health monitoring: stdlib collector, scoring and reports."""

from .collector import collect, demo_snapshot
from .report import build_report, render_html, render_json, write_reports
from .scoring import score_snapshot

__all__ = [
    "build_report",
    "collect",
    "demo_snapshot",
    "render_html",
    "render_json",
    "score_snapshot",
    "write_reports",
]

__version__ = "1.0.0"
