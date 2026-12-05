#!/usr/bin/env python3
"""Application health checker (standard library only, Python 3.8+).

Sends an HTTP(S) request, decides UP or DOWN, measures response time, writes
timestamped log lines and prints a summary report.

UP   = a response arrived AND its status code is in the expected range
       (default 200-299; configurable with --expected-status).
DOWN = anything else: unexpected status, timeout, connection refused,
       DNS failure, TLS certificate failure, other TLS/connection errors.

TLS: certificates are ALWAYS verified (chain + hostname) unless you pass the
explicit testing flag --insecure. For a local/private CA use --ca-cert FILE.

Exit codes: 0 = every check UP, 1 = at least one DOWN, 2 = bad arguments/config.
"""
import argparse
import json
import logging
import os
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

DEFAULTS = {
    "url": None,
    "timeout_seconds": 5,
    "interval_seconds": 10,
    "expected_status": "200-299",
    "retries": 0,
    "retry_delay_seconds": 1,
    "ca_cert_path": None,              # PEM file of the CA to trust (local/private CA)
    "insecure_skip_tls_verify": False,  # testing only - disables ALL certificate checks
    "host_header": None,
    "log_file": "app_health.log",
}

# Reason codes (the `reason_code` field of a result and of every log line).
OK = "OK"
BAD_STATUS = "BAD_STATUS"
TIMEOUT = "TIMEOUT"
CONN_REFUSED = "CONNECTION_REFUSED"
DNS_ERROR = "DNS_ERROR"
TLS_CERT_ERROR = "TLS_CERT_ERROR"   # certificate not trusted / wrong host / expired
TLS_ERROR = "TLS_ERROR"             # any other TLS problem (protocol, handshake)
CONN_ERROR = "CONNECTION_ERROR"


