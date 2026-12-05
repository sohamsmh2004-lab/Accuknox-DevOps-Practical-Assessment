#!/usr/bin/env python3
"""Linux system health monitor.

Checks CPU, memory, disk usage and running processes against configurable
thresholds. Alerts go to the console AND a log file, each with a timestamp.
Uses only the Python standard library (reads /proc directly).

Exit codes: 0 = healthy, 1 = at least one alert (with --once/--count),
            2 = configuration or runtime error.
"""
import argparse
import json
import logging
import logging.handlers
import os
import shutil
import sys
import time
from datetime import datetime

PROC = "/proc"          # a variable so unit tests can point it at a fake /proc
COMM_MAX = 15           # the kernel truncates process names (comm) to 15 characters

DEFAULTS = {
    "thresholds": {"cpu_percent": 80, "memory_percent": 80,
                   "disk_percent": 80, "process_count": 400},
    "disk_paths": ["/"],
    "required_processes": [],
    "cpu_sample_seconds": 1.0,
    "interval_seconds": 30,
    "log_file": "system_health.log",
}


# ----------------------------- data collection -----------------------------
def read_cpu_times():
    """Return (idle_all, total) jiffies from the first line of /proc/stat.

    Fields: user nice system idle iowait irq softirq steal guest guest_nice.
    guest/guest_nice are ALREADY counted inside user/nice, so only the first
    eight fields are summed (summing all ten would count guest time twice).
    """
    with open(f"{PROC}/stat") as f:
        parts = f.readline().split()
    values = [int(x) for x in parts[1:9]]
    if len(values) < 4:
        raise ValueError("unexpected /proc/stat format")
    idle = values[3] + (values[4] if len(values) > 4 else 0)  # idle + iowait
    return idle, sum(values)


def cpu_percent(sample_seconds):
    """CPU busy % measured over `sample_seconds`."""
    idle1, total1 = read_cpu_times()
    time.sleep(sample_seconds)
    idle2, total2 = read_cpu_times()
    total_delta = total2 - total1
    if total_delta <= 0:
        return 0.0
    return round(100.0 * (1 - (idle2 - idle1) / total_delta), 1)


def memory_percent():
    """Used memory % = (MemTotal - MemAvailable) / MemTotal."""
    info = {}
    with open(f"{PROC}/meminfo") as f:
        for line in f:
            key, _, rest = line.partition(":")
            if rest.split():
                info[key] = int(rest.split()[0])  # kB
    total = info.get("MemTotal", 0)
    if total <= 0:
        raise ValueError("MemTotal missing in /proc/meminfo")
    if "MemAvailable" in info:
        available = info["MemAvailable"]
    else:  # kernels older than 3.14 have no MemAvailable: estimate it
        available = info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0)
    return round(100.0 * (total - available) / total, 1), total // 1024, (total - available) // 1024


def disk_percent(path):
    """Used % the way `df` reports it: used / (used + space available to users).

    Using used/total would under-report on ext4, where ~5% of blocks are
    reserved for root and can never be used by normal processes.
    """
    usage = shutil.disk_usage(path)
    denominator = usage.used + usage.free
    if denominator <= 0:
        return 0.0
    return round(100.0 * usage.used / denominator, 1)


def process_stats():
    """Count processes by state by reading /proc/<pid>/stat."""
    total = running = zombies = 0
    names = set()
    for entry in os.listdir(PROC):
        if not entry.isdigit():
            continue
        try:
            with open(f"{PROC}/{entry}/stat") as f:
                data = f.read()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue  # process ended while we were scanning
        # format: pid (comm) state ...  -- comm may contain spaces/parens
        try:
            comm = data[data.index("(") + 1:data.rindex(")")]
            state = data[data.rindex(")") + 2]
        except (ValueError, IndexError):
            continue  # malformed or half-written entry
        total += 1
        names.add(comm)
        if state == "R":
            running += 1
        elif state == "Z":
            zombies += 1
    return total, running, zombies, names


# --------------------------------- logging ---------------------------------
def setup_logger(log_file):
    logger = logging.getLogger("system-health")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for h in list(logger.handlers):      # no duplicate lines if called twice
        logger.removeHandler(h)
        h.close()
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s",
                            "%Y-%m-%d %H:%M:%S")
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    logger.addHandler(console)
    try:
        # rotate at 1 MB, keep 3 old files, so a long-running monitor cannot fill the disk
        fh = logging.handlers.RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3)
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError as exc:
        print(f"WARNING: cannot write log file {log_file!r}: {exc}", file=sys.stderr)
    return logger


# ---------------------------------- logic ----------------------------------
def process_running(name, names):
    """True if `name` matches a running process. Compares the first 15
    characters, because that is all the kernel keeps of a process name."""
    return name[:COMM_MAX] in names


