# Problem Statement 1 - Wisecow on Kubernetes with TLS and CI/CD

Containerises https://github.com/nyrahul/wisecow, deploys it to Kubernetes
behind an HTTPS Ingress, and automates build + deploy with GitHub Actions.

| Path | Purpose |
|---|---|
| `application-source/wisecow.sh` | Original, unmodified Wisecow script (Apache-2.0) |
| `Dockerfile`, `.dockerignore` | Container image (Debian slim, non-root) |
| `kind-config.yaml` | Local cluster (Kubernetes 1.29) with host ports 80/443 mapped on 127.0.0.1 |
| `k8s/namespace.yaml` | `wisecow` namespace |
| `k8s/deployment.yaml` | 2 replicas, probes, hardened security context |
| `k8s/service.yaml` | ClusterIP Service, port 80 -> container 4499 |
| `k8s/ingress.yaml` | HTTPS entry point for `wisecow.local` |
| `k8s/tls/*.yaml` | cert-manager: bootstrap issuer -> local CA -> CA issuer -> server certificate |
| `k8s/kustomization.yaml` | Lets you apply everything with one command |
| `tests/check_manifests.py` | 22 cross-reference checks (labels, selectors, ports, Ingress backend, TLS secret, issuers) |
| `../.github/workflows/cicd.yaml` | CI/CD pipeline (must live at the repo root) |

Step-by-step Windows instructions: [`../docs/deployment-guide.md`](../docs/deployment-guide.md)

## Key design decisions (and why)

1. **TLS terminates at the Ingress.** `wisecow.sh` is a Bash+netcat script that
   cannot speak TLS. The NGINX Ingress controller presents the certificate to
   the browser and forwards plain HTTP to the pod inside the cluster.
2. **Local-CA certificate chain.** cert-manager first creates a private CA, then
   signs the `wisecow.local` certificate with it. You can export and trust that
   one CA, which gives a real "padlock" locally - impossible with a bare
   self-signed leaf certificate.
3. **Local image by default, GHCR in CD.** The manifest uses `wisecow:local`, so
   the cluster works with zero registry credentials. The CD job swaps in
   `ghcr.io/<owner>/wisecow:<commit-sha>`.
4. **Tolerant probes.** Wisecow handles one connection at a time and briefly
   stops listening between requests (observed when testing), so probes allow
   several failures before restarting the pod.
5. **Hardened pod.** Non-root user, read-only root filesystem (only `/tmp` is
   writable), all Linux capabilities dropped, no service-account token mounted.

## Verify (after following the deployment guide)

```powershell
kubectl -n wisecow get pods,svc,ingress,certificate
curl.exe -k https://wisecow.local                                   # quick look, skips verification
curl.exe --ssl-no-revoke --cacert wisecow-ca.crt https://wisecow.local   # verified (guide Step 8e exports the CA)
```

## Exact build and run commands
```powershell
cd problem-statement-1-wisecow
docker build -t wisecow:local .
docker run --rm -d --name wisecow-test -p 4499:4499 wisecow:local
curl.exe http://localhost:4499
docker rm -f wisecow-test
```
