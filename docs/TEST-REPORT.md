# Test report

Everything below marked **PASS** was actually executed in a Linux sandbox (re-run after the final correction)
(Python 3.13, Docker Engine, OpenSSL) while preparing this project. Items
marked **NOT RUN** need your Windows machine or GitHub account; the exact
commands are in [`deployment-guide.md`](deployment-guide.md).

Important limits of the sandbox: Docker Hub and `registry.k8s.io` were
unreachable, so **`debian:bookworm-slim` could not be pulled, and `kind`
could not create a cluster**. No claim below depends on those.

## Executed tests

| # | Test | Expected | Actual | Result | Limitation |
|---|---|---|---|---|---|
| 1 | Python syntax (`py_compile` of every `.py`) | no errors | no errors | PASS | - |
| 2 | JSON validity of both `config.json` files | valid JSON, loads through each script's own validator | valid; health-checker config has `insecure_skip_tls_verify: false` and no `insecure` key | PASS | - |
| 3 | `monitor.py` unit tests (34): CPU maths incl. guest time, iowait, memory (with/without `MemAvailable`), df-style disk %, process counting and 15-char names, thresholds (`>` not `>=`), missing path / unreadable `/proc`, config validation, live runs. **CPU, memory, disk and process-count thresholds are each validated on their own** with mocked collectors (`Thresholds` class: one metric breached -> exactly one alert; exactly at threshold -> none; all four breached -> four) | all pass | 34/34, three consecutive runs | PASS | Linux only. The earlier count of 27 changed because the one environment-dependent test was replaced by 8 deterministic ones (see below) |
| 4 | `monitor.py` on the real host (sample run) | healthy = exit 0; forced low thresholds = `ALERT` lines + exit 1; two busy loops + `--cpu-threshold 50` = CPU alert; missing config = exit 2 | CPU reported 100.0% under load and the alert fired; memory/disk/process alerts fired; exit codes 0/1/1/2; disk % equals `df` (17%) | PASS | Manual sandbox run, not part of the automated suite. See `system-health-monitor/sample-output/` |
| 4b | Determinism check: whole monitor suite with the real disk forced to report **0% used** | still passes | 34/34 | PASS | Mock only for path `/`; proves no test needs disk > 0% |
| 5 | `health_check.py` unit tests (25): status classification (200/404/500/301), connection refused, timeout (1 s limit honoured), DNS failure, retry counting, HTTPS with trusted local CA, untrusted CA, rogue self-signed cert, wrong host name, **expired certificate**, `--insecure`, HTTPS-to-HTTP port, safe-by-default config, rejection of the old `insecure` key | all pass | 25/25 (0 skipped) | PASS | Certificates are `openssl`-generated, not cert-manager's |
| 6 | `health_check.py` end-to-end scenarios (16) run as a real command | all pass | 16/16: 200 UP, 404/500 DOWN, refused, timeout, 301 DOWN by default and UP when configured, repeat mode, retries (`attempts=3`), bad URL (exit 2), missing CA file (exit 2), HTTPS trusted-CA UP, untrusted CA `TLS_CERT_ERROR`, rogue cert `TLS_CERT_ERROR`, wrong host `mismatch`, `--insecure` UP with warning | PASS | - |
| 7 | Health checker vs the **real original `wisecow.sh`** (run as UID 10001) over HTTP | UP, status 200 | 5/5 checks UP, ~15-25 ms | PASS | Sandbox process, not Kubernetes |
| 8 | Health checker vs real Wisecow behind a TLS-terminating proxy (stand-in for the Ingress) with a local-CA certificate | UP with `--ca-cert`; DOWN `TLS_CERT_ERROR` without it; UP with `--insecure` | exactly that | PASS | Proxy is a Python script, not NGINX |
| 9 | Dockerfile lint (`hadolint` 2.12) | no warnings | clean | PASS | - |
| 10 | **`docker build`** of the project Dockerfile | image builds | built successfully (415 MB) | PASS (with caveat) | **Base image substituted:** `FROM debian:bookworm-slim` was replaced by a locally built Ubuntu 24.04 minimal image because Docker Hub is blocked. Every other instruction ran unchanged (apt install, useradd, COPY, CRLF `sed`, `USER`). The real `debian:bookworm-slim` build is **NOT RUN** (guide Step 4). |
| 11 | Run that image | serves a cow on 4499 as non-root | `HTTP/1.1 200` + cow; `id` = `uid=10001(wisecow)`; health checker UP | PASS | same caveat as 10 |
| 12 | Run with Kubernetes-like restrictions (`--read-only`, `--tmpfs /tmp`, `--workdir /tmp`, `--cap-drop ALL`, `--user 10001`, command `/app/wisecow.sh`) | still works | served a cow | PASS | This imitates the pod security context; it is not a pod |
| 13 | Windows CRLF script copy built into the image | still starts | served a cow | PASS | - |
| 14 | Kubernetes YAML parsing and rendering (`kustomize build`) | 8 resources | 8 resources | PASS | - |
| 15 | Kubernetes schema validation (`kubeconform -strict`, incl. cert-manager CRD schemas) | all valid | 8 valid, 0 invalid | PASS | Validates structure, not behaviour |
| 16 | Resource consistency (`tests/check_manifests.py`, 22 checks): selectors vs labels, Service targetPort vs container port name, probe ports, Ingress backend name/port, TLS secret names, issuer chain, namespaces, image name, no pull secrets, resources | 22/22 | 22/22; a deliberately broken Ingress backend name was detected (mutation test) | PASS | - |
| 17 | GitHub Actions workflow (`actionlint` 1.7.1) and YAML lint | no findings | clean | PASS | Static only; the workflow has **not** run on GitHub |
| 18 | Pinned install URLs (ingress-nginx v1.10.1 kind manifest, cert-manager v1.14.5) | HTTP 200 | HTTP 200 | PASS | Existence only |
| 19 | Python 3.13 strict X.509 verification accepts a CA/leaf chain with the same extensions cert-manager sets | UP | UP (test 5/6) | PASS | cert-manager output itself not inspected |

