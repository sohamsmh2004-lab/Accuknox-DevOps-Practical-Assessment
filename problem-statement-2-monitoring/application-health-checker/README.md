# Application Health Checker (`health_check.py`)

**What:** sends an HTTP or HTTPS request, decides **UP** or **DOWN**, records the
response time, retries failures, can repeat forever, logs with timestamps and
prints a summary report (checks, availability %, response times, uptime streak).
**Requires:** Python 3.8+ on Linux, macOS or Windows. No third-party packages.

## What counts as UP or DOWN
- **UP** - a response arrived **and** the status code is in `expected_status` (default **`200-299`**).
- **DOWN** - anything else. The log line carries a `code=` field:

| `code` | Meaning |
|---|---|
| `BAD_STATUS` | Server answered, but the status is not healthy (404, 500, 503, or a 3xx redirect unless you allow it) |
| `TIMEOUT` | No complete response within `timeout_seconds` (a hard wall-clock limit, also covers DNS hangs) |
| `CONNECTION_REFUSED` | Nothing is listening on that host/port |
| `DNS_ERROR` | Host name cannot be resolved (e.g. `wisecow.local` missing from the hosts file) |
| `TLS_CERT_ERROR` | Certificate not trusted, wrong host name, or expired |
| `TLS_ERROR` | Other TLS problem (e.g. HTTPS spoken to a plain-HTTP port) |
| `CONNECTION_ERROR` | Any other network error |

Redirects are **not** followed; the 3xx code itself is judged. To accept one: `--expected-status "200-299,301"` or `200-399`.

## TLS: verified by default
- HTTPS certificates are **always verified** (certificate chain and host name) against your operating system's trusted CAs.
- **Local / private CA (e.g. the cert-manager CA in this project):** pass the CA file. Verification stays ON; only that CA is trusted.
  `--ca-cert wisecow-ca.crt` or `"ca_cert_path": "wisecow-ca.crt"` in `config.json`.
- **Testing only:** `--insecure` (or `"insecure_skip_tls_verify": true`) disables all certificate checks and prints a warning. It is never on by default, and the old key `insecure` is rejected so it cannot be enabled by accident.
- Export the CA from the cluster: see [deployment guide, Step 8e](../../docs/deployment-guide.md). Never commit `wisecow-ca.crt` (it is git-ignored).

## Run
```powershell
python health_check.py https://wisecow.local --ca-cert ..\..\wisecow-ca.crt              # one verified HTTPS check
python health_check.py https://wisecow.local --ca-cert ..\..\wisecow-ca.crt -n 10 -i 5 --retries 2   # repeat: 10 checks, 5 s apart
python health_check.py http://localhost:4499                                              # plain HTTP (docker run)
python health_check.py http://localhost:8080 --expected-status 200                        # only 200 is healthy
python health_check.py -c config.json                                                     # settings from config.json
```
`-n 0` runs until Ctrl+C. Command-line options override `config.json`.

| Option | Config key | Default |
|---|---|---|
| `url` (positional) | `url` | - |
| `-t, --timeout` | `timeout_seconds` | 5 |
| `-i, --interval` | `interval_seconds` | 10 |
| `-n, --count` | - | 1 check (0 = forever) |
| `--expected-status` | `expected_status` | `200-299` |
| `--retries` / | `retries`, `retry_delay_seconds` | 0 / 1 s |
| `--ca-cert FILE` (alias `--cafile`) | `ca_cert_path` | none (OS trust store) |
| `--insecure` | `insecure_skip_tls_verify` | `false` |
| `--host-header NAME` | `host_header` | none (mainly for plain HTTP to an IP) |
| `--log-file` | `log_file` | `app_health.log` |

Exit codes: `0` every check UP - `1` at least one DOWN - `2` bad arguments or config.
Unknown keys in `config.json` are rejected with a clear message.

**Retries and Wisecow:** Wisecow serves one request at a time and briefly stops listening between requests, so `--retries 2` avoids false DOWN reports. `attempts=N` in the log shows how many tries a check needed.

**HTTPS and IP addresses:** certificate verification uses the host name in the URL. Checking `https://127.0.0.1` fails a hostname check unless the certificate lists that IP; use `https://wisecow.local` (hosts-file entry) instead.

## Test
```bash
python -m unittest discover -s tests -v     # 25 unit tests (HTTP 200/404/500, refused, timeout, DNS, retries, HTTPS valid/invalid/wrong-host/expired/--insecure, config safety)
python tests/run_tests.py                   # 16 end-to-end scenarios, each shows command, expected, actual, PASS/FAIL
python tests/run_tests.py --real https://wisecow.local --ca-cert wisecow-ca.crt   # + your deployed Wisecow, certificate verified
```
HTTPS tests generate throw-away certificates with the `openssl` command (Git for Windows includes one; the tests skip HTTPS cases if it is missing). Nothing is committed.

Captured output: [`sample-output/`](sample-output/) - produced in a Linux sandbox against the real `wisecow.sh` (plain, and behind a TLS-terminating proxy), **not** against your Kubernetes cluster. Run the commands above on your PC for your own evidence.

## Common errors
| Reason in log | Fix |
|---|---|
| `DNS_ERROR` | Add `127.0.0.1 wisecow.local` to the Windows hosts file |
| `CONNECTION_REFUSED` | Cluster down, Ingress not ready, wrong port |
| `TLS_CERT_ERROR ... unable to get local issuer certificate` | Pass `--ca-cert wisecow-ca.crt` (the CA you exported from the cluster) |
| `TLS_CERT_ERROR ... Hostname mismatch` | URL host differs from the certificate's names; use `https://wisecow.local` |
| `TIMEOUT` | App hung or unreachable; raise `-t` only if the app is genuinely slow |
| `BAD_STATUS 503` | Ingress is up but no ready pods: `kubectl -n wisecow get pods` |
| `ERROR: unknown config key(s) ['insecure']` | Rename to `insecure_skip_tls_verify` (and keep it `false`) |
