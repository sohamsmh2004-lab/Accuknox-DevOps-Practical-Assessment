# Architecture and component guide

## End-to-end flow

```
Developer --git push--> GitHub (public repo)
                          |
                          v
                 GitHub Actions: CI (GitHub-hosted runner)
                   test : Python tests, kustomize + kubeconform + manifest checks
                   build: docker build, smoke test, login to GHCR with GITHUB_TOKEN,
                          push :<commit-sha> and :latest
                          |
                          v
                 GHCR (public package ghcr.io/<owner>/wisecow)
                          |            ^
                          |            | image pull (anonymous, public)
                          v            |
                 GitHub Actions: deploy job (SELF-HOSTED runner on your PC)
                   anonymous-pull check, kubectl apply (image = ...:<commit-sha>), rollout status
                          |
                          v
        +------------------ kind cluster (Docker Desktop) -------------------+
        |  Ingress NGINX  <-- HTTPS 443 -- browser/curl (https://wisecow.local)
        |     | presents certificate from Secret "wisecow-tls"                |
        |     | decrypts TLS, forwards plain HTTP                             |
        |     v                                                               |
        |  Service wisecow :80 --> Pod wisecow :4499 (x2) --> wisecow.sh      |
        |                                                                     |
        |  cert-manager: selfsigned issuer -> local CA -> Certificate         |
        |  wisecow.local -> Secret wisecow-tls (auto-renewed)                 |
        +---------------------------------------------------------------------+
Application Health Checker (Problem 2) --HTTPS--> https://wisecow.local
```

Name resolution on Windows: hosts file `127.0.0.1 wisecow.local` -> kind maps host
ports 80/443 into the node -> Ingress NGINX listens there (`ingress-ready` node label + host ports).

## Component reference

### Docker image (`Dockerfile`)
- **What / why:** packages the script plus `bash`, `nc`, `fortune`, `cowsay` so it runs identically anywhere.
- **How here:** `debian:bookworm-slim`, installs packages without recommends, runs as UID 10001 in `/app`, exposes 4499, CRLF-safe; no `# syntax=` directive so no extra image download is needed to build.
- **Verify:** `docker run --rm -d -p 4499:4499 wisecow:local` then `curl.exe http://localhost:4499`.
- **Common errors:** `exec ./wisecow.sh: no such file or directory` = CRLF line endings (already handled); `fortune: command not found` = `/usr/games` not on PATH (set in Dockerfile).

### Deployment (`k8s/deployment.yaml`)
- **What / why:** keeps 2 identical pods running and performs rolling updates when the image changes.
- **How here:** readiness probe gates traffic until the app answers; liveness probe restarts a hung pod; `maxUnavailable: 0` keeps the app up during updates; read-only root filesystem + `/tmp` emptyDir because the script creates a named pipe.
- **Verify:** `kubectl -n wisecow get pods` (1/1 Running), `kubectl -n wisecow describe deployment wisecow`.
- **Common errors:** `ErrImagePull`/`ImagePullBackOff` (image not loaded into kind or GHCR package private); `CrashLoopBackOff` (`kubectl -n wisecow logs <pod>`).

### Service (`k8s/service.yaml`)
- **What / why:** a stable virtual IP and DNS name (`wisecow.wisecow.svc`) load-balancing across pods whose IPs change.
- **How here:** ClusterIP, port 80 -> named port `http` (4499). Only reachable inside the cluster; the Ingress is the public door.
- **Verify:** `kubectl -n wisecow get endpoints wisecow` lists two pod IPs.

### Ingress NGINX (`k8s/ingress.yaml`)
- **What / why:** an Ingress is a routing rule; the NGINX controller is the program that enforces it, giving one HTTPS entry point instead of a port per service.
- **How here:** host `wisecow.local`, path `/` -> Service `wisecow:80`; `tls` section points to Secret `wisecow-tls`; HTTP is redirected to HTTPS.
- **Verify:** `kubectl -n wisecow get ingress`; `kubectl -n ingress-nginx logs deploy/ingress-nginx-controller`.
- **Common errors:** `failed calling webhook "validate.nginx.ingress.kubernetes.io"` (controller not ready yet - wait and re-apply); 503 (no ready pods); 404 default backend (wrong Host header/hostname).

### cert-manager and TLS (`k8s/tls/`)
- **What:** a controller that creates and renews certificates declared as Kubernetes `Certificate` objects.
- **How certificates are issued here (4 objects):**
  1. `ClusterIssuer selfsigned-bootstrap` - can sign anything with its own key.
  2. `Certificate wisecow-local-ca` (`isCA: true`) - signed by (1); becomes our private Certificate Authority, stored in Secret `wisecow-local-ca` (namespace `cert-manager`).
  3. `ClusterIssuer wisecow-ca-issuer` - signs requests using the CA secret from (2).
  4. `Certificate wisecow-tls` - requests a certificate for `wisecow.local` from (3); cert-manager generates the key, gets it signed and writes Secret `wisecow-tls` (`tls.crt`, `tls.key`, `ca.crt`). It renews 15 days before expiry.