## Final-correction note: removed an environment-dependent test
`test_real_system_forced_alerts_exit_1` ran the monitor on the real machine with `--disk-threshold 0` and expected a disk alert. The monitor alerts only when usage is **strictly greater** than the threshold, so a disk reporting exactly 0.0% (an empty tmpfs, for example) would produce no alert and the test would fail. The monitoring logic is correct and was **not** changed. The test was replaced by `test_main_exit_code_and_log_with_forced_alerts`, which mocks the collectors (disk = 55.5%, memory = 60%, thresholds 50%) and checks exit code 1, the console alert and the log line, plus the per-metric `Thresholds` tests. The two remaining live tests use thresholds that no real machine can breach (100%) or a missing config file, so they do not depend on machine state.

## Not run (needs your machine / account)

| Item | Why | How to verify |
|---|---|---|
| `docker build` with the real `debian:bookworm-slim` | Docker Hub blocked here | guide Step 4 |
| `kind create cluster`, pods Ready, probes, security context inside Kubernetes | no cluster possible here | guide Steps 5-7 |
| cert-manager actually issuing `wisecow-tls`; Ingress serving it; browser padlock after importing the CA | needs the cluster | guide Step 8 (`kubectl -n wisecow get certificate` must show `READY True`) |
| Wisecow probes against the real one-connection-at-a-time server under Kubernetes | needs the cluster | `kubectl -n wisecow get pods` stays `1/1 Running`; watch `RESTARTS` |
| GitHub Actions run, GHCR push, package visibility, anonymous pull | needs your repo | guide Steps 9-10 |
| Self-hosted runner and the PowerShell `deploy` job | needs your PC | guide Step 11 (PowerShell steps are untested syntax-wise: no PowerShell in the sandbox) |
| `health_check.py` against your cluster over HTTPS | needs the cluster | guide Step 13 |

## Re-run everything yourself
```powershell
cd problem-statement-2-monitoring\application-health-checker
python -m unittest discover -s tests -v
python tests\run_tests.py
cd ..\..
pip install pyyaml
python problem-statement-1-wisecow\tests\check_manifests.py
# Linux / WSL2 only:
#   cd problem-statement-2-monitoring/system-health-monitor && python3 -m unittest discover -s tests -v
```
