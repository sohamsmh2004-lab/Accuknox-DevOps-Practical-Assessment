# System Health Monitor (`monitor.py`)

**What:** checks CPU, memory, disk and processes on a **Linux** host against
configurable thresholds; alerts appear on the console and in a timestamped log file.
**Requires:** Linux + Python 3.8+. No third-party packages (reads `/proc`).
On Windows, run it inside WSL2 (`wsl --install -d Ubuntu`) or use the Docker option below.

## How each number is calculated
| Metric | Calculation |
|---|---|
| **CPU %** | Reads the first line of `/proc/stat` twice (`cpu_sample_seconds` apart). Busy % = 100 x (1 - idle delta / total delta). *idle* = idle + iowait. *total* = the first eight fields only (user, nice, system, idle, iowait, irq, softirq, steal): `guest` time is already inside `user`, so adding it would count it twice. |
| **Memory %** | `(MemTotal - MemAvailable) / MemTotal` from `/proc/meminfo` (estimates `MemAvailable` on very old kernels). |
| **Disk %** | For each path in `disk_paths`: `used / (used + available)`, the same as `df`. (Plain `used/total` under-reports on ext4, which reserves ~5% for root.) |
| **Processes** | Counts `/proc/<pid>` entries (total, running, zombie). `required_processes` names are matched against the kernel process name, which is **truncated to 15 characters**, so long names still match. |

An alert fires when a value is **strictly greater** than its threshold. A metric that cannot be read (missing path, unreadable `/proc`) raises its own alert and the other metrics still run. Alerts are `[WARNING] ALERT: ...` lines on the console **and** in the log. The log rotates at 1 MB (3 old files kept).

## Configure (`config.json`)
```json
{ "thresholds": {"cpu_percent": 80, "memory_percent": 80, "disk_percent": 80, "process_count": 400},
  "disk_paths": ["/"], "required_processes": ["sshd"],
  "cpu_sample_seconds": 1.0, "interval_seconds": 30, "log_file": "system_health.log" }
```
Percent thresholds must be 0-100. Unknown keys and invalid values are rejected with exit code 2.
Command-line flags override the file: `--cpu-threshold --mem-threshold --disk-threshold --proc-threshold --interval --log-file`.

## Run
```bash
python3 monitor.py --once                 # one check; exit 1 if any alert
python3 monitor.py                        # continuous, every interval_seconds; Ctrl+C stops
python3 monitor.py --count 5 --interval 10
```
Exit codes: `0` healthy - `1` alert raised - `2` bad config / not Linux.

Docker option from Windows (monitors the Docker Desktop Linux VM, not Windows itself):
```powershell
docker run --rm -v "${PWD}:/app" -w /app python:3.12-slim python monitor.py --once --log-file /tmp/h.log
```

## Test
```bash
python3 -m unittest discover -s tests -v          # 34 tests: calculations on a fake /proc, each threshold on its own (mocked), config, live runs
python3 monitor.py --once                                              # expect HEALTHY, exit 0
python3 monitor.py --once --mem-threshold 1 --disk-threshold 1         # expect ALERT lines, exit 1
for i in 1 2; do (timeout 10 python3 -c "while True: pass" &); done    # create CPU load, then:
python3 monitor.py --once --cpu-threshold 50                           # expect a CPU alert
python3 monitor.py -c missing.json --once                              # clear error, exit 2
```
Real captured output: [`sample-output/`](sample-output/) (Linux sandbox; your numbers will differ).

## Common errors
| Message | Fix |
|---|---|
| `this monitor needs Linux (/proc)` | Run in WSL2/Linux, not native Windows |
| `cannot write log file` | Choose a writable `--log-file`; monitoring continues on the console |
| `cannot read config` / `unknown config key` | Fix the JSON (double quotes, no trailing commas, known keys only) |
| `Required process 'x' is NOT running` | Process name must match `ps -e` names; only the first 15 characters are compared |
