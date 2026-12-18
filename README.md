# Accuknox DevOps Trainee Practical Assessment

A complete solution for both problem statements in one **public** GitHub repository.

> **Repository visibility: PUBLIC. GHCR package visibility: PUBLIC.** Both are
> mandatory. No GitHub token or password is stored anywhere in this repo; the
> pipeline uses the automatic, per-run `GITHUB_TOKEN`. See
> [GHCR configuration](#ghcr-configuration-public-package).

## 1. Introduction

| | Problem | What is delivered |
|---|---|---|
| **PS1** | Containerise [Wisecow](https://github.com/nyrahul/wisecow), run it on Kubernetes, serve it over **HTTPS**, automate with **CI/CD** | `Dockerfile`, Kubernetes manifests, Ingress NGINX, cert-manager TLS, GitHub Actions (CI on GitHub, CD on a self-hosted runner), GHCR images |
| **PS2** | Two monitoring scripts (objectives A and B) | **A.** `monitor.py` - System Health Monitoring. **B.** `health_check.py` - Application Health Checker (also checks the real Wisecow) |

## 2. Technology stack
Docker - Kubernetes (kind on Docker Desktop) - kubectl / kustomize - Ingress NGINX - cert-manager - GitHub Actions - GHCR - Bash - Python 3 (standard library only; no `requirements.txt` needed to run the scripts).

[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/sohamsmh2004-lab/accuknox-devops-practical-assessment?utm_source=readme&utm_medium=badge)

## 3. Architecture

```
Developer --git push--> GitHub (PUBLIC repo)
                           |
          +----------------+------------------------------+
          | GitHub-hosted runner (CI)                      |
          |  test  : unit tests, manifest checks           |
          |  build : docker build, smoke test, push        |
          +----------------+------------------------------+
                           v
                GHCR  ghcr.io/<owner>/wisecow:<commit-sha>   (PUBLIC package)
                           |  anonymous pull
                           v
          +-- Self-hosted runner on YOUR PC (CD, opt-in) --+
          |  deploy: kubectl apply + rollout + HTTPS check |
          +----------------+------------------------------+
                           v
   kind cluster (Docker Desktop)
     Ingress NGINX :443 --TLS cert from cert-manager--> Service wisecow:80 --> 2 x Pod (wisecow.sh :4499)

 You (browser / curl / health_check.py) --https://wisecow.local--> 127.0.0.1:443 --> Ingress NGINX
```
Per-component explanations: [`docs/architecture.md`](docs/architecture.md).

## 4. Repository structure
```
.
|-- README.md                                  <- you are here
|-- .github/workflows/cicd.yaml                # CI/CD (must be at the repo root)
|-- .gitignore  .gitattributes
|-- problem-statement-1-wisecow/
|   |-- Dockerfile  .dockerignore  kind-config.yaml  README.md
|   |-- application-source/wisecow.sh          # original app, unmodified (+ LICENSE)
|   |-- k8s/                                   # namespace, deployment, service, ingress, kustomization
|   |   `-- tls/                               # cert-manager: bootstrap issuer -> local CA -> CA issuer -> certificate
|   `-- tests/check_manifests.py               # cross-reference checks for the manifests
|-- problem-statement-2-monitoring/
|   |-- system-health-monitor/                 # monitor.py, config.json, tests/, sample-output/, README.md
|   `-- application-health-checker/            # health_check.py, config.json, tests/, sample-output/, README.md
`-- docs/
    |-- deployment-guide.md                    # Windows / PowerShell, step by step
    |-- architecture.md  troubleshooting.md  TEST-REPORT.md
    `-- screenshots/README.md                  # screenshot checklist
```

## 5. Prerequisites (Windows 10/11)
Docker Desktop (Linux containers, engine running), kubectl, kind, Git, Python 3.8+ (3.12 recommended), VS Code, a GitHub account.
`monitor.py` is Linux-only: use WSL2 (Ubuntu) on Windows. `health_check.py` runs on Windows, Linux and macOS.
Install commands: [deployment guide, Step 2](docs/deployment-guide.md#step-2---install-prerequisites). Ports **80 and 443** must be free.

## 6. Docker deployment (PS1)
```powershell
cd problem-statement-1-wisecow
docker build -t wisecow:local .
docker run --rm -d --name wisecow-test -p 4499:4499 wisecow:local
curl.exe http://localhost:4499          # prints HTTP/1.1 200 and a cow
docker rm -f wisecow-test
```
What the image does: `debian:bookworm-slim` + `cowsay fortune-mod fortunes-min netcat-openbsd` (no recommended extras), runs as non-root UID 10001 in `/app`, listens on **4499**, strips Windows CRLF from the script. `.dockerignore` keeps manifests, docs, keys and `.git` out of the build context. Build context = the `problem-statement-1-wisecow` folder (that is why the commands `cd` there).

## 7. Kubernetes deployment (PS1)
```powershell
# from the repository root
docker build -t wisecow:local problem-statement-1-wisecow
kind create cluster --config problem-statement-1-wisecow/kind-config.yaml
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.10.1/deploy/static/provider/kind/deploy.yaml
kubectl wait -n ingress-nginx --for=condition=ready pod -l app.kubernetes.io/component=controller --timeout=240s
kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.14.5/cert-manager.yaml
kubectl wait -n cert-manager --for=condition=ready pod --all --timeout=240s
kind load docker-image wisecow:local --name wisecow
kubectl apply -k problem-statement-1-wisecow/k8s
kubectl -n wisecow rollout status deployment/wisecow --timeout=180s
```
Then add `127.0.0.1 wisecow.local` to the Windows hosts file (Administrator PowerShell) - see the guide, Step 8.
This local deployment needs **no GitHub, no GHCR and no registry credentials**.

What is deployed: namespace `wisecow`; Deployment (2 replicas, readiness + liveness probes, CPU/memory requests and limits, non-root, read-only root filesystem, all capabilities dropped); ClusterIP Service `wisecow:80 -> 4499`; Ingress (`ingressClassName: nginx`, host `wisecow.local`, TLS secret `wisecow-tls`, HTTP->HTTPS redirect).

## 8. TLS setup (cert-manager)

`wisecow.sh` (Bash + netcat) cannot speak TLS, so **TLS ends at the Ingress**; inside the cluster Ingress -> Pod is plain HTTP.

cert-manager builds a small private PKI from four objects in `k8s/tls/`:

1. `ClusterIssuer selfsigned-bootstrap` - can sign one thing: our CA.
2. `Certificate wisecow-local-ca` (`isCA: true`) - the local Certificate Authority.
3. `ClusterIssuer wisecow-ca-issuer` - signs certificates with that CA.
4. `Certificate wisecow-tls` - the `wisecow.local` server certificate, stored in Secret `wisecow-tls` and used by the Ingress. It renews itself 15 days before expiry.

### Self-signed vs locally trusted vs publicly trusted
| | What it is | Who trusts it | In this project |
|---|---|---|---|
| **Self-signed certificate** | A certificate signed by its **own** key (issuer = subject). | Nobody by default. Each client must be told to trust *that exact certificate*, and each renewal makes a new one to trust. | Only the bootstrap CA certificate is self-signed (it is the root). |
| **Locally trusted certificate** | A server certificate signed by **your own CA** (e.g. cert-manager's local CA or `mkcert`), after you add that **CA** to your machine's trust store once. | Only machines where you installed the CA. Every certificate the CA issues is then accepted, including renewals. | `wisecow-tls` is signed by `wisecow-local-ca`. It becomes "locally trusted" **only after you import the CA** (guide Step 8e). |
| **Publicly trusted certificate** | Signed by a CA that ships in every OS/browser (e.g. Let's Encrypt). | Everyone. Needs a real domain you own. | Not possible for `wisecow.local`. |

Until you trust the CA, a browser shows "Your connection is not private" and `curl` returns exit code 60. That is **expected**: the connection is encrypted but the issuer is unknown to your computer.

> **Honest status:** TLS issuance by cert-manager **has not been run in the environment where this project was prepared** (no Kubernetes there). The certificate chain and the `--ca-cert` verification logic were tested with `openssl`-generated certificates (see [TEST-REPORT](docs/TEST-REPORT.md)). Verify issuance on your PC with guide Step 8: `kubectl -n wisecow get certificate` must show `READY True`.

## 9. GitHub Actions CI/CD

File: `.github/workflows/cicd.yaml`. Triggers: push to `main`, pull requests to `main`, manual run.

| Job | Runs on | What it does |
|---|---|---|
| `test` | GitHub-hosted | Python unit tests + end-to-end scenarios, `kustomize` render, manifest cross-checks, `kubeconform` schema validation |
| `build` (needs `test`) | GitHub-hosted | `docker build`, smoke test, log in to GHCR with `GITHUB_TOKEN`, push `:<full commit SHA>` and `:latest`, check the package is public. **Pull requests build and test but never push.** |
| `deploy` (needs `build`) | **Your self-hosted runner** | Opt-in. Checks anonymous pull works, renders manifests with the new image, `kubectl apply`, waits for rollout, confirms the running image equals the SHA image, then an informational HTTPS check with a verified certificate |

Security and design points:
- Workflow default permission is `contents: read`; only `build` gets `packages: write`.
- No secrets to create. `GITHUB_TOKEN` is generated per run. Never create a personal access token for this project.
- GitHub-hosted runners **cannot** reach your laptop's cluster, so the workflow does not pretend to deploy from them. CI always runs on its own; `deploy` runs only when you enable it **and** your runner is online.
- Image name: `ghcr.io/<lowercase-owner>/wisecow:<git-sha>`.

### GHCR configuration (public package)
1. Push to `main` and let `build` succeed. The first push creates the package (private by default).
2. GitHub > your profile picture > **Your profile** > **Packages** > `wisecow` > **Package settings** > **Danger Zone** > **Change visibility** > **Public** > type the package name > confirm.
3. Verify with no credentials:
```powershell
docker logout ghcr.io
docker pull ghcr.io/<you>/wisecow:latest
```
4. Keep the **repository** public too (Settings > General shows the *Public* badge; never switch it to Private).
5. Because the package is public, the kind cluster pulls it **without** `imagePullSecrets` (none are configured). The workflow verifies anonymous pull before deploying.

### Self-hosted runner (Windows PowerShell)
Why: only your PC can reach the local kind cluster. The runner is a small agent on your PC that polls GitHub (outbound only; no ports opened).
```powershell
# GitHub: repo > Settings > Actions > Runners > New self-hosted runner > Windows x64.
# Copy the download commands shown there (they contain a short-lived registration token). Then:
mkdir $HOME\actions-runner; cd $HOME\actions-runner
#   ...paste the Invoke-WebRequest / Expand-Archive commands from the GitHub page...
.\config.cmd --url https://github.com/<you>/<repo> --token <TOKEN_FROM_GITHUB_PAGE> --labels windows
.\run.cmd            # keep this window open; it must say "Listening for Jobs"
```
Run it **interactively as your own Windows user** (not as a service) so `kubectl` finds your kubeconfig for the `kind-wisecow` context. Docker Desktop must be running. Then enable CD: repo > Settings > Secrets and variables > Actions > **Variables** > `ENABLE_CD` = `true`, or run the workflow manually with **deploy** ticked. Turn CD off by deleting the variable. Full details: [deployment guide, Step 11](docs/deployment-guide.md#step-11---self-hosted-runner-for-local-cd).

## 10. Python monitoring scripts (PS2)

### A. System Health Monitoring - `monitor.py` (Linux)
Checks CPU, memory, disk and running processes against thresholds in `config.json`; alerts on the console and in a timestamped log.
```bash
cd problem-statement-2-monitoring/system-health-monitor
python3 monitor.py --once                                         # exit 0 = healthy, 1 = alert
python3 monitor.py --once --mem-threshold 1 --disk-threshold 1    # forces alerts
python3 monitor.py --count 5 --interval 10                        # repeated checks
```
### B. Application Health Checker - `health_check.py`
HTTP/HTTPS status, response time, timeouts, retries, repeated monitoring, timestamped logs. **TLS certificates are verified by default.**
```powershell
cd problem-statement-2-monitoring\application-health-checker
python health_check.py http://localhost:4499                       # plain Wisecow (docker run)
python health_check.py https://wisecow.local --ca-cert ..\..\wisecow-ca.crt -n 5 -i 2 --retries 2
python health_check.py -c config.json                              # settings from the config file
```
- **Healthy = status 200-299** (configurable: `--expected-status "200-299,301"`). 3xx, 4xx and 5xx are DOWN unless you allow them.
- **Local/private CA:** `--ca-cert FILE` (config key `ca_cert_path`) keeps verification ON while trusting your CA.
- **`--insecure`** (config `insecure_skip_tls_verify`) switches verification OFF. Default is `false`; use it only for a quick test, never as the normal setting.
- TLS certificate problems (`TLS_CERT_ERROR`), timeouts (`TIMEOUT`), refused connections, DNS errors and bad status codes are reported with different reason codes.

Options and exit codes: each folder's `README.md`.

## 11. Testing
```powershell
# Python unit tests (stdlib only)
cd problem-statement-2-monitoring\application-health-checker ; python -m unittest discover -s tests -v ; python tests\run_tests.py
# system monitor tests need Linux/WSL2:
#   cd problem-statement-2-monitoring/system-health-monitor && python3 -m unittest discover -s tests -v
# manifest cross-checks (needs: pip install pyyaml)
python problem-statement-1-wisecow\tests\check_manifests.py
# against your deployed Wisecow, with certificate verification ON
python problem-statement-2-monitoring\application-health-checker\tests\run_tests.py --real https://wisecow.local --ca-cert wisecow-ca.crt
```
Results of everything that was actually executed, and what was not: [`docs/TEST-REPORT.md`](docs/TEST-REPORT.md). The same tests run automatically in the CI `test` job.

## 12. Troubleshooting
[`docs/troubleshooting.md`](docs/troubleshooting.md) - tables for Docker, kind, TLS, Windows networking, GitHub Actions and the monitoring scripts.

## 13. Screenshots checklist
[`docs/screenshots/README.md`](docs/screenshots/README.md) lists 17 screenshots with the command for each.

## 14. Explaining this project in an interview (60 seconds)
"Wisecow is a Bash/netcat app. I containerised it with a small non-root Debian image, deployed it to a kind cluster with a Deployment, Service and NGINX Ingress, and got HTTPS from cert-manager using a local CA. GitHub Actions tests the code, builds the image and pushes it to a public GHCR package tagged with the commit SHA. Because GitHub's runners cannot reach my laptop, deployment is a separate job on a self-hosted runner. For problem 2 I wrote a Linux system monitor and an application health checker that verifies TLS certificates, classifies failures, retries and logs with timestamps, and I used it to check the deployed Wisecow."

## 15. Known limitations
- TLS issuance, the kind deployment, GHCR push and the self-hosted runner depend on your machine and GitHub account; the commands and expected output are in the guide.
- Wisecow serves **one connection at a time**, so probes are tolerant and the health checker has `--retries`.
- Add-on versions are pinned (ingress-nginx v1.10.1, cert-manager v1.14.5, Kubernetes node 1.29). The upstream ingress-nginx project has announced its retirement; check its status before using it beyond this assessment.

## Credits
Wisecow by [nyrahul](https://github.com/nyrahul/wisecow), Apache-2.0 (license kept in `application-source/`).
