#!/usr/bin/env python3
"""Unit tests for monitor.py using a fake /proc directory (Linux not required
for the calculation tests; the live-run test is skipped off Linux).

Run:  python3 -m unittest discover -s tests -v      (from system-health-monitor/)
"""
import argparse
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)
import monitor  # noqa: E402


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class FakeProc(unittest.TestCase):
    def setUp(self):
        self.proc = tempfile.mkdtemp()
        self._patch = mock.patch.object(monitor, "PROC", self.proc)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        shutil.rmtree(self.proc, ignore_errors=True)

    def stat(self, line):
        write(os.path.join(self.proc, "stat"), line + "\n")


class Cpu(FakeProc):
    def test_busy_percent_from_two_samples(self):
        # user nice system idle iowait irq softirq steal guest guest_nice
        samples = iter(["cpu 100 0 100 700 100 0 0 0 0 0", "cpu 200 0 200 800 100 0 0 0 0 0"])
        self.stat(next(samples))
        calls = []

        def fake_sleep(_):
            calls.append(1)
            self.stat(next(samples))
        with mock.patch.object(monitor.time, "sleep", fake_sleep):
            # delta: total 300, idle 100 -> 66.7% busy
            self.assertEqual(monitor.cpu_percent(1), 66.7)

    def test_guest_time_is_not_double_counted(self):
        # guest (50) is already inside user, so total must be the first 8 fields only
        self.stat("cpu 100 0 0 100 0 0 0 0 50 0")
        idle, total = monitor.read_cpu_times()
        self.assertEqual((idle, total), (100, 200))

    def test_iowait_counts_as_idle(self):
        self.stat("cpu 10 0 10 50 30 0 0 0 0 0")
        self.assertEqual(monitor.read_cpu_times()[0], 80)

    def test_no_elapsed_time_returns_zero(self):
        self.stat("cpu 1 1 1 1 1 0 0 0 0 0")
        with mock.patch.object(monitor.time, "sleep", lambda s: None):
            self.assertEqual(monitor.cpu_percent(0), 0.0)

    def test_bad_format_raises(self):
        self.stat("garbage")
        with self.assertRaises(ValueError):
            monitor.read_cpu_times()


class Memory(FakeProc):
    def test_uses_memavailable(self):
        write(os.path.join(self.proc, "meminfo"),
              "MemTotal:       8192000 kB\nMemFree:         100000 kB\nMemAvailable:   2048000 kB\n")
        pct, total_mb, used_mb = monitor.memory_percent()
        self.assertEqual((pct, total_mb, used_mb), (75.0, 8000, 6000))

    def test_old_kernel_without_memavailable(self):
        write(os.path.join(self.proc, "meminfo"),
              "MemTotal: 1000 kB\nMemFree: 100 kB\nBuffers: 100 kB\nCached: 300 kB\n")
        self.assertEqual(monitor.memory_percent()[0], 50.0)

    def test_missing_total_raises(self):
        write(os.path.join(self.proc, "meminfo"), "MemFree: 1 kB\n")
        with self.assertRaises(ValueError):
            monitor.memory_percent()


class Disk(unittest.TestCase):
    def test_percent_matches_df_semantics(self):
        # 100 total, 50 used, 40 available to users (10 reserved for root): df shows 56%, not 50%
        usage = shutil._ntuple_diskusage(100, 50, 40)
        with mock.patch.object(monitor.shutil, "disk_usage", return_value=usage):
            self.assertEqual(monitor.disk_percent("/"), 55.6)

    def test_missing_path_raises_oserror(self):
        with self.assertRaises(OSError):
            monitor.disk_percent("/definitely/not/here")


class Processes(FakeProc):
    def test_counts_states_and_names(self):
        write(os.path.join(self.proc, "1", "stat"), "1 (init) S 0 1 1\n")
        write(os.path.join(self.proc, "2", "stat"), "2 (my (weird) proc) R 1 2 2\n")
        write(os.path.join(self.proc, "3", "stat"), "3 (defunct) Z 1 3 3\n")
        write(os.path.join(self.proc, "notapid", "stat"), "x\n")
        write(os.path.join(self.proc, "4", "stat"), "broken\n")   # malformed: skipped, no crash
        total, running, zombies, names = monitor.process_stats()
        self.assertEqual((total, running, zombies), (3, 1, 1))
        self.assertIn("my (weird) proc", names)

    def test_long_names_match_truncated_comm(self):
        names = {"systemd-resolve"}   # kernel keeps only 15 chars of "systemd-resolved"
        self.assertTrue(monitor.process_running("systemd-resolved", names))
        self.assertFalse(monitor.process_running("nginx", names))


