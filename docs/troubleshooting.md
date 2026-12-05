# Troubleshooting

Start with: `kubectl get pods -A` and `kubectl -n wisecow describe pod <name>`.

## Docker / image
| Symptom | Cause | Fix |
|---|---|---|
| `error during connect ... docker_engine` | Docker Desktop not running | Start Docker Desktop, wait for "Engine running" |
| Container exits at once; `no such file or directory` for `wisecow.sh` | CRLF line endings from Windows checkout | Keep `.gitattributes`; `git add --renormalize .`; rebuild (Dockerfile also strips `\r`) |
| `Install prerequisites.` in container logs | cowsay/fortune missing | Rebuild without cache: `docker build --no-cache -t wisecow:local .` |
| `curl` returns nothing on 2nd quick request | Wisecow serves one connection at a time | Wait a second; use `--retries` in the health checker |

## kind / Kubernetes
| Symptom | Fix |
|---|---|
| `kind create cluster` fails: port already allocated | Free ports 80/443 (`netstat -ano \| findstr /C:":80 " /C:":443 "`), then `kind delete cluster --name wisecow` and recreate |
| `kubectl` talks to the wrong cluster | `kubectl config use-context kind-wisecow` |
| `ErrImagePull` / `ImagePullBackOff` on `wisecow:local` | Run `kind load docker-image wisecow:local --name wisecow`, then `kubectl -n wisecow rollout restart deployment/wisecow` |
| `ImagePullBackOff` on `ghcr.io/...` | GHCR package is private - make it Public; check name is lowercase and the SHA tag exists |
| Pod `CrashLoopBackOff` | `kubectl -n wisecow logs <pod> --previous`; check for read-only filesystem errors |
| Pod Running but not Ready | Probe failing: `kubectl -n wisecow describe pod <pod>`; `kubectl -n wisecow port-forward <pod> 8080:4499` and curl it |
| `no matches for kind "Certificate"` / `ClusterIssuer` | cert-manager not installed yet - do Step 6 first |
| `failed calling webhook ... ingress-nginx` or `cert-manager-webhook` | Controller/webhook still starting: re-run the `kubectl wait` commands, then re-apply |
| Ingress returns 503 | No Ready pods or no endpoints: `kubectl -n wisecow get endpoints wisecow` |
| Ingress returns 404 | Wrong hostname: use `https://wisecow.local`, not `localhost`; or send `--host-header wisecow.local` |

## TLS
| Symptom | Fix |
|---|---|
| Certificate READY=False | `kubectl -n wisecow describe certificate wisecow-tls` ; `kubectl get clusterissuer` (both must be Ready); `kubectl -n cert-manager logs deploy/cert-manager` |
| Browser "not private" | Expected with a private CA; import `wisecow-ca.crt` (guide Step 8e) |
| curl exit code 60 | Certificate not trusted: use `-k` or `--cacert wisecow-ca.crt` |
| curl `schannel: ... revocation` error on Windows | Add `--ssl-no-revoke` |
| `health_check.py`: `TLS_CERT_ERROR ... unable to get local issuer certificate` | Expected without the CA. Pass `--ca-cert wisecow-ca.crt` (guide Step 8e). Do **not** switch on `--insecure` as a fix |
| `health_check.py`: `Hostname mismatch` | Use `https://wisecow.local`, not an IP or `localhost` |
| `health_check.py`: `CA certificate file not found` | Export the CA first (Step 8e) and check the path (relative to where you run the command) |
| `ca.crt` is empty in secret `wisecow-tls` | Certificate not Ready yet; wait, then `kubectl -n wisecow get certificate` |
| Serves "Kubernetes Ingress Controller Fake Certificate" | Secret `wisecow-tls` not ready yet or hostname mismatch; wait for the Certificate to be Ready |

## Windows networking
| Symptom | Fix |
|---|---|
| `wisecow.local` not found | Add the hosts entry as Administrator (guide Step 8a); `ipconfig /flushdns` |
| Slow lookups for `.local` names | The hosts entry avoids mDNS delays; make sure it exists |
| `curl` in PowerShell shows odd errors | PowerShell's `curl` may be an alias; use `curl.exe` |

## GitHub Actions
| Symptom | Fix |
|---|---|
| CI: `denied: permission_denied: write_package` | Workflow needs `packages: write` (already set). If the package already exists from a different owner/PAT, delete it and re-run, or grant the repo access under Package settings > Manage Actions access |
| Push fails: repository name must be lowercase | The workflow lowercases the owner; avoid uppercase image names |
| Workflow does not start | It must be at `.github/workflows/` in the repo ROOT; check Actions are enabled and you pushed to `main` |
| CD job stays "Waiting for a runner" | Your runner is offline: start `run.cmd`, or turn CD off (delete `ENABLE_CD`) |
| CD: `Cannot reach cluster 'kind-wisecow'` | Docker Desktop stopped, cluster deleted, or runner not running as your Windows user |
| CD: `kubectl is not recognized` | Install kubectl, then restart the runner so it picks up the new PATH |
| CD: rollout timeout | `kubectl -n wisecow describe pod ...` - usually the GHCR package is private |
| CD: `Anonymous pull of ghcr.io/... failed` | The GHCR package is still private. Make it Public (guide Step 10), re-run the job |
| CD job skipped | Expected unless `ENABLE_CD` is `true` or you ran it manually with "deploy" ticked |
| Anonymous pull check warns "still PRIVATE" | Change the package to Public (guide Step 10) |

## Docker build
| Symptom | Fix |
|---|---|
| `failed to resolve source metadata` / cannot pull `debian:bookworm-slim` | No internet or a proxy blocks Docker Hub; fix Docker Desktop network/proxy settings |
| `E: Unable to locate package` during `apt-get` | Temporary mirror problem or no internet from the build; retry, or `docker build --no-cache` |

## Monitoring scripts
See the "Common errors" tables in each script's README.
