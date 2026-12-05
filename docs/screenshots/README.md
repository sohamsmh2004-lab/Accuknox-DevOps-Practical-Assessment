# Screenshots to capture

Save PNG files in this folder using these names, then reference them from the
root README if you like. Take them from YOUR machine after each step succeeds.

| File name | What to capture | Command / action |
|---|---|---|
| 01-docker-build.png | Successful image build | `docker build -t wisecow:local .` |
| 02-docker-run.png | Cow served by the container | `curl.exe http://localhost:4499` |
| 03-kind-cluster.png | Cluster and nodes | `kubectl get nodes` |
| 04-pods-svc-ingress.png | Everything running | `kubectl -n wisecow get pods,svc,ingress` |
| 05-certificate-ready.png | cert-manager issued the cert | `kubectl -n wisecow get certificate` |
| 06-https-curl.png | HTTPS response from the Ingress | `curl.exe -k https://wisecow.local` |
| 07-browser-https.png | Browser at https://wisecow.local (show padlock/warning) | browser |
| 08-actions-ci.png | Green CI job in GitHub Actions | repo > Actions |
| 09-ghcr-package.png | Package listed as Public with the SHA tag | profile > Packages > wisecow |
| 10-actions-cd.png | Green CD job (self-hosted runner) | repo > Actions |
| 11-rollout.png | Rollout finished with the GHCR image | `kubectl -n wisecow get deploy wisecow -o wide` |
| 12-system-monitor.png | System monitor report with an alert (WSL2) | `python3 monitor.py --once --mem-threshold 1` |
| 13-app-checker.png | Verified HTTPS check of Wisecow (no `--insecure`) | `python health_check.py https://wisecow.local --ca-cert wisecow-ca.crt -n 5 -i 2` |
| 14-repo-public.png | Repo page showing the "Public" badge | GitHub |
| 15-checker-tls-fail.png | Same check WITHOUT the CA: DOWN, `TLS_CERT_ERROR` (proves verification is on) | `python health_check.py https://wisecow.local` |
| 16-unit-tests.png | Unit tests and scenarios passing | `python -m unittest discover -s tests -v` and `python tests\run_tests.py` (in application-health-checker) |
| 17-runner-idle.png | Self-hosted runner shown as Idle / Listening for Jobs | repo > Settings > Actions > Runners, and the `run.cmd` window |
