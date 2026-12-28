"""Command-line interface.

Examples:
    python3 -m endpoint_health --demo --output-dir reports
    python3 -m endpoint_health --config config.example.json --output-dir reports
    python3 -m endpoint_health --disk-path / --process sshd --dns-host example.com \
        --tcp example.com:443 --log-file sample_data/sample.log --fail-under 75
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from .collector import collect, demo_snapshot
from .report import build_report, render_json, write_reports

DEFAULT_CONFIG: dict[str, Any] = {
    "disk_paths": ["/"],
    "processes": [],
    "services": [],
    "network": {"dns": [], "tcp": []},
    "log_file": None,
    "cpu_sample_seconds": 0.2,
}


def load_config(path: Optional[str]) -> dict[str, Any]:
    config = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if path:
        loaded = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("Config file must contain a JSON object.")
        config.update(loaded)
    return config


def _parse_tcp(value: str) -> dict[str, Any]:
    host, separator, port = value.rpartition(":")
    if not separator or not host or not port.isdigit():
        raise argparse.ArgumentTypeError(f"TCP target must be host:port, got {value!r}")
    return {"host": host, "port": int(port)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="endpoint-health",
        description="Collect endpoint health checks and write a scored JSON/HTML report.",
    )
    parser.add_argument("--demo", action="store_true",
                        help="Use deterministic fictional sample data instead of live checks.")
    parser.add_argument("--config", metavar="PATH", help="JSON config file (see config.example.json).")
    parser.add_argument("--snapshot", metavar="PATH",
                        help="Score an existing snapshot JSON instead of collecting live "
                             "(e.g. one exported by scripts/Get-EndpointHealth.ps1 on Windows).")
    parser.add_argument("--output-dir", default="reports", help="Directory for report files (default: reports).")
    parser.add_argument("--format", choices=("json", "html", "both"), default="both",
                        help="Report format(s) to write (default: both).")
    parser.add_argument("--disk-path", action="append", dest="disk_paths", metavar="PATH",
                        help="Disk path to check; repeatable. Overrides config disk_paths.")
    parser.add_argument("--process", action="append", dest="processes", metavar="NAME",
                        help="Process that should be running; repeatable.")
    parser.add_argument("--critical-process", action="append", dest="critical_processes", metavar="NAME",
                        help="Critical process that should be running; repeatable.")
    parser.add_argument("--service", action="append", dest="services", metavar="NAME",
                        help="systemd service that should be active; repeatable.")
    parser.add_argument("--critical-service", action="append", dest="critical_services", metavar="NAME",
                        help="Critical systemd service that should be active; repeatable.")
    parser.add_argument("--dns-host", action="append", dest="dns_hosts", metavar="HOST",
                        help="Hostname to resolve; repeatable.")
    parser.add_argument("--tcp", action="append", dest="tcp_targets", type=_parse_tcp, metavar="HOST:PORT",
                        help="TCP target to connect to; repeatable.")
    parser.add_argument("--tcp-timeout", type=float, default=3.0,
                        help="TCP connect timeout in seconds (default: 3).")
    parser.add_argument("--log-file", metavar="PATH", help="Text log file to scan for ERROR/WARN lines.")
    parser.add_argument("--print-json", action="store_true", help="Also print the JSON report to stdout.")
    parser.add_argument("--fail-under", type=int, metavar="SCORE",
                        help="Exit with code 2 if the health score is below SCORE "
                             "(useful for scheduled checks / RMM-style automation).")
    return parser


def apply_cli_overrides(config: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    if args.disk_paths:
        config["disk_paths"] = args.disk_paths
    processes = [{"name": name, "critical": False} for name in (args.processes or [])]
    processes += [{"name": name, "critical": True} for name in (args.critical_processes or [])]
    if processes:
        config["processes"] = processes
    services = [{"name": name, "critical": False} for name in (args.services or [])]
    services += [{"name": name, "critical": True} for name in (args.critical_services or [])]
    if services:
        config["services"] = services
    network = config.setdefault("network", {"dns": [], "tcp": []})
    if args.dns_hosts:
        network["dns"] = [{"host": host} for host in args.dns_hosts]
    if args.tcp_targets:
        network["tcp"] = [
            {**target, "timeout_seconds": args.tcp_timeout} for target in args.tcp_targets
        ]
    if args.log_file:
        config["log_file"] = args.log_file
    return config


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = apply_cli_overrides(load_config(args.config), args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: could not load config: {exc}", file=sys.stderr)
        return 1

    if args.demo:
        snapshot = demo_snapshot()
    elif args.snapshot:
        try:
            snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
            if not isinstance(snapshot, dict):
                raise ValueError("Snapshot file must contain a JSON object.")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"error: could not load snapshot: {exc}", file=sys.stderr)
            return 1
    else:
        snapshot = collect(config)
    report = build_report(snapshot)
    formats = ("json", "html") if args.format == "both" else (args.format,)
    written = write_reports(report, args.output_dir, formats)

    print(f"{report['hostname']}: health score {report['score']}/100 ({report['grade']})")
    for item in report["deductions"]:
        print(f"  -{item['points']:>2}  {item['reason']}")
    for unknown in report["unknowns"]:
        print(f"  ?    {unknown}")
    for path in written:
        print(f"Wrote {path}")
    if args.print_json:
        print(render_json(report))

    if args.fail_under is not None and report["score"] < args.fail_under:
        print(f"Score {report['score']} is below --fail-under {args.fail_under}.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
