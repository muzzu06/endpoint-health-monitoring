"""Collector tests. Network and OS access are mocked/injected throughout:
no test here touches a real network, service, or process list."""

import socket
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest.mock import MagicMock

from endpoint_health.collector import (
    check_dns,
    check_processes,
    check_services,
    check_tcp,
    demo_snapshot,
    get_cpu_usage,
    get_disk_usage,
    get_memory_usage,
    scan_log,
)

DiskUsage = namedtuple("DiskUsage", ["total", "used", "free"])


class TestDisk(unittest.TestCase):
    def test_percent_used(self):
        result = get_disk_usage("/", disk_usage_fn=lambda _: DiskUsage(200, 150, 50))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["percent_used"], 75.0)
        self.assertEqual(result["free_bytes"], 50)

    def test_unreadable_path_is_unknown_not_crash(self):
        def boom(_):
            raise OSError("no such path")

        result = get_disk_usage("/nope", disk_usage_fn=boom)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("no such path", result["error"])


class TestCpuMemory(unittest.TestCase):
    def test_memory_from_meminfo(self):
        meminfo = {"MemTotal": 16_000, "MemAvailable": 4_000}
        result = get_memory_usage(meminfo_reader=lambda: meminfo)
        self.assertEqual(result["percent_used"], 75.0)
        self.assertEqual(result["used_bytes"], 12_000)

    def test_memory_unknown_when_unavailable(self):
        result = get_memory_usage(meminfo_reader=lambda: None)
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["percent_used"])

    def test_cpu_percent_from_two_samples(self):
        samples = iter([(800, 1000), (900, 1200)])  # idle +100 of total +200 -> 50% busy
        result = get_cpu_usage(
            sample_seconds=0,
            cpu_times_reader=lambda: next(samples),
            sleep_fn=lambda _: None,
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["percent_used"], 50.0)

    def test_cpu_unknown_when_unavailable(self):
        result = get_cpu_usage(cpu_times_reader=lambda: None, sleep_fn=lambda _: None)
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["percent_used"])


class TestProcessesAndServices(unittest.TestCase):
    def test_process_running_and_missing(self):
        results = check_processes(
            [{"name": "sshd", "critical": True}, {"name": "agent", "critical": True}],
            process_lister=lambda: {"sshd", "cron"},
        )
        self.assertEqual([r["status"] for r in results], ["ok", "down"])
        self.assertTrue(all(r["critical"] for r in results))

    def test_process_list_unavailable_is_unknown(self):
        results = check_processes([{"name": "sshd"}], process_lister=lambda: None)
        self.assertEqual(results[0]["status"], "unknown")

    def test_service_states(self):
        states = {"ssh": "active", "cups": "inactive", "mystery": None}
        results = check_services(
            [{"name": name} for name in states],
            service_checker=lambda name: states[name],
        )
        self.assertEqual([r["status"] for r in results], ["ok", "down", "unknown"])


class TestNetworkMocked(unittest.TestCase):
    def test_dns_success(self):
        resolver = MagicMock(
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 0))]
        )
        result = check_dns("example.com", resolver=resolver)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["addresses"], ["93.184.215.14"])
        resolver.assert_called_once_with("example.com", None)

    def test_dns_failure(self):
        resolver = MagicMock(side_effect=socket.gaierror("Name or service not known"))
        result = check_dns("nope.invalid", resolver=resolver)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["addresses"], [])

    def test_tcp_success_closes_connection(self):
        connection = MagicMock()
        connector = MagicMock(return_value=connection)
        result = check_tcp("example.com", 443, timeout_seconds=2.5, connector=connector)
        self.assertEqual(result["status"], "ok")
        connector.assert_called_once_with(("example.com", 443), timeout=2.5)
        connection.close.assert_called_once()

    def test_tcp_timeout_is_fail_with_timeout_recorded(self):
        connector = MagicMock(side_effect=TimeoutError("timed out"))
        result = check_tcp("10.0.0.1", 8443, timeout_seconds=1.0, connector=connector)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["timeout_seconds"], 1.0)
        self.assertIn("timed out", result["detail"])

    def test_tcp_connection_refused(self):
        connector = MagicMock(side_effect=ConnectionRefusedError("refused"))
        result = check_tcp("127.0.0.1", 9, connector=connector)
        self.assertEqual(result["status"], "fail")


class TestLogScan(unittest.TestCase):
    def test_counts_errors_and_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "app.log"
            log.write_text(
                "INFO started\nWARN disk filling\nERROR sync failed\n"
                "CRITICAL agent stopped\nWARNING retrying\nINFO done\n",
                encoding="utf-8",
            )
            result = scan_log(str(log))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["error_count"], 2)
        self.assertEqual(result["warning_count"], 2)
        self.assertIn("CRITICAL agent stopped", result["recent_errors"][-1])

    def test_missing_log_is_unknown(self):
        result = scan_log("/definitely/not/here.log")
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["error_count"])

    def test_sample_log_matches_demo_snapshot(self):
        sample = Path(__file__).resolve().parents[1] / "sample_data" / "sample.log"
        result = scan_log(str(sample))
        demo_log = demo_snapshot()["log"]
        self.assertEqual(result["error_count"], demo_log["error_count"])
        self.assertEqual(result["warning_count"], demo_log["warning_count"])


class TestDemoSnapshot(unittest.TestCase):
    def test_demo_is_deterministic_and_labelled(self):
        first, second = demo_snapshot(), demo_snapshot()
        self.assertEqual(first, second)
        self.assertEqual(first["mode"], "demo")
        self.assertIn("fictional", first["platform"])


if __name__ == "__main__":
    unittest.main()
