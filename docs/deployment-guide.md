# Deployment guide (Windows 10/11, PowerShell)

Follow the steps in order. Every step lists the command, what you should see,
and how to tell it worked. "Expected output" shows the important lines only;
IDs, ages and timestamps will differ on your machine. Run commands from the
**repository root** (the folder containing `README.md`) unless stated.

> Replace `<you>` with your GitHub username and `<repo>` with your repository name.

---
## Step 1 - Download and extract the ZIP
```powershell
Expand-Archive -Path "$HOME\Downloads\Accuknox-DevOps-Practical-Assessment-Final.zip" -DestinationPath "$HOME\Projects" -Force
cd "$HOME\Projects\Accuknox-DevOps-Practical-Assessment"
dir
```
Expected: you see `README.md`, `docs`, `problem-statement-1-wisecow`, `problem-statement-2-monitoring`, and a hidden `.github` folder (`dir -Force`).

## Step 2 - Install prerequisites
Open PowerShell **as Administrator** once:
```powershell
winget install -e --id Docker.DockerDesktop
winget install -e --id Kubernetes.kubectl
winget install -e --id Kubernetes.kind
winget install -e --id Git.Git
winget install -e --id Python.Python.3.12
winget install -e --id Microsoft.VisualStudioCode
```
Then **reboot**, start Docker Desktop and wait until it says "Engine running". In a NEW PowerShell window verify:
```powershell
docker version --format "{{.Server.Version}}"
kubectl version --client
kind version
git --version
python --version
```
Expected: each prints a version number (no "command not found"). If a command is not found, close and reopen PowerShell; if still missing, see troubleshooting.

Also confirm ports 80 and 443 are free (kind will bind them):
```powershell
netstat -ano | findstr /C:":80 " /C:":443 "
```
Expected: no output. If something is listening (IIS, Skype, another web server), stop it first.

## Step 3 - Open the project in VS Code
```powershell
code .
```
Expected: VS Code opens the folder. Check line endings of `wisecow.sh`: the status bar (bottom right) must say **LF**, not CRLF. (`.gitattributes` enforces this, and the Dockerfile also strips CRs, but it is good to know.)

## Step 4 - Build and test the Docker image
```powershell
cd problem-statement-1-wisecow
docker build -t wisecow:local .
docker run --rm -d --name wisecow-test -p 4499:4499 wisecow:local
Start-Sleep 2
curl.exe http://localhost:4499
docker rm -f wisecow-test
cd ..
```
Expected: the build ends with `naming to docker.io/library/wisecow:local`, and `curl.exe` prints
```
HTTP/1.1 200

<pre> ____________________
< some fortune text >
 --------------------
        \   ^__^
         \  (oo)\_______
```
(Wisecow handles one connection at a time. If a second request right after the first returns nothing, wait a second and retry - this is normal for the app.)

## Step 5 - Create the local Kubernetes cluster (kind)
```powershell
kind create cluster --config problem-statement-1-wisecow/kind-config.yaml
kubectl cluster-info --context kind-wisecow
kubectl get nodes
```
The first run downloads the pinned node image `kindest/node:v1.29.2` (about 1 GB) - this can take several minutes. `kind-config.yaml` pins Kubernetes 1.29 because the pinned ingress-nginx and cert-manager versions support it, and publishes ports 80/443 on `127.0.0.1` only.
Expected: `Set kubectl context to "kind-wisecow"`, then
```
NAME                    STATUS   ROLES           AGE   VERSION
wisecow-control-plane   Ready    control-plane   1m    v1.xx.x
```

## Step 6 - Install Ingress NGINX and cert-manager
```powershell
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.10.1/deploy/static/provider/kind/deploy.yaml
kubectl wait --namespace ingress-nginx --for=condition=ready pod --selector=app.kubernetes.io/component=controller --timeout=240s

kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.14.5/cert-manager.yaml
kubectl wait --namespace cert-manager --for=condition=ready pod --all --timeout=240s
```
Expected: lines ending in `condition met` for the ingress controller pod and for the three cert-manager pods (`cert-manager`, `cainjector`, `webhook`).
Do not continue until both waits succeed - applying the manifests too early gives webhook errors.