class RunCheck(FakeProc):
    def setUp(self):
        super().setUp()
        self.stat("cpu 100 0 100 700 100 0 0 0 0 0")
        write(os.path.join(self.proc, "meminfo"), "MemTotal: 1000 kB\nMemAvailable: 500 kB\n")
        write(os.path.join(self.proc, "1", "stat"), "1 (sshd) S 0 1 1\n")
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test-run-check")
        self.logger.handlers = [logging.StreamHandler(self.stream)]
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        self.sleep = mock.patch.object(monitor.time, "sleep", lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()
        super().tearDown()

    def cfg(self, **over):
        c = json.loads(json.dumps(monitor.DEFAULTS))
        c["disk_paths"] = ["/"]
        c.update(over)
        return c

    def test_healthy(self):
        c = self.cfg()
        c["thresholds"].update(memory_percent=90, disk_percent=100, cpu_percent=100)
        self.assertEqual(monitor.run_check(c, self.logger), [])
        self.assertIn("HEALTHY", self.stream.getvalue())

    def test_memory_threshold_alert(self):
        c = self.cfg()
        c["thresholds"].update(memory_percent=40, disk_percent=100, cpu_percent=100)   # memory is 50%
        alerts = monitor.run_check(c, self.logger)
        self.assertEqual(len(alerts), 1)
        self.assertIn("Memory 50.0%", alerts[0])
        self.assertIn("ALERT", self.stream.getvalue())

    def test_threshold_is_strictly_greater_than(self):
        c = self.cfg()
        c["thresholds"].update(memory_percent=50, disk_percent=100, cpu_percent=100)   # exactly equal: ok
        self.assertEqual(monitor.run_check(c, self.logger), [])

    def test_process_count_alert(self):
        c = self.cfg()
        c["thresholds"].update(memory_percent=100, disk_percent=100, cpu_percent=100, process_count=0)
        self.assertTrue(any("Processes" in a for a in monitor.run_check(c, self.logger)))

    def test_required_process_missing_and_present(self):
        c = self.cfg(required_processes=["sshd", "nginx"])
        c["thresholds"].update(memory_percent=100, disk_percent=100, cpu_percent=100)
        alerts = monitor.run_check(c, self.logger)
        self.assertEqual(alerts, ["Required process 'nginx' is NOT running"])

    def test_bad_disk_path_does_not_stop_other_checks(self):
        c = self.cfg(disk_paths=["/no/such/path", "/"])
        c["thresholds"].update(memory_percent=100, disk_percent=100, cpu_percent=100)
        alerts = monitor.run_check(c, self.logger)
        self.assertEqual(len(alerts), 1)
        self.assertIn("/no/such/path", alerts[0])
        self.assertIn("Memory", self.stream.getvalue())

    def test_unreadable_proc_becomes_alert_not_crash(self):
        os.remove(os.path.join(self.proc, "meminfo"))
        alerts = monitor.run_check(self.cfg(), self.logger)
        self.assertTrue(any("Cannot read memory" in a for a in alerts))


class ConfigValidation(unittest.TestCase):
    def args(self, **kw):
        base = dict(config=None, interval=None, log_file=None, cpu_threshold=None,
                    mem_threshold=None, disk_threshold=None, proc_threshold=None)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_shipped_config_is_valid(self):
        cfg = monitor.load_config(self.args(config=os.path.join(ROOT, "config.json")))
        self.assertEqual(cfg["thresholds"]["cpu_percent"], 80)

    def test_cli_overrides_file(self):
        cfg = monitor.load_config(self.args(config=os.path.join(ROOT, "config.json"), mem_threshold=55.0))
        self.assertEqual(cfg["thresholds"]["memory_percent"], 55.0)

    def test_invalid_values_rejected(self):
        bad = [dict(cpu_threshold=-1), dict(cpu_threshold=101), dict(interval=0)]
        for kw in bad:
            with self.assertRaises(ValueError, msg=str(kw)):
                monitor.load_config(self.args(**kw))

    def test_bad_file_rejected(self):
        for content in ("{not json", "[]", '{"thresholds": 5}', '{"disk_paths": "/"}', '{"bogus": 1}',
                        '{"thresholds": {"cpu": 5}}'):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                f.write(content)
            try:
                with self.assertRaises(ValueError, msg=content):
                    monitor.load_config(self.args(config=f.name))
            finally:
                os.remove(f.name)

    def test_missing_file_rejected(self):
        with self.assertRaises(ValueError):
            monitor.load_config(self.args(config="/no/such/config.json"))



class Thresholds(unittest.TestCase):
    """Each metric is validated on its own with CONTROLLED values (collectors are
    mocked), so results never depend on the real machine's load or disk."""

    CALM = dict(cpu=10.0, mem=(10.0, 1000, 100), disk=10.0, procs=(50, 1, 0, {"sshd"}))

    def run_with(self, **override):
        v = dict(self.CALM, **override)
        cfg = json.loads(json.dumps(monitor.DEFAULTS))   # thresholds 80/80/80/400
        cfg["disk_paths"] = ["/"]
        stream = io.StringIO()
        logger = logging.getLogger("test-thresholds")
        logger.handlers = [logging.StreamHandler(stream)]
        logger.setLevel(logging.INFO)
        logger.propagate = False
        with mock.patch.object(monitor, "cpu_percent", return_value=v["cpu"]), \
                mock.patch.object(monitor, "memory_percent", return_value=v["mem"]), \
                mock.patch.object(monitor, "disk_percent", return_value=v["disk"]), \
                mock.patch.object(monitor, "process_stats", return_value=v["procs"]):
            return monitor.run_check(cfg, logger), stream.getvalue()

    def test_all_below_thresholds_is_healthy(self):
        alerts, out = self.run_with()
        self.assertEqual(alerts, [])
        self.assertIn("HEALTHY", out)

    def test_cpu_alone(self):
        alerts, _ = self.run_with(cpu=80.1)
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0].startswith("CPU 80.1%"))

    def test_memory_alone(self):
        alerts, _ = self.run_with(mem=(95.0, 1000, 950))
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0].startswith("Memory 95.0%"))

    def test_disk_alone(self):
        alerts, out = self.run_with(disk=92.5)
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0].startswith("Disk / 92.5%"))
        self.assertIn("ALERT: Disk / 92.5%", out)

    def test_process_count_alone(self):
        alerts, _ = self.run_with(procs=(401, 1, 0, {"sshd"}))
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0].startswith("Processes 401 total"))

    def test_exactly_at_threshold_is_not_an_alert(self):
        alerts, _ = self.run_with(cpu=80.0, mem=(80.0, 1000, 800), disk=80.0, procs=(400, 1, 0, set()))
        self.assertEqual(alerts, [])

    def test_all_four_breached_gives_four_alerts(self):
        alerts, _ = self.run_with(cpu=99.0, mem=(99.0, 1000, 990), disk=99.0, procs=(999, 1, 0, set()))
        self.assertEqual(len(alerts), 4)

    def test_main_exit_code_and_log_with_forced_alerts(self):
        """Deterministic replacement for the old live-system 'forced alerts' test:
        the disk really is reported as 55.5%, so a 50% threshold must alert."""
        log = tempfile.mktemp(suffix=".log")
        out = io.StringIO()
        with mock.patch.object(monitor, "cpu_percent", return_value=10.0), \
                mock.patch.object(monitor, "memory_percent", return_value=(60.0, 1000, 600)), \
                mock.patch.object(monitor, "disk_percent", return_value=55.5), \
                mock.patch.object(monitor, "process_stats", return_value=(50, 1, 0, set())), \
                mock.patch.object(monitor.sys, "stdout", out):
            code = monitor.main(["--once", "--log-file", log, "--mem-threshold", "50", "--disk-threshold", "50"])
        try:
            with open(log) as f:
                logged = f.read()
        finally:
            for h in list(logging.getLogger("system-health").handlers):
                h.close()
            if os.path.exists(log):
                os.remove(log)
        self.assertEqual(code, 1)
        self.assertIn("[WARNING] ALERT: Memory 60.0%", out.getvalue())
        self.assertIn("[WARNING] ALERT: Disk / 55.5%", logged)
        self.assertNotIn("ALERT: CPU", logged)


@unittest.skipUnless(sys.platform.startswith("linux"), "needs Linux /proc")
class LiveRun(unittest.TestCase):
    def run_monitor(self, *args):
        log = tempfile.mktemp(suffix=".log")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "monitor.py"), "--once", "--log-file", log, *args],
                           capture_output=True, text=True, timeout=60)
        text = ""
        if os.path.exists(log):
            with open(log) as f:
                text = f.read()
            os.remove(log)
        return r.returncode, r.stdout, text

    def test_real_system_healthy_with_lenient_thresholds(self):
        code, out, log = self.run_monitor("--cpu-threshold", "100", "--mem-threshold", "100",
                                          "--disk-threshold", "100", "--proc-threshold", "100000")
        self.assertEqual(code, 0, out)
        self.assertIn("HEALTHY", out)
        self.assertRegex(log.splitlines()[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \[INFO\]")   # timestamped

    def test_bad_config_exits_2(self):
        code, _, _ = self.run_monitor("-c", "/no/such.json")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
