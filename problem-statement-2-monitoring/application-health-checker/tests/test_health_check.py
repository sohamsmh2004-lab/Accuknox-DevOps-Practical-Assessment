#!/usr/bin/env python3
"""Unit tests for health_check.py (in-process, standard library only).

Run:  python -m unittest discover -s tests -v      (from application-health-checker/)
HTTPS tests need the `openssl` command line tool and are skipped without it.
"""
import argparse
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import certs        # noqa: E402
import health_check as hc   # noqa: E402
from mock_server import make_server   # noqa: E402

RANGES = hc.parse_ranges("200-299")


def serve(cert=None, key=None):
    srv = make_server(0, cert, key)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def free_closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def args(**kw):
    base = dict(config=None, url="http://127.0.0.1:1/", timeout=None, interval=None, count=None,
                expected_status=None, retries=None, ca_cert=None, insecure=False,
                host_header=None, log_file=None)
    base.update(kw)
    return argparse.Namespace(**base)


class ParseRanges(unittest.TestCase):
    def test_single_and_ranges(self):
        self.assertEqual(hc.parse_ranges("200-299,301"), [(200, 299), (301, 301)])

    def test_invalid(self):
        for bad in ("abc", "99", "600", "300-200", ""):
            with self.assertRaises(ValueError):
                hc.parse_ranges(bad)


