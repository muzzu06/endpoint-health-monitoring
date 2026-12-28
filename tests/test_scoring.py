"""Scoring tests: every deduction must be explainable and capped."""

import copy
import unittest

from endpoint_health.collector import demo_snapshot
from endpoint_health.scoring import grade_for, score_snapshot


def healthy_snapshot():
    return {
        "disk": [{"path": "/", "status": "ok", "percent_used": 40.0}],
        "cpu": {"status": "ok", "percent_used": 20.0},
        "memory": {"status": "ok", "percent_used": 45.0},
        "processes": [{"name": "sshd", "kind": "process", "critical": True, "status": "ok"}],
        "services": [],
        "network": [{"host": "example.com", "kind": "dns", "status": "ok"}],
        "log": {"path": "app.log", "status": "ok", "error_count": 0, "warning_count": 1},
    }


class TestScoring(unittest.TestCase):
    def test_healthy_scores_100_with_no_deductions(self):
        result = score_snapshot(healthy_snapshot())
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["grade"], "Healthy")
        self.assertEqual(result["deductions"], [])
        self.assertEqual(result["unknowns"], [])

    def test_demo_snapshot_scores_52_degraded(self):
        # disk 78% -5, memory 76% -5, critical process down -15,
        # non-critical service down -5, TCP fail -10, 7 log errors -8 = -48
        result = score_snapshot(demo_snapshot())
        self.assertEqual(result["score"], 52)
        self.assertEqual(result["grade"], "Degraded - action recommended")
        self.assertEqual(result["total_deducted"], 48)
        self.assertEqual(len(result["deductions"]), 6)
        for deduction in result["deductions"]:
            self.assertGreater(deduction["points"], 0)
            self.assertTrue(deduction["reason"])

    def test_disk_bands(self):
        for percent, points in ((69, 0), (70, 5), (85, 15), (95, 25)):
            snapshot = healthy_snapshot()
            snapshot["disk"][0]["percent_used"] = float(percent)
            self.assertEqual(score_snapshot(snapshot)["score"], 100 - points, percent)

    def test_critical_down_deductions_are_capped(self):
        snapshot = healthy_snapshot()
        snapshot["processes"] = [
            {"name": f"svc-{i}", "kind": "process", "critical": True, "status": "down"}
            for i in range(5)
        ]
        result = score_snapshot(snapshot)
        # 5 x 15 would be 75; the critical cap holds it to 30.
        self.assertEqual(result["total_deducted"], 30)
        self.assertEqual(result["score"], 70)

    def test_network_failures_capped_per_kind(self):
        snapshot = healthy_snapshot()
        snapshot["network"] = [
            {"host": f"h{i}.invalid", "kind": "dns", "status": "fail"} for i in range(4)
        ] + [
            {"host": "h.invalid", "port": 443, "kind": "tcp", "status": "fail"}
        ]
        result = score_snapshot(snapshot)
        self.assertEqual(result["total_deducted"], 20 + 10)  # DNS cap 20 + one TCP 10

    def test_unknown_checks_cost_nothing_but_are_listed(self):
        snapshot = healthy_snapshot()
        snapshot["cpu"] = {"status": "unknown", "percent_used": None}
        snapshot["memory"] = {"status": "unknown", "percent_used": None}
        snapshot["processes"] = [
            {"name": "sshd", "kind": "process", "critical": True, "status": "unknown"}
        ]
        result = score_snapshot(snapshot)
        self.assertEqual(result["score"], 100)
        self.assertEqual(len(result["unknowns"]), 3)

    def test_log_error_bands(self):
        for errors, points in ((0, 0), (1, 3), (5, 8), (25, 15)):
            snapshot = healthy_snapshot()
            snapshot["log"]["error_count"] = errors
            self.assertEqual(score_snapshot(snapshot)["score"], 100 - points, errors)

    def test_score_never_below_zero(self):
        snapshot = copy.deepcopy(healthy_snapshot())
        snapshot["disk"] = [
            {"path": f"/d{i}", "status": "ok", "percent_used": 99.0} for i in range(3)
        ]
        snapshot["memory"]["percent_used"] = 99.0
        snapshot["cpu"]["percent_used"] = 99.0
        snapshot["processes"] = [
            {"name": f"c{i}", "kind": "process", "critical": True, "status": "down"}
            for i in range(3)
        ] + [
            {"name": f"n{i}", "kind": "service", "critical": False, "status": "down"}
            for i in range(3)
        ]
        snapshot["network"] = [
            {"host": "a.invalid", "kind": "dns", "status": "fail"},
            {"host": "b.invalid", "kind": "dns", "status": "fail"},
            {"host": "a.invalid", "port": 1, "kind": "tcp", "status": "fail"},
            {"host": "b.invalid", "port": 2, "kind": "tcp", "status": "fail"},
        ]
        snapshot["log"]["error_count"] = 50
        result = score_snapshot(snapshot)
        self.assertGreaterEqual(result["score"], 0)
        self.assertEqual(result["grade"], "Critical - act now")

    def test_grades(self):
        self.assertEqual(grade_for(100), "Healthy")
        self.assertEqual(grade_for(80), "Good - keep an eye on it")
        self.assertEqual(grade_for(60), "Degraded - action recommended")
        self.assertEqual(grade_for(10), "Critical - act now")


if __name__ == "__main__":
    unittest.main()