## Step 7 - Deploy Wisecow
```powershell
kind load docker-image wisecow:local --name wisecow
kubectl apply -k problem-statement-1-wisecow/k8s
kubectl -n wisecow rollout status deployment/wisecow --timeout=180s
kubectl -n wisecow get pods,svc,ingress
```
Expected:
```
deployment "wisecow" successfully rolled out
pod/wisecow-xxxxx-aaaaa   1/1   Running
pod/wisecow-xxxxx-bbbbb   1/1   Running
service/wisecow           ClusterIP   10.96.x.x   <none>   80/TCP
ingress.networking.k8s.io/wisecow   nginx   wisecow.local   ...   80, 443
```
Quick app test that bypasses Ingress and TLS (in a second window, Ctrl+C to stop):
```powershell
kubectl -n wisecow port-forward svc/wisecow 8080:80
curl.exe http://localhost:8080
```

## Step 8 - Verify HTTPS
**8a. hosts file** (Windows does not know `wisecow.local`). In an **Administrator** PowerShell:
```powershell
Add-Content -Path "$env:windir\System32\drivers\etc\hosts" -Value "127.0.0.1 wisecow.local"
ping -n 1 wisecow.local
```
Expected: `Pinging wisecow.local [127.0.0.1]`. (The hosts file maps a name to an IP before any DNS lookup. kind publishes the Ingress on your PC's 127.0.0.1:443.)

**8b. certificate issued**
```powershell
kubectl -n wisecow get certificate
kubectl get clusterissuer
```
Expected: `wisecow-tls   True   wisecow-tls` (READY=True) and both ClusterIssuers `True`. If READY stays False for over a minute: `kubectl -n wisecow describe certificate wisecow-tls`.

**8c. curl (quick look only)**
```powershell
curl.exe -k https://wisecow.local
```
Expected: the cow. `-k` skips certificate verification because your PC does not trust the local CA yet; it only proves the Ingress answers over TLS. The *verified* check is 8e.

**8d. See what certificate the server presents**
```powershell
curl.exe -kv https://wisecow.local 2>&1 | Select-String "subject:|issuer:|expire date|SSL connection"
```
Expected: `subject: CN=wisecow.local`, `issuer: CN=wisecow-local-ca`.

**8e. Verify properly (no `-k`) by trusting the local CA**
```powershell
$b64 = kubectl -n wisecow get secret wisecow-tls -o "jsonpath={.data.ca\.crt}"
[IO.File]::WriteAllBytes("$PWD\wisecow-ca.crt", [Convert]::FromBase64String($b64))
curl.exe --ssl-no-revoke --cacert wisecow-ca.crt https://wisecow.local
```
Expected: the cow with no certificate error. (`wisecow-ca.crt` is ignored by `.gitignore`; never commit it.)
For the **browser**, trust the CA for your Windows user, then restart the browser:
```powershell
Import-Certificate -FilePath .\wisecow-ca.crt -CertStoreLocation Cert:\CurrentUser\Root
```
Windows shows a security prompt - click Yes. Open https://wisecow.local: you should see a padlock. Firefox keeps its own store; use "Advanced > Accept the Risk" there.
Remove it when finished:
```powershell
Get-ChildItem Cert:\CurrentUser\Root | Where-Object Subject -like "*wisecow-local-ca*" | Remove-Item
```
Without importing, the browser shows "Your connection is not private" - **expected** for a private CA: it is encrypted but not publicly trusted.

## Step 9 - Create the PUBLIC GitHub repository and push
The repository **must be public** (assessment requirement, and it lets the cluster pull the image anonymously).

1. GitHub > New repository > name e.g. `accuknox-devops-assessment` > choose **Public** > do NOT add README/.gitignore (we already have them) > Create.
2. Push:
```powershell
git init -b main
git add .
git status
git commit -m "Accuknox DevOps assessment"
git remote add origin https://github.com/<you>/<repo>.git
git push -u origin main
```
Before committing, `git status` must NOT list `.crt`, `.key`, `kubeconfig` or `.log` files.

3. **Verify the repository is public** (any of these):
   - Open `https://github.com/<you>/<repo>` in a private/incognito window while logged out. If you can see the files, it is public.
   - `curl.exe -s -o NUL -w "%{http_code}" https://api.github.com/repos/<you>/<repo>` -> must print `200` (a private repo prints `404` to anonymous callers).
   - Repo page shows the **Public** badge next to the name; Settings > General > Danger Zone shows "Change visibility" offering Private.

**Secrets you must configure yourself:** none are required. The pipeline logs in to GHCR with the automatic `GITHUB_TOKEN`, which GitHub creates per run. Do NOT create a personal access token and do NOT put credentials in any file. The only optional setting is the repository *variable* `ENABLE_CD` (Step 11).

## Step 10 - Run the pipeline and make the GHCR package public
1. After the push, open the repo > **Actions** > "Wisecow CI-CD". The `Build, test and push image` job should turn green. (The CD job is skipped until Step 11 - that is intended.)
2. Settings > Actions > General > Workflow permissions: the default "Read repository contents" is fine; the workflow requests `packages: write` itself.
3. **Make the package public** (the first push creates it as private):
   GitHub profile picture > Your profile > **Packages** > `wisecow` > **Package settings** > Danger Zone > **Change visibility** > **Public** > type the package name to confirm.
4. **Verify it is public** - an anonymous pull must work:
```powershell
docker logout ghcr.io
docker pull ghcr.io/<you>/wisecow:latest
```
Expected: `Status: Downloaded newer image for ghcr.io/<you>/wisecow:latest`. If you get `unauthorized` or `denied`, the package is still private. The CI log also prints "GHCR package is PUBLIC" or a warning.
5. Verify the SHA tag: Packages > wisecow > the tag list contains the 40-character commit SHA and `latest`.

## Step 11 - Self-hosted runner for local CD
**Why:** GitHub-hosted runners are VMs in GitHub's data centres. They cannot reach `127.0.0.1` on your laptop, so they cannot run `kubectl` against your kind cluster. A *self-hosted runner* is a small agent on your PC that pulls jobs from GitHub (outbound connection only - no inbound ports needed), so the CD job runs where the cluster is.

1. Repo > Settings > Actions > Runners > **New self-hosted runner** > Windows / x64. GitHub shows download commands and a **registration token** (short-lived; never commit or share it). In a normal (non-admin) PowerShell:
```powershell
mkdir $HOME\actions-runner; cd $HOME\actions-runner
# 1) paste the "Download" block from the GitHub page (Invoke-WebRequest ... ; Expand-Archive ...)
# 2) then configure and start:
.\config.cmd --url https://github.com/<you>/<repo> --token <TOKEN_FROM_GITHUB_PAGE> --labels windows
.\run.cmd
```
Answer the prompts with Enter (default runner group, default name, default work folder). **Do not** answer Y to "run as service": a Windows service runs as a different account that cannot see your `kubectl` configuration.
Expected: `Connected to GitHub` and `Listening for Jobs`; the repo's Runners page shows the runner **Idle**. Keep this window open, signed in as the same Windows user that created the kind cluster. Docker Desktop must be running.
Check the tools the CD job uses are visible to the runner (same PowerShell window):
```powershell
kubectl config get-contexts        # kind-wisecow must be listed
docker version --format "{{.Server.Version}}"
```
To remove the runner later: `.\config.cmd remove --token <NEW_TOKEN_FROM_GITHUB_PAGE>`.
2. Enable CD: Settings > Secrets and variables > Actions > **Variables** > New repository variable: `ENABLE_CD` = `true`.
3. Trigger it: make a small change under `problem-statement-1-wisecow/`, e.g. edit a comment in `k8s/deployment.yaml`, then
```powershell
git add .; git commit -m "Trigger CD"; git push
```
   or run manually: Actions > Wisecow CI-CD > Run workflow > tick **deploy**.
4. Verify:
```powershell
kubectl -n wisecow get deployment wisecow -o wide
```
Expected: the `IMAGES` column shows `ghcr.io/<you>/wisecow:<40-char-sha>`, matching the commit that triggered the run. Because the package is public, kind pulls it with no credentials.

What the `deploy` job does, in order: verify the cluster -> verify the GHCR image is pullable **anonymously** (fails with a clear message if the package is still private) -> render manifests and swap in the SHA image -> `kubectl apply` -> wait for rollout -> confirm the running image equals the SHA image -> informational HTTPS check using the cluster's CA (needs the hosts-file entry from Step 8a).

**Turning CD off:** delete the `ENABLE_CD` variable (or set it to anything but `true`) - CI keeps working. If the runner is offline, the CD job just waits queued; CI is unaffected.

**Security note for public repos:** a self-hosted runner executes workflow code on your PC. This pipeline runs CD only for pushes/manual runs (never for pull requests), but also set Settings > Actions > General > "Fork pull request workflows from outside collaborators" > **Require approval for all outside collaborators**. Stop `run.cmd` when you are not using it.

## Step 12 - Run the system health monitor (Linux/WSL2)
```powershell
wsl --install -d Ubuntu     # one-time, then reboot; skip if you already have WSL
wsl
```
Inside Ubuntu (your Windows files are under `/mnt/c/Users/<you>/Projects/...`):
```bash
cd /mnt/c/Users/<you>/Projects/Accuknox-DevOps-Practical-Assessment/problem-statement-2-monitoring/system-health-monitor
python3 monitor.py --once
python3 monitor.py --once --mem-threshold 1 --disk-threshold 1   # forces alerts
cat system_health.log
```
Expected: a report with `ok` / `ALERT` per metric and `[WARNING] ALERT: ...` lines (see `sample-output/`).
Alternative without WSL: see the Docker command in that folder's README.

## Step 13 - Run the application health checker against Wisecow
From Windows PowerShell (Python installed in Step 2). First make sure `wisecow-ca.crt` exists in the repository root (Step 8e); `config.json` expects it next to where you run the command, so run `copy ..\..\wisecow-ca.crt .` or edit `ca_cert_path`.
```powershell
cd problem-statement-2-monitoring\application-health-checker
python health_check.py https://wisecow.local --ca-cert ..\..\wisecow-ca.crt -n 5 -i 2 --retries 2
python health_check.py -c config.json          # same, settings from config.json (ca_cert_path points to wisecow-ca.crt)
python tests\run_tests.py --real https://wisecow.local --ca-cert ..\..\wisecow-ca.crt
```
Expected: `UP  url=https://wisecow.local status=200 response_time=..ms ... code=OK`, a HEALTH REPORT with 100% availability, and `17/17 scenarios passed` (16 local + your real Wisecow).
Prove DOWN detection - scale Wisecow to zero (the Ingress then answers 503), check, and restore:
```powershell
kubectl -n wisecow scale deployment wisecow --replicas=0
python health_check.py https://wisecow.local --ca-cert ..\..\wisecow-ca.crt     # expect DOWN, code=BAD_STATUS, status=503
kubectl -n wisecow scale deployment wisecow --replicas=2
```
Prove that certificate verification is really ON - the same check without the CA must fail:
```powershell
python health_check.py https://wisecow.local        # expect DOWN, code=TLS_CERT_ERROR (CA not trusted)
```

## Step 14 - Capture screenshots
Take them per [`screenshots/README.md`](screenshots/README.md) (17 shots, with the command for each).

## Step 15 - Final push
```powershell
cd $HOME\Projects\Accuknox-DevOps-Practical-Assessment
git add .
git status        # make sure no keys, tokens, kubeconfig, .crt or .log files are listed
git commit -m "Add screenshots and final documentation"
git push
```
Then re-check: repository is Public (Step 9), GHCR package is Public (Step 10), the latest Actions run is green.

---
## Clean up
```powershell
kind delete cluster --name wisecow
```
Remove the `wisecow.local` line from the hosts file (as Administrator) if you no longer need it.