def run_check(cfg, logger):
    """Run one monitoring cycle. Returns the list of alert messages.

    Each metric is collected on its own: if one cannot be read (for example
    a path that does not exist) it raises an alert and the others still run.
    """
    th = cfg["thresholds"]
    alerts = []
    rows = []   # (metric, value text, limit text, breached?)

    try:
        cpu = cpu_percent(cfg["cpu_sample_seconds"])
        rows.append(("CPU", f"{cpu}%", f"{th['cpu_percent']}%", cpu > th["cpu_percent"]))
    except (OSError, ValueError) as exc:
        alerts.append(f"Cannot read CPU usage: {exc}")
    try:
        mem, mem_total_mb, mem_used_mb = memory_percent()
        rows.append(("Memory", f"{mem}% ({mem_used_mb}/{mem_total_mb} MB)",
                     f"{th['memory_percent']}%", mem > th["memory_percent"]))
    except (OSError, ValueError, KeyError) as exc:
        alerts.append(f"Cannot read memory usage: {exc}")
    for path in cfg["disk_paths"]:
        try:
            d = disk_percent(path)
            rows.append((f"Disk {path}", f"{d}%", f"{th['disk_percent']}%", d > th["disk_percent"]))
        except OSError as exc:
            alerts.append(f"Cannot read disk usage for {path}: {exc}")
    names = set()
    try:
        total, running, zombies, names = process_stats()
        rows.append(("Processes", f"{total} total, {running} running, {zombies} zombie",
                     str(th["process_count"]), total > th["process_count"]))
    except OSError as exc:
        alerts.append(f"Cannot read process list: {exc}")

    for metric, value, limit, breached in rows:
        if breached:
            alerts.append(f"{metric} {value} exceeds threshold {limit}")
    missing = [p for p in cfg["required_processes"] if not process_running(p, names)]
    for proc in missing:
        alerts.append(f"Required process '{proc}' is NOT running")

    logger.info("--- Health report ---")
    for metric, value, limit, breached in rows:
        logger.info("%-12s %-40s threshold %-6s %s", metric, value, limit,
                    "ALERT" if breached else "ok")
    for proc in cfg["required_processes"]:
        logger.info("%-12s %-40s %s", "Process", proc,
                    "ALERT: missing" if proc in missing else "running")
    for msg in alerts:
        logger.warning("ALERT: %s", msg)
    if not alerts:
        logger.info("Status: HEALTHY - no thresholds exceeded")
    return alerts


def validate_config(cfg):
    """Raise ValueError with a clear message if the configuration is unusable."""
    unknown = set(cfg) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown config key(s): {sorted(unknown)}")
    unknown = set(cfg["thresholds"]) - set(DEFAULTS["thresholds"])
    if unknown:
        raise ValueError(f"unknown threshold(s): {sorted(unknown)}")
    for key, value in cfg["thresholds"].items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"threshold {key} must be a non-negative number")
        if key.endswith("_percent") and value > 100:
            raise ValueError(f"threshold {key} must be between 0 and 100")
    for key in ("disk_paths", "required_processes"):
        if not isinstance(cfg[key], list) or not all(isinstance(x, str) and x for x in cfg[key]):
            raise ValueError(f"{key} must be a list of non-empty strings")
    for key in ("cpu_sample_seconds", "interval_seconds"):
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or cfg[key] <= 0:
            raise ValueError(f"{key} must be a positive number")
    if not isinstance(cfg["log_file"], str) or not cfg["log_file"]:
        raise ValueError("log_file must be a file path")


def load_config(args):
    """DEFAULTS < config file < command line. Raises ValueError on bad input."""
    cfg = json.loads(json.dumps(DEFAULTS))  # deep copy
    if args.config:
        try:
            with open(args.config) as f:
                user = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot read config {args.config!r}: {exc}")
        if not isinstance(user, dict):
            raise ValueError("config file must contain a JSON object")
        thresholds = user.pop("thresholds", {})
        if not isinstance(thresholds, dict):
            raise ValueError("'thresholds' must be a JSON object")
        cfg["thresholds"].update(thresholds)
        cfg.update(user)
    # command-line overrides win over the config file
    for key, attr in (("cpu_percent", "cpu_threshold"), ("memory_percent", "mem_threshold"),
                      ("disk_percent", "disk_threshold"), ("process_count", "proc_threshold")):
        value = getattr(args, attr)
        if value is not None:
            cfg["thresholds"][key] = value
    if args.interval is not None:
        cfg["interval_seconds"] = args.interval
    if args.log_file:
        cfg["log_file"] = args.log_file
    validate_config(cfg)
    return cfg


def main(argv=None):
    p = argparse.ArgumentParser(description="Linux system health monitor")
    p.add_argument("-c", "--config", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))
    p.add_argument("--once", action="store_true", help="run a single check and exit")
    p.add_argument("--count", type=int, help="run N checks then exit")
    p.add_argument("--interval", type=float, help="seconds between checks")
    p.add_argument("--log-file")
    p.add_argument("--cpu-threshold", type=float)
    p.add_argument("--mem-threshold", type=float)
    p.add_argument("--disk-threshold", type=float)
    p.add_argument("--proc-threshold", type=int)
    args = p.parse_args(argv)

    if not sys.platform.startswith("linux") or not os.path.exists("/proc/stat"):
        print("ERROR: this monitor needs Linux (/proc). On Windows run it inside WSL2.", file=sys.stderr)
        return 2
    try:
        cfg = load_config(args)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    logger = setup_logger(cfg["log_file"])
    runs = 1 if args.once else args.count
    done = total_alerts = 0
    logger.info("Monitor started | thresholds=%s | log=%s", cfg["thresholds"], cfg["log_file"])
    try:
        while True:
            try:
                total_alerts += len(run_check(cfg, logger))
            except Exception as exc:  # keep monitoring even if one cycle fails
                logger.error("Check failed: %s", exc)
                total_alerts += 1
            done += 1
            if runs and done >= runs:
                break
            time.sleep(cfg["interval_seconds"])
    except KeyboardInterrupt:
        logger.info("Stopped by user after %d check(s)", done)
    return 1 if (runs and total_alerts) else 0


if __name__ == "__main__":
    sys.exit(main())