class Result:
    """Outcome of one health check (after retries)."""

    def __init__(self, up, status, elapsed_ms, code, detail, attempts):
        self.up, self.status, self.elapsed_ms = up, status, elapsed_ms
        self.code, self.detail, self.attempts = code, detail, attempts


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Report 3xx codes as they are instead of silently following them."""

    def redirect_request(self, *args, **kwargs):
        return None


def parse_ranges(spec):
    """'200-299,301' -> [(200, 299), (301, 301)]. Raises ValueError if invalid."""
    ranges = []
    for part in str(spec).split(","):
        lo, _, hi = part.strip().partition("-")
        lo, hi = int(lo), int(hi or lo)
        if not (100 <= lo <= hi <= 599):
            raise ValueError(f"bad status range {part!r}")
        ranges.append((lo, hi))
    return ranges


def build_ssl_context(ca_cert_path=None, insecure=False):
    """Verifying context by default. Verification is off ONLY if insecure=True."""
    if insecure:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    # With cafile given, ONLY that CA is trusted (clear, predictable for tests);
    # otherwise the operating system's trusted CAs are used.
    return ssl.create_default_context(cafile=ca_cert_path)


def classify_error(reason, timeout):
    """Map an exception to (reason_code, human readable detail)."""
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return TIMEOUT, f"timeout after {timeout}s"
    if isinstance(reason, ssl.SSLCertVerificationError):
        return TLS_CERT_ERROR, (f"TLS certificate verification failed: {reason.verify_message} "
                                "(trust the issuing CA with --ca-cert FILE; "
                                "--insecure is for testing only)")
    if isinstance(reason, ssl.SSLError):
        return TLS_ERROR, f"TLS error: {reason}"
    if isinstance(reason, ConnectionRefusedError):
        return CONN_REFUSED, "connection refused"
    if isinstance(reason, socket.gaierror):
        return DNS_ERROR, f"DNS lookup failed: {reason}"
    return CONN_ERROR, f"connection error: {reason}"


def _request(url, timeout, ctx, host_header, out):
    """Worker: performs the request and stores raw data in `out`."""
    opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ctx))
    req = urllib.request.Request(url, headers={"User-Agent": "app-health-checker/2.0"})
    if host_header:
        req.add_header("Host", host_header)
    try:
        with opener.open(req, timeout=timeout) as resp:
            out["status"] = resp.status
            resp.read(1024)  # make sure a body actually arrives
    except urllib.error.HTTPError as exc:      # the server answered 3xx/4xx/5xx
        out["status"] = exc.code
        out["detail"] = str(exc.reason or "")
    except urllib.error.URLError as exc:       # could not complete the request
        out["error"] = exc.reason
    except Exception as exc:                   # timeouts while reading, resets, ...
        out["error"] = exc


def check_once(url, timeout, ranges, ctx, host_header=None):
    """One request with a hard wall-clock limit of `timeout` seconds."""
    out = {}
    start = time.perf_counter()
    worker = threading.Thread(target=_request, args=(url, timeout, ctx, host_header, out), daemon=True)
    worker.start()
    worker.join(timeout + 0.5)  # socket timeouts normally fire first; this also covers DNS hangs
    elapsed_ms = (time.perf_counter() - start) * 1000
    if worker.is_alive():
        return False, None, elapsed_ms, TIMEOUT, f"timeout after {timeout}s (no complete response)"
    if "status" in out:
        status = out["status"]
        if any(lo <= status <= hi for lo, hi in ranges):
            return True, status, elapsed_ms, OK, ""
        return False, status, elapsed_ms, BAD_STATUS, f"unexpected status {status} {out.get('detail', '')}".strip()
    code, detail = classify_error(out.get("error"), timeout)
    return False, None, elapsed_ms, code, detail


def check_with_retries(url, timeout, ranges, ctx, host_header=None, retries=0, delay=1.0, sleep=time.sleep):
    """Retry failed checks up to `retries` extra times. Returns a Result."""
    attempt = 0
    while True:
        attempt += 1
        up, status, ms, code, detail = check_once(url, timeout, ranges, ctx, host_header)
        if up or attempt > retries:
            return Result(up, status, ms, code, detail, attempt)
        sleep(delay)


def format_result(url, r):
    return (f"{'UP  ' if r.up else 'DOWN'} url={url} status={r.status if r.status else '-'} "
            f"response_time={r.elapsed_ms:.0f}ms attempts={r.attempts} code={r.code}"
            + (f' reason="{r.detail}"' if r.detail else ""))


def print_report(url, results, started, logger):
    total = len(results)
    if not total:
        return
    up = sum(1 for r in results if r.up)
    times = [r.elapsed_ms for r in results]
    streak = 0
    for r in reversed(results):
        if not r.up:
            break
        streak += 1
    monitored = time.time() - started
    lines = ["", "=" * 56, f" HEALTH REPORT  {url}", "=" * 56,
             f" Checks run        : {total}",
             f" UP / DOWN         : {up} / {total - up}",
             f" Availability      : {100.0 * up / total:.1f}%",
             f" Monitored for     : {monitored:.0f} s",
             f" Consecutive UP    : {streak} check(s) at the end",
             f" Response time     : min {min(times):.0f} ms | avg {sum(times) / total:.0f} ms | max {max(times):.0f} ms",
             f" Last status       : {'UP' if results[-1].up else 'DOWN (' + results[-1].code + ')'}", "=" * 56]
    for line in lines:
        print(line)
    logger.info("SUMMARY url=%s checks=%d up=%d down=%d availability=%.1f%%",
                url, total, up, total - up, 100.0 * up / total)


def setup_logger(log_file):
    logger = logging.getLogger("app-health")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for h in list(logger.handlers):      # no duplicate lines if main() runs twice
        logger.removeHandler(h)
        h.close()
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    try:
        fh = logging.FileHandler(log_file)
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError as exc:
        print(f"WARNING: cannot write log file {log_file!r}: {exc}", file=sys.stderr)
    return logger


def load_config(args):
    """Merge DEFAULTS < config file < command line. Raises ValueError on bad input."""
    cfg = dict(DEFAULTS)
    if args.config:
        try:
            with open(args.config) as f:
                user = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot read config {args.config!r}: {exc}")
        unknown = sorted(set(user) - set(DEFAULTS))
        if unknown:
            hint = ""
            if "insecure" in unknown:
                hint = " ('insecure' was renamed to 'insecure_skip_tls_verify'; default is false)"
            if "cafile" in unknown:
                hint += " ('cafile' was renamed to 'ca_cert_path')"
            raise ValueError(f"unknown config key(s) {unknown}{hint}")
        cfg.update(user)
    for key, val in (("url", args.url), ("timeout_seconds", args.timeout),
                     ("interval_seconds", args.interval), ("expected_status", args.expected_status),
                     ("retries", args.retries), ("host_header", args.host_header),
                     ("ca_cert_path", args.ca_cert), ("log_file", args.log_file)):
        if val is not None:
            cfg[key] = val
    if args.insecure:
        cfg["insecure_skip_tls_verify"] = True
    if not cfg["url"] or urlparse(cfg["url"]).scheme not in ("http", "https"):
        raise ValueError("provide a URL starting with http:// or https://")
    if not isinstance(cfg["timeout_seconds"], (int, float)) or cfg["timeout_seconds"] <= 0:
        raise ValueError("timeout must be a positive number")
    if not isinstance(cfg["retries"], int) or cfg["retries"] < 0:
        raise ValueError("retries must be a non-negative integer")
    if cfg["interval_seconds"] < 0 or cfg["retry_delay_seconds"] < 0:
        raise ValueError("interval/retry delay must not be negative")
    try:
        cfg["_ranges"] = parse_ranges(cfg["expected_status"])
    except ValueError:
        raise ValueError(f"bad expected status {cfg['expected_status']!r} (example: \"200-299,301\")")
    if cfg["ca_cert_path"] and not os.path.isfile(cfg["ca_cert_path"]):
        raise ValueError(f"CA certificate file not found: {cfg['ca_cert_path']!r}")
    if not isinstance(cfg["insecure_skip_tls_verify"], bool):
        raise ValueError("insecure_skip_tls_verify must be true or false")
    return cfg


def main(argv=None):
    p = argparse.ArgumentParser(description="HTTP/HTTPS application health checker")
    p.add_argument("url", nargs="?", help="URL to check, e.g. https://wisecow.local")
    p.add_argument("-c", "--config", help="JSON config file (command line overrides it)")
    p.add_argument("-t", "--timeout", type=float, help="seconds before a check times out")
    p.add_argument("-i", "--interval", type=float, help="seconds between checks (repeat mode)")
    p.add_argument("-n", "--count", type=int, help="number of checks; omit for one check, 0 = run until Ctrl+C")
    p.add_argument("--expected-status", help='healthy status codes, e.g. "200-299,301" (default 200-299)')
    p.add_argument("--retries", type=int, help="extra attempts before a check is declared DOWN")
    p.add_argument("--ca-cert", "--cafile", dest="ca_cert", metavar="FILE",
                   help="PEM file of the CA to trust (local / self-signed CA); verification stays ON")
    p.add_argument("--insecure", action="store_true",
                   help="TESTING ONLY: skip ALL TLS certificate verification")
    p.add_argument("--host-header", help="send this Host header (mainly for plain HTTP to an IP)")
    p.add_argument("--log-file")
    args = p.parse_args(argv)

    try:
        cfg = load_config(args)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    logger = setup_logger(cfg["log_file"])
    ctx = build_ssl_context(cfg["ca_cert_path"], cfg["insecure_skip_tls_verify"])
    if cfg["insecure_skip_tls_verify"] and cfg["url"].startswith("https"):
        logger.warning("TLS certificate verification is DISABLED (--insecure): testing only")

    runs = 1 if args.count is None else args.count   # 0 = forever
    results, n, started = [], 0, time.time()
    try:
        while True:
            r = check_with_retries(cfg["url"], cfg["timeout_seconds"], cfg["_ranges"], ctx,
                                   cfg["host_header"], cfg["retries"], cfg["retry_delay_seconds"])
            results.append(r)
            (logger.info if r.up else logger.error)(format_result(cfg["url"], r))
            n += 1
            if runs and n >= runs:
                break
            time.sleep(cfg["interval_seconds"])
    except KeyboardInterrupt:
        print("\nStopped by user.")
    print_report(cfg["url"], results, started, logger)
    return 0 if results and all(r.up for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
