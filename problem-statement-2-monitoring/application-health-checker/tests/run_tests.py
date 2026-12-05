#!/usr/bin/env python3
"""End-to-end scenarios: runs health_check.py as a real command against local test servers.

    python tests/run_tests.py                                 # all local scenarios
    python tests/run_tests.py --real https://wisecow.local --ca-cert wisecow-ca.crt
                                                              # also test your Wisecow (verified TLS)
    python tests/run_tests.py --real https://wisecow.local --insecure   # testing only

Prints, for every scenario: command, expected, actual, PASS/FAIL. Exit 0 if all pass.
HTTPS scenarios need the `openssl` command line tool (Git for Windows ships one).
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import certs  # noqa: E402

CHECKER = os.path.join(HERE, "..", "health_check.py")
MOCK = os.path.join(HERE, "mock_server.py")
HTTP_PORT, TLS_GOOD, TLS_NAME, TLS_ROGUE = 18080, 18443, 18444, 18445


def run(args, log):
    r = subprocess.run([sys.executable, CHECKER, "--log-file", log] + args,
                       capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", help="URL of the real Wisecow deployment, e.g. https://wisecow.local")
    ap.add_argument("--ca-cert", help="CA file for --real (keeps verification ON)")
    ap.add_argument("--insecure", action="store_true", help="--real: skip TLS verification (testing only)")
    a = ap.parse_args()

    tmp = tempfile.mkdtemp()
    log = os.path.join(tmp, "test.log")
    servers = [subprocess.Popen([sys.executable, MOCK, str(HTTP_PORT)])]
    have_tls = bool(certs.find_openssl())
    if have_tls:
        certs.generate(tmp)
        p = lambda n: os.path.join(tmp, n)    # noqa: E731
        for port, name in ((TLS_GOOD, "good-server"), (TLS_NAME, "name-server"), (TLS_ROGUE, "rogue-server")):
            servers.append(subprocess.Popen([sys.executable, MOCK, str(port), "--tls", p(name + ".crt"), p(name + ".key")]))
    else:
        print("NOTE: openssl not found - HTTPS scenarios skipped")
    time.sleep(1.5)

    base, ca = f"http://127.0.0.1:{HTTP_PORT}", os.path.join(tmp, "good-ca.crt")
    # (name, args, expected exit code, expected text)
    cases = [
        ("1. HTTP 200 working app", [f"{base}/ok"], 0, "UP"),
        ("2. HTTP 404", [f"{base}/missing"], 1, "status 404"),
        ("3. HTTP 500", [f"{base}/error"], 1, "status 500"),
        ("4. Connection refused", ["http://127.0.0.1:9/"], 1, "connection refused"),
        ("5. Connection timeout (server hangs, -t 1)", [f"{base}/slow", "-t", "1"], 1, "timeout"),
        ("6. 301 is DOWN by default (only 2xx healthy)", [f"{base}/redirect"], 1, "unexpected status 301"),
        ("7. 301 is UP when configured (--expected-status 200-399)", [f"{base}/redirect", "--expected-status", "200-399"], 0, "status=301"),
        ("8. Repeat mode: 3 checks, 1 s apart", [f"{base}/ok", "-n", "3", "-i", "1"], 0, "checks=3"),
        ("9. Retries: 2 retries then DOWN", ["http://127.0.0.1:9/", "--retries", "2"], 1, "attempts=3"),
        ("10. Invalid URL rejected", ["not-a-url"], 2, "ERROR"),
        ("11. Missing CA file rejected", ["https://127.0.0.1:1/", "--ca-cert", "nope.crt"], 2, "not found"),
    ]
    if have_tls:
        cases += [
            ("12. HTTPS, locally trusted CA (--ca-cert)", [f"https://127.0.0.1:{TLS_GOOD}/ok", "--ca-cert", ca], 0, "UP"),
            ("13. HTTPS, CA not trusted (default verification)", [f"https://127.0.0.1:{TLS_GOOD}/ok"], 1, "TLS_CERT_ERROR"),
            ("14. HTTPS, invalid (self-signed rogue) certificate", [f"https://127.0.0.1:{TLS_ROGUE}/ok", "--ca-cert", ca], 1, "TLS_CERT_ERROR"),
            ("15. HTTPS, certificate for the wrong host name", [f"https://127.0.0.1:{TLS_NAME}/ok", "--ca-cert", ca], 1, "mismatch"),
            ("16. HTTPS, --insecure accepts rogue cert (testing option)", [f"https://127.0.0.1:{TLS_ROGUE}/ok", "--insecure"], 0, "DISABLED"),
        ]
    if a.real:
        extra = ["--ca-cert", a.ca_cert] if a.ca_cert else (["--insecure"] if a.insecure else [])
        cases.append(("R. REAL Wisecow deployment", [a.real, "--retries", "2"] + extra, 0, "UP"))

    failed = 0
    try:
        for name, args, want_code, want_text in cases:
            code, out = run(args, log)
            ok = code == want_code and want_text in out
            failed += not ok
            print(f"\n### {name}\n$ health_check.py {' '.join(args)}")
            print(out.rstrip())
            print(f"--> expected exit={want_code} and text {want_text!r}; actual exit={code} -> {'PASS' if ok else 'FAIL'}")
    finally:
        for s in servers:
            s.terminate()
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(cases) - failed}/{len(cases)} scenarios passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
