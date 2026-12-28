"""Report rendering and CLI tests (demo mode + snapshot import)."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from endpoint_health.cli import main
from endpoint_health.collector import demo_snapshot
from endpoint_health.report import build_report, render_html, render_json, write_reports


class TestReport(unittest.TestCase):
    def test_build_report_shape(self):
        report = build_report(demo_snapshot())
        self.assertEqual(report["score"], 52)
        self.assertEqual(report["mode"], "demo")
        self.assertIn("disk", report["checks"])
        self.assertTrue(report["deductions"])

    def test_json_round_trip(self):
        report = build_report(demo_snapshot())
        parsed = json.loads(render_json(report))
        self.assertEqual(parsed["hostname"], "demo-endpoint-01")
        self.assertEqual(parsed["score"], 52)

    def test_html_is_self_contained_and_shows_reasons(self):
        page = render_html(build_report(demo_snapshot()))
        self.assertIn("demo-endpoint-01", page)
        self.assertIn("52", page)
        self.assertIn("endpoint-agent", page)
        self.assertIn("fictional sample data", page)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)

    def test_html_escapes_untrusted_values(self):
        snapshot = demo_snapshot()
        snapshot["hostname"] = "<script>alert(1)</script>"
        page = render_html(build_report(snapshot))
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_write_reports_creates_both_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            written = write_reports(build_report(demo_snapshot()), tmp)
            names = sorted(path.name for path in written)
            self.assertEqual(names, ["endpoint-health.html", "endpoint-health.json"])
            for path in written:
                self.assertTrue(path.is_file())
                self.assertGreater(path.stat().st_size, 0)


class TestCli(unittest.TestCase):
    def run_cli(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_demo_mode_writes_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = self.run_cli(["--demo", "--output-dir", tmp])
            self.assertEqual(code, 0)
            self.assertIn("52/100", out)
            report = json.loads((Path(tmp) / "endpoint-health.json").read_text())
            self.assertEqual(report["score"], 52)
            self.assertTrue((Path(tmp) / "endpoint-health.html").is_file())

    def test_fail_under_returns_exit_code_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = self.run_cli(
                ["--demo", "--output-dir", tmp, "--format", "json", "--fail-under", "75"]
            )
            self.assertEqual(code, 2)
            self.assertIn("below --fail-under", err)
            self.assertFalse((Path(tmp) / "endpoint-health.html").exists())

    def test_snapshot_import_scores_windows_style_export(self):
        # Shape produced by scripts/Get-EndpointHealth.ps1 on Windows.
        snapshot = {
            "mode": "live",
            "hostname": "LAB-PC-01",
            "platform": "Microsoft Windows 11 Pro",
            "generated_at": "2026-01-15T09:00:00Z",
            "disk": [{"path": "C:", "status": "ok", "total_bytes": 100,
                      "used_bytes": 92, "free_bytes": 8, "percent_used": 92.0}],
            "cpu": {"status": "ok", "percent_used": 30.0, "cpu_count": 8},
            "memory": {"status": "ok", "percent_used": 50.0,
                       "total_bytes": 100, "used_bytes": 50},
            "processes": [],
            "services": [{"name": "WinDefend", "kind": "service",
                          "critical": True, "status": "ok", "detail": "Running."}],
            "network": [],
            "log": {"path": "Windows Event Log (System, Application)", "status": "ok",
                    "error_count": 2, "warning_count": None, "recent_errors": [],
                    "detail": "2 Critical/Error event(s)."},
        }
        with tempfile.TemporaryDirectory() as tmp:
            snapshot_path = Path(tmp) / "snapshot.json"
            snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
            code, out, _ = self.run_cli(
                ["--snapshot", str(snapshot_path), "--output-dir", tmp]
            )
            self.assertEqual(code, 0)
            # Disk 92% -> -25, 2 log errors -> -3, total 72.
            self.assertIn("72/100", out)

    def test_bad_config_path_fails_cleanly(self):
        code, _, err = self.run_cli(["--config", "/no/such/config.json"])
        self.assertEqual(code, 1)
        self.assertIn("could not load config", err)


if __name__ == "__main__":
    unittest.main()