class Config(unittest.TestCase):
    def test_tls_verification_is_on_by_default(self):
        cfg = hc.load_config(args())
        self.assertFalse(cfg["insecure_skip_tls_verify"])
        ctx = hc.build_ssl_context(cfg["ca_cert_path"], cfg["insecure_skip_tls_verify"])
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode, __import__("ssl").CERT_REQUIRED)

    def test_insecure_requires_explicit_flag(self):
        cfg = hc.load_config(args(insecure=True))
        ctx = hc.build_ssl_context(None, cfg["insecure_skip_tls_verify"])
        self.assertFalse(ctx.check_hostname)

    def test_default_healthy_status_is_2xx_only(self):
        self.assertEqual(hc.load_config(args())["_ranges"], [(200, 299)])

    def test_old_insecure_key_is_rejected_with_hint(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write('{"url": "https://x", "insecure": true}')
        try:
            with self.assertRaises(ValueError) as cm:
                hc.load_config(args(config=f.name))
            self.assertIn("insecure_skip_tls_verify", str(cm.exception))
        finally:
            os.remove(f.name)

    def test_missing_ca_file_is_rejected(self):
        with self.assertRaises(ValueError):
            hc.load_config(args(ca_cert="/nonexistent/ca.crt"))

    def test_bad_values(self):
        for kw in (dict(url="ftp://x"), dict(url=None), dict(timeout=0), dict(retries=-1),
                   dict(expected_status="x")):
            with self.assertRaises(ValueError, msg=str(kw)):
                hc.load_config(args(**kw))

    def test_shipped_config_is_valid_and_secure(self):
        path = os.path.join(HERE, "..", "config.json")
        with open(path) as f:
            import json
            data = json.load(f)
        self.assertIs(data["insecure_skip_tls_verify"], False)
        self.assertNotIn("insecure", data)
        ca = data["ca_cert_path"]
        data_args = args(config=path, ca_cert=__file__ if ca else None)  # file existence is checked separately
        self.assertIn("_ranges", hc.load_config(data_args))


class HttpScenarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.port = serve()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.ctx = hc.build_ssl_context()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def check(self, path, ranges=RANGES, timeout=3):
        return hc.check_once(self.base + path, timeout, ranges, self.ctx)

    def test_http_200_is_up(self):
        up, status, ms, code, _ = self.check("/ok")
        self.assertEqual((up, status, code), (True, 200, hc.OK))
        self.assertGreaterEqual(ms, 0)

    def test_http_404_is_down(self):
        up, status, _, code, detail = self.check("/missing")
        self.assertEqual((up, status, code), (False, 404, hc.BAD_STATUS))
        self.assertIn("404", detail)

    def test_http_500_is_down(self):
        up, status, _, code, _ = self.check("/error")
        self.assertEqual((up, status, code), (False, 500, hc.BAD_STATUS))

    def test_redirect_not_followed_and_judged_by_range(self):
        self.assertFalse(self.check("/redirect")[0])
        up, status, *_ = self.check("/redirect", ranges=hc.parse_ranges("200-399"))
        self.assertEqual((up, status), (True, 301))

    def test_connection_refused(self):
        up, status, _, code, detail = hc.check_once(f"http://127.0.0.1:{free_closed_port()}/", 3, RANGES, self.ctx)
        self.assertEqual((up, status, code), (False, None, hc.CONN_REFUSED))
        self.assertIn("refused", detail)

    def test_timeout(self):
        up, status, ms, code, detail = self.check("/slow", timeout=1)
        self.assertEqual((up, status, code), (False, None, hc.TIMEOUT))
        self.assertLess(ms, 3000)
        self.assertIn("timeout", detail)

    def test_dns_failure(self):
        up, _, _, code, _ = hc.check_once("http://no-such-host.invalid/", 3, RANGES, self.ctx)
        self.assertFalse(up)
        self.assertIn(code, (hc.DNS_ERROR, hc.CONN_ERROR))

    def test_retries_are_counted_and_slept(self):
        sleeps = []
        r = hc.check_with_retries(f"http://127.0.0.1:{free_closed_port()}/", 1, RANGES, self.ctx,
                                  retries=2, delay=0.25, sleep=sleeps.append)
        self.assertEqual((r.up, r.attempts, sleeps), (False, 3, [0.25, 0.25]))

    def test_retry_stops_on_success(self):
        r = hc.check_with_retries(self.base + "/ok", 1, RANGES, self.ctx, retries=5, sleep=lambda s: None)
        self.assertEqual((r.up, r.attempts), (True, 1))


@unittest.skipUnless(certs.find_openssl(), "openssl command line tool not found")
class HttpsScenarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        certs.generate(cls.dir)
        p = lambda n: os.path.join(cls.dir, n)     # noqa: E731
        cls.ca = p("good-ca.crt")
        cls.servers = {}
        for name in ("good-server", "name-server", "rogue-server", "expired-server"):
            if os.path.exists(p(name + ".crt")):
                cls.servers[name] = serve(p(name + ".crt"), p(name + ".key"))

    @classmethod
    def tearDownClass(cls):
        for srv, _ in cls.servers.values():
            srv.shutdown()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def check(self, name, ca=None, insecure=False):
        port = self.servers[name][1]
        ctx = hc.build_ssl_context(ca, insecure)
        return hc.check_once(f"https://127.0.0.1:{port}/ok", 3, RANGES, ctx)

    def test_trusted_local_ca_is_up(self):
        up, status, _, code, detail = self.check("good-server", ca=self.ca)
        self.assertEqual((up, status, code), (True, 200, hc.OK), detail)

    def test_untrusted_ca_is_down_by_default(self):
        up, _, _, code, detail = self.check("good-server")   # system CAs only: our CA is unknown
        self.assertEqual((up, code), (False, hc.TLS_CERT_ERROR))
        self.assertIn("--ca-cert", detail)

    def test_self_signed_rogue_cert_is_down_even_with_our_ca(self):
        up, _, _, code, _ = self.check("rogue-server", ca=self.ca)
        self.assertEqual((up, code), (False, hc.TLS_CERT_ERROR))

    def test_wrong_hostname_is_down(self):
        up, _, _, code, detail = self.check("name-server", ca=self.ca)
        self.assertEqual((up, code), (False, hc.TLS_CERT_ERROR))
        self.assertIn("mismatch", detail.lower())

    def test_expired_certificate_is_down(self):
        if "expired-server" not in self.servers:
            self.skipTest("this openssl cannot backdate certificates")
        up, _, _, code, detail = self.check("expired-server", ca=self.ca)
        self.assertEqual((up, code), (False, hc.TLS_CERT_ERROR))
        self.assertIn("expired", detail.lower())

    def test_insecure_flag_accepts_untrusted_cert(self):
        up, status, _, code, _ = self.check("rogue-server", insecure=True)
        self.assertEqual((up, status, code), (True, 200, hc.OK))

    def test_https_to_plain_http_server_is_tls_error_not_cert_error(self):
        srv, port = serve()
        try:
            up, _, _, code, _ = hc.check_once(f"https://127.0.0.1:{port}/ok", 3, RANGES, hc.build_ssl_context(self.ca))
        finally:
            srv.shutdown()
        self.assertFalse(up)
        self.assertIn(code, (hc.TLS_ERROR, hc.CONN_ERROR, hc.TIMEOUT))


if __name__ == "__main__":
    unittest.main(verbosity=2)