- **How TLS works here:** the client connects to the Ingress on 443 and asks for `wisecow.local`; NGINX presents `tls.crt`; the client checks the certificate's name and that it was signed by a CA it trusts, then both sides agree on session keys. Traffic from the Ingress to the pod stays inside the cluster as plain HTTP (the app cannot do TLS).
- **Trusted vs self-signed:** a *bare self-signed* certificate signs itself, so every client must trust that exact certificate, and each renewal creates a new one to trust. Our *local CA* approach lets you trust one CA once (import `ca.crt`) and every certificate it issues is accepted. Neither is **publicly trusted**: no browser ships with your CA, so strangers' machines show a warning. Public trust requires a public CA (e.g. Let's Encrypt via cert-manager ACME) and a real domain you own.
- **Verify:** `kubectl -n wisecow get certificate` (READY True); `curl.exe -kv https://wisecow.local` shows issuer `wisecow-local-ca`.
- **Common errors:** Certificate stays `False` (`kubectl -n wisecow describe certificate wisecow-tls`, `kubectl get clusterissuer`); browser warning (expected until the CA is imported).

### kind
- **What / why:** runs a Kubernetes cluster inside Docker containers - free, fast, disposable.
- **How here:** `kind-config.yaml` pins Kubernetes 1.29 (supported by the pinned add-ons), labels the node `ingress-ready` and maps host 80/443 into it on `127.0.0.1` only. Images built locally are copied in with `kind load docker-image` (a kind node cannot see your Docker Desktop image store).
- **Verify:** `kubectl get nodes`. **Errors:** port 80/443 already in use when creating the cluster.

### GitHub Actions pipeline (`.github/workflows/cicd.yaml`)
- **What / why:** runs build/test/deploy automatically on every push to `main`.
- **`test` job (GitHub-hosted runner):** unit and end-to-end tests of both Python scripts, `kustomize` render, manifest cross-reference checks, `kubeconform` schema validation.
- **`build` job (GitHub-hosted runner, needs `test`):** build -> smoke test the container -> log in to GHCR with the built-in `GITHUB_TOKEN` -> push tags `<commit-sha>` and `latest` -> anonymous-pull check that warns if the package is still private. Pull requests stop before the push.
- **`deploy` job (self-hosted runner, needs `build`):** checks anonymous pull works, renders the manifests with `kubectl kustomize`, replaces `image: wisecow:local` with `ghcr.io/<owner>/wisecow:<sha>`, applies, waits for the rollout and confirms the running image. Opt-in via repository variable `ENABLE_CD=true` or the manual "deploy" checkbox, so a missing runner never breaks CI.
- **Permissions:** default `contents: read`; only `build` gets `packages: write`.
- **GitHub-hosted vs self-hosted:** hosted = ephemeral GitHub VMs, zero maintenance, but on the internet - they cannot reach your laptop's cluster. Self-hosted = an agent on your machine that polls GitHub for jobs; it can reach `kind`, but you maintain it and it runs workflow code on your PC (hence PR protections).
- **Verify:** Actions tab green; `kubectl -n wisecow get deploy wisecow -o wide` shows the SHA tag.
- **Errors:** see troubleshooting.md.

### GHCR (GitHub Container Registry)
- **What / why:** GitHub's image registry; images are named `ghcr.io/<lowercase-owner>/<name>:<tag>`.
- **How here:** authenticates with `GITHUB_TOKEN` (no stored credentials). Tag by commit SHA = every deployment is traceable and immutable; `latest` is a convenience.
- **Public requirement:** new packages are private by default; change to Public so kind can pull without an image-pull secret.

### Problem 2 scripts
- **system-health-monitor/monitor.py:** loop of {sample CPU twice from `/proc/stat`, read `/proc/meminfo`, `disk_usage`, scan `/proc/<pid>/stat`} -> compare with thresholds -> log INFO lines + WARNING `ALERT:` lines to console and file. See its README.
- **application-health-checker/health_check.py:** loop of {HTTP(S) request with a hard timeout and TLS verification (own CA via `--ca-cert`; `--insecure` only as an explicit testing option) -> classify result (status in 200-299 = UP; bad status, timeout, refused, DNS, certificate error = DOWN, each with its own reason code) -> retry -> log with response time} and a final report. Integrates with this project by checking `https://wisecow.local`. See its README.
